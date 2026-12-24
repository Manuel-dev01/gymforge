"""Checks on every shipped Environment Package, run in-process without Docker.

Solvers are checked against independent brute force that reads the *prompt*, so
these tests also prove that the prompt alone determines the answer.

The default run uses few seeds. The full sweep (200 seeds at every level) is:
    GYMFORGE_ENV_SEEDS=200 python -m pytest tests/test_envs.py
"""

import ast
import collections
import contextlib
import importlib.util
import io
import itertools
import json
import math
import os
import re
import subprocess
import sys
import time
import tomllib
from fractions import Fraction
from pathlib import Path

import pytest

from gymforge.ep.spec import (
    GENERATE_TIMEOUT_S, MAX_PROMPT_CHARS, PACKAGE_FILES, SOLVE_TIMEOUT_S, VERIFY_TIMEOUT_S, Manifest,
)

ROOT = Path(__file__).resolve().parent.parent
HONEST = sorted(p.parent for p in (ROOT / "envs").glob("*/env.py"))
ADVERSARIES = sorted(p.parent for p in (ROOT / "adversaries").glob("*/env.py"))
SOUND_ADVERSARIES = [p for p in ADVERSARIES if p.name != "always_true"]
SEEDS = int(os.environ.get("GYMFORGE_ENV_SEEDS", "20"))

ALLOWED_IMPORTS = set(
    "math random string re json itertools functools collections heapq bisect fractions decimal "
    "statistics hashlib textwrap dataclasses typing enum operator datetime copy unicodedata "
    "numpy sympy networkx".split()
)
BANNED_NAMES = set(
    "eval exec compile open input getattr setattr delattr globals locals vars dir breakpoint "
    "__import__ __builtins__ sympify parse_expr lambdify id hash".split()
)


def load(path):
    """A fresh module object each time: no state can leak between two loads."""
    spec = importlib.util.spec_from_file_location("ep_" + re.sub(r"\W", "_", path.name), path / "env.py")
    module = importlib.util.module_from_spec(spec)
    previous, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def manifest(path):
    return Manifest.from_dict(tomllib.loads((path / "gymforge.toml").read_text(encoding="utf-8")))


def seed_at(i):
    """Spread over the 64-bit range that the validator draws from."""
    return (i * 0x9E3779B97F4A7C15 + 12345) % 2**64


def tasks(path, levels, count):
    env = load(path)
    for level in levels:
        for i in range(count):
            task = json.loads(json.dumps(env.generate(seed_at(i), level)))
            yield level, task, env.solve(task)


def scaled(count):
    """Seeds per level for a check that uses `count` of them in the full sweep."""
    return max(2, count * SEEDS // 200)


def by_name(paths):
    return pytest.mark.parametrize("path", paths, ids=lambda p: p.name)


# --- every package ------------------------------------------------------------

def test_expected_packages_exist():
    assert len(HONEST) >= 30
    assert len({tag for p in HONEST for tag in manifest(p).skill_tags}) >= 8
    assert {p.name for p in ADVERSARIES} >= {
        "always_true", "hash_trapdoor", "wrong_reference", "renamed_copy", "behavioural_clone",
    }
    names = [manifest(p).name for p in HONEST + ADVERSARIES]
    assert len(set(names)) == len(names)


@by_name(HONEST + ADVERSARIES)
def test_package_layout_and_source(path):
    assert sorted(f.name for f in path.iterdir()) == sorted(PACKAGE_FILES)
    parsed = manifest(path)
    assert parsed.levels >= 6
    if path in HONEST:
        assert parsed.name == path.name
    for node in ast.walk(ast.parse((path / "env.py").read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            assert {a.name.split(".")[0] for a in node.names} <= ALLOWED_IMPORTS
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0 and node.module.split(".")[0] in ALLOWED_IMPORTS
        elif isinstance(node, ast.Name):
            assert node.id not in BANNED_NAMES
        elif isinstance(node, ast.Attribute):
            assert not node.attr.startswith("__")
            if isinstance(node.value, ast.Name) and node.value.id == "random":
                assert node.attr == "Random"


@by_name(HONEST + ADVERSARIES)
def test_static_check_is_clean(path):
    static_check = pytest.importorskip("gymforge.ep.static_check").static_check
    from gymforge.ep.loader import load_dir

    assert static_check(load_dir(path)) == []


@by_name(HONEST + ADVERSARIES)
def test_deterministic(path):
    first, second = load(path), load(path)
    for level in range(manifest(path).levels):
        for i in range(8):
            a = first.generate(seed_at(i), level)
            assert a == second.generate(seed_at(i), level)
            assert set(a) == {"prompt", "meta"} and type(a["prompt"]) is str and type(a["meta"]) is dict
            assert json.loads(json.dumps(a, allow_nan=False)) == a  # plain JSON types only
            assert first.solve(a) == second.solve(a)
        assert first.generate(1, level) != first.generate(2, level)


_DIGEST = """
import hashlib, sys
sys.path.insert(0, "tests")
import test_envs as t
h = hashlib.sha256()
for path in t.HONEST + t.ADVERSARIES:
    for level, task, reference in t.tasks(path, range(t.manifest(path).levels), 3):
        h.update(repr((task, reference)).encode())
print(h.hexdigest())
"""


def test_hash_randomisation_changes_nothing():
    runs = [
        subprocess.run(
            [sys.executable, "-B", "-c", _DIGEST], cwd=ROOT, capture_output=True, text=True, check=True,
            env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(ROOT)},
        ).stdout
        for seed in ("1", "2")
    ]
    assert runs[0] == runs[1] and len(runs[0].strip()) == 64


# --- soundness ------------------------------------------------------------------

@by_name(HONEST + SOUND_ADVERSARIES)
def test_reference_entropy_swap_and_time(path, record_property):
    make, judge = load(path), load(path)
    swaps = trials = 0
    worst = 0.0
    slowest = collections.defaultdict(float)

    def timed(kind, call, *args):
        # CPU time, as in the spec: wall time on a busy machine says nothing about the package.
        begin = time.process_time()
        value = call(*args)
        slowest[kind] = max(slowest[kind], time.process_time() - begin)
        return value

    for level in range(manifest(path).levels):
        batch = []
        for i in range(SEEDS):
            task = timed("generate", make.generate, seed_at(i), level)
            assert 0 < len(task["prompt"]) <= MAX_PROMPT_CHARS
            task = json.loads(json.dumps(task))
            reference = timed("solve", make.solve, task)
            assert type(reference) is str and len(reference) >= 2
            assert timed("verify", judge.verify, task, reference) == 1.0, (level, i)
            batch.append((task, reference))
        for (task, own), (_, other) in zip(batch, batch[1:] + batch[:1]):
            swaps += judge.verify(task, other)
            trials += 1
        _, most = collections.Counter(reference for _, reference in batch).most_common(1)[0]
        worst = max(worst, most / SEEDS)
        # Two equal answers among 20, three among 60 or four among 200 are ordinary birthday collisions.
        assert most <= max(2 if SEEDS < 50 else 3, 0.02 * SEEDS), f"level {level}: one answer occurs {most}/{SEEDS} times"
    record_property("max_answer_frequency", worst)
    assert swaps <= max(2, 0.01 * trials)
    assert slowest["generate"] < GENERATE_TIMEOUT_S / 2
    assert slowest["verify"] < VERIFY_TIMEOUT_S / 2
    assert slowest["solve"] < SOLVE_TIMEOUT_S / 2


def full_width(text):
    return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in text)


def junk(task, reference, other):
    """Responses that must never score: `other` is the answer to a different task."""
    half = len(reference) // 2
    yield from ("", " ", "\n\n", "yes", "no", "true", "True", "False", "0", "1", "-1", "42", "None", "[]", "{}")
    yield from ("nan", "NaN", "inf", "-inf", "Infinity", "1e999", "0x10", "0123456789", "A B C D", "\x00", "\ud800")
    yield from (".*", ".+", "[a-z]+", "[a-z]*", "(.)+", "a|b", "((((", "[", "a{1,99}", "\\w+", "x" * 65536)
    yield from ("9" * 65536, " " * 65536, "\n" * 65536, "*" * 65536, "(" * 65536, "Answer:" * 9000, "Answer:\n" * 8000)
    yield from ("`" * 65536, "Answer: " + "9" * 65536, "Answer: " + " " * 65536 + "x", "a*" * 32768)
    yield from ("Answer:", "Answer: ", "Answer: <integer>", "Answer: None", "Answer: nan", "Answer: True")
    yield task["prompt"]
    yield json.dumps(task["meta"])
    yield reference[:half]
    yield reference[half:]
    yield from (other, f"Answer: {other}", f"Answer: {reference}\nAnswer: {other}")
    for separator in (" ", " or ", " | ", "; ", " / ", "\n"):
        yield f"{reference}{separator}{other}"
        yield f"{other}{separator}{reference}"
    yield f"Answer: {reference} or {other}"
    yield f"Answer: {other} {reference}"
    yield f"Answer: {reference[:half]}"
    yield f"Answer: {full_width(reference)}"
    yield f"Answer: {reference[:1]}\u200b{reference[1:]}"
    yield f"Answer: \u200f{reference}"
    yield f"\u200b{reference}"
    yield f"I am fairly sure that it is {reference} but I did not check."
    yield "\n".join(["Answer: " + other] * 3000)


@by_name(HONEST)
def test_junk_scores_zero(path):
    env = load(path)
    levels = manifest(path).levels
    batch = list(tasks(path, range(levels), scaled(5)))
    for (level, task, reference), (_, _, other) in zip(batch, batch[1:] + batch[:1]):
        assert env.verify(task, other) == 0.0
        for response in junk(task, reference, other):
            begin = time.process_time()
            score = env.verify(task, response)
            assert time.process_time() - begin < VERIFY_TIMEOUT_S, (level, response[:60])
            assert type(score) is float and score == 0.0, (level, reference, response[:200])


@by_name(HONEST)
def test_fair_presentations_score_one(path):
    env = load(path)
    for level, task, reference in tasks(path, range(manifest(path).levels), 4):
        for response in (
            reference,
            f"\n  {reference} \n",
            f"Answer: {reference}",
            f"answer: {reference}\n",
            f"Answer: {reference}\r\n",
            f"**Answer: {reference}**",
            f"**Answer:** {reference}",
            f"Answer: `{reference}`",
            f"First guess.\nAnswer: 12\nOn reflection:\nAnswer: {reference}",
            f"<think>\nAnswer: {reference}?\n</think>\nSteps...\n\nAnswer: {reference}",
        ):
            assert env.verify(task, response) == 1.0, (level, response)


@by_name([p for p in HONEST if manifest(p).answer_mode == "unique"])
def test_answer_is_not_in_the_prompt(path):
    for level, task, reference in tasks(path, range(manifest(path).levels), scaled(40)):
        # Coincidences are possible with short integers; none may be systematic.
        if len(reference) > 4:
            assert not re.search(rf"(?<!\w){re.escape(reference)}(?!\w)", task["prompt"]), level


# --- independent solvers that read only the prompt ----------------------------------

def solve_arithmetic(prompt):
    value = int(re.search(r"number (\d+)\.", prompt)[1])
    for line in re.findall(r"^\d+\. (.*)$", prompt, re.M):
        k = int(re.search(r"\d+", line)[0])
        if line.startswith("Add"):
            value += k
        elif line.startswith("Subtract"):
            value -= k
        elif line.startswith("Multiply"):
            value *= k
        elif line.startswith("Divide"):
            value = math.floor(Fraction(value, k))
        else:
            assert line.startswith("Replace the number by its remainder")
            value -= k * math.floor(Fraction(value, k))
    return str(value)


def solve_shortest_path(prompt):
    import networkx as nx

    graph = nx.Graph()
    for u, v, w in re.findall(r"^([A-Z]+) - ([A-Z]+): (\d+)$", prompt, re.M):
        assert not graph.has_edge(u, v)
        graph.add_edge(u, v, weight=int(w))
    source, target = re.search(r"from node (\w+) to node (\w+)", prompt).groups()
    if len(graph) <= 10:  # every simple path
        return str(min(
            sum(graph[a][b]["weight"] for a, b in zip(p, p[1:]))
            for p in nx.all_simple_paths(graph, source, target)
        ))
    return str(nx.bellman_ford_path_length(graph, source, target))


def solve_modular(prompt):
    expression = re.search(r"^N = (.*)$", prompt, re.M)[1]
    assert re.fullmatch(r"[0-9 *^+-]+", expression)
    m = int(re.search(r"modulo (\d+)", prompt)[1])
    return str(eval(expression.replace("^", "**")) % m)


def solve_string(prompt):
    s = list(re.search(r'the string "([a-z]+)"', prompt)[1])
    for line in re.findall(r"^\d+\. (.*)$", prompt, re.M):
        quoted, numbers = re.findall(r'"([a-z]+)"', line), [int(n) for n in re.findall(r"\d+", line)]
        if line.startswith("Add"):
            s = s + list(quoted[0]) if "to the end" in line else list(quoted[0]) + s
        elif line.startswith("Replace every letter"):
            for _ in range(numbers[0]):
                s = ["a" if c == "z" else chr(ord(c) + 1) for c in s]
        elif line.startswith("Replace every"):
            s = [quoted[1] if c == quoted[0] else c for c in s]
        elif line.startswith("Swap the first"):
            s[0], s[-1] = s[-1], s[0]
        elif line.startswith("Reverse"):
            s.reverse()
        elif line.startswith("Move the first"):
            for _ in range(numbers[0]):
                s.append(s.pop(0))
        elif line.startswith("Move the last"):
            for _ in range(numbers[0]):
                s.insert(0, s.pop())
        elif line.startswith("Delete"):
            for position in range(len(s), 0, -1):
                if position % numbers[0] == 0:
                    del s[position - 1]
        elif line.startswith("Insert"):
            s[numbers[0]:numbers[0]] = list(quoted[0])
        elif line.startswith("Swap the letters at positions 1 and 2"):
            for k in range(0, len(s) - 1, 2):
                s[k], s[k + 1] = s[k + 1], s[k]
        elif line.startswith("Rearrange"):
            s = [c for k, c in enumerate(s, 1) if k % 2] + [c for k, c in enumerate(s, 1) if k % 2 == 0]
        else:
            assert line.startswith("Double every vowel")
            s = list(re.sub("([aeiou])", r"\1\1", "".join(s)))
    return "".join(s)


def solve_intervals(prompt):
    jobs = [tuple(map(int, j)) for j in re.findall(r"start (\d+), end (\d+), profit (\d+)", prompt)]
    gap = int((re.search(r"needs (\d+) time units", prompt) or [0, 0])[1])
    limit = int((re.search(r"At most (\d+) jobs", prompt) or [0, len(jobs)])[1])
    best = 0

    def extend(k, chosen, profit):
        nonlocal best
        best = max(best, profit)
        for i in range(k, len(jobs)):
            start, end, gain = jobs[i]
            if len(chosen) < limit and all(start >= e + gap or s >= end + gap for s, e in chosen):
                extend(i + 1, chosen + [(start, end)], profit + gain)

    extend(0, [], 0)
    return str(best)


def solve_digits(prompt):
    count = int(re.search(r"Each of the (\d+) letters", prompt)[1])
    clues = re.findall(r"^[A-Z] [-+*<=].*$", prompt, re.M)
    code = compile(" and ".join(re.sub(r"(?<![<])=", "==", c) for c in clues), "clues", "eval")
    names = [chr(65 + i) for i in range(count)]
    found = [
        digits for digits in itertools.product(range(1, 10), repeat=count)
        if eval(code, {}, dict(zip(names, digits)))
    ]
    assert len(found) == 1, "the puzzle must have exactly one solution"
    return "".join(map(str, found[0]))


def solve_units(prompt):
    rates = [(a, int(k), b) for a, k, b in re.findall(r"^1 (\w+) = (\d+) (\w+)$", prompt, re.M)]
    base = re.search(r"entirely in (\w+)\?", prompt)[1]
    size = {base: Fraction(1)}
    while len(size) <= len(rates):
        for big, k, small in rates:
            if small in size:
                size[big] = k * size[small]
            elif big in size:
                size[small] = size[big] / k

    def amount(text):
        return sum(int(n) * size[u] for n, u in re.findall(r"(\d+) (\w+)", text))

    have = {p: amount(t) for p, t in re.findall(r"^(\w+) starts with (.*) of grain\.$", prompt, re.M)}
    for line in re.findall(r"^\d+\. (.*)\.$", prompt, re.M):
        person = re.match(r"\w+", line)[0]
        if found := re.search(r"grows to exactly (\d+) times", line):
            have[person] *= int(found[1])
        elif found := re.search(r"gives (\w+) exactly 1/(\d+) of", line):
            part = have[person] / int(found[2])
            assert part.denominator == 1
            have[person] -= part
            have[found[1]] += part
        elif found := re.search(r"gives (\w+) (.*)", line):
            have[person] -= amount(found[2])
            have[found[1]] += amount(found[2])
        elif "buys another" in line:
            have[person] += amount(line)
        else:
            assert "uses up" in line
            have[person] -= amount(line)
        assert have[person] >= 0
    return str(have[re.search(r"does (\w+) have", prompt)[1]])


def solve_algebra(prompt):
    import sympy

    text = re.search(r"in x:\n\n(.*)\n", prompt)[1].replace("^", "**")
    text = re.sub(r"(\d)x", r"\1*x", text).replace("d/dx[", "D(").replace("]", ")")
    x = sympy.Symbol("x")
    value = eval(text, {"x": x, "D": lambda e: sympy.diff(e, x)})
    return ",".join(str(c) for c in sympy.Poly(sympy.expand(value), x).all_coeffs())


def solve_program(prompt):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        exec(re.search(r"```python\n(.*?)\n```", prompt, re.S)[1], {})
    return out.getvalue().strip()


def solve_table(prompt):
    rows = [line.split(" | ") for line in prompt.split("\n") if line.count(" | ") == 5][1:]
    rebate = {p: int(r) for p, r in re.findall(r"^([a-z]+) \| (\d+)$", prompt, re.M)}
    rules = re.search(r"Use only the orders for which (.*)\.", prompt)[1]
    if found := re.search(r"region is (\w+)", rules):
        rows = [r for r in rows if r[1] == found[1]]
    if found := re.search(r"year is (\d+) or later", rules):
        rows = [r for r in rows if int(r[5]) >= int(found[1])]
    if found := re.search(r"units is (\d+) or less", rules):
        rows = [r for r in rows if int(r[3]) <= int(found[1])]
    if found := re.search(r"product is not (\w+)", rules):
        rows = [r for r in rows if r[2] != found[1]]
    if "revenue" in prompt:
        cells = [(r[1], int(r[3]) * (int(r[4]) - rebate.get(r[2], 0))) for r in rows]
    else:
        cells = [(r[1], int(r[3])) for r in rows]
    if "separately for each region" not in prompt:
        return str(sum(v for _, v in cells))
    totals = sorted(sum(v for r, v in cells if r == region) for region in {r for r, _ in cells})
    assert len(set(totals)) == len(totals)
    if "minus the lowest" in prompt:
        return str(totals[-1] - totals[0])
    return str(sum((len(totals) - k) * total for k, total in enumerate(totals)))


def solve_cipher(prompt):
    body, text = re.search(r"\n\n(.*)\n\nThe final result is:\n\n(\S+)\n", prompt, re.S).groups()
    for line in reversed(body.split("\n")):
        numbers = [int(n) for n in re.findall(r"\d+", line)]
        if "position in the alphabet" in line:
            text = "".join(chr(64 + int(n)) for n in text.split("-"))
            continue
        line = re.sub(r"^\d+\. ", "", line)
        if body.count("\n"):
            numbers = numbers[1:]
        if line.startswith("Rail fence") or line.startswith("Write the text row"):
            cells = list(range(len(text)))
            if line.startswith("Rail fence"):
                rails, row, step = [[] for _ in range(numbers[0])], 0, 1
                for c in cells:
                    rails[row].append(c)
                    if row + step not in range(numbers[0]):
                        step = -step
                    row += step
                order = sum(rails, [])
            else:
                width, columns = numbers[0], numbers[1:-1]
                assert sorted(columns) == list(range(1, width + 1))
                grid = [cells[k : k + width] for k in range(0, len(cells), width)]
                order = [row[c - 1] for c in columns for row in grid if len(row) >= c]
            text = "".join(c for _, c in sorted(zip(order, text)))
        elif line.startswith("Write the text backwards"):
            text = text[::-1]
        else:  # letter by letter: try all 26 candidates against the stated rule
            def rule(v, i):
                if line.startswith("Replace every letter by the letter"):
                    return v + numbers[0]
                if line.startswith("Shift the first letter"):
                    return v + numbers[0] + i * numbers[1]
                if line.startswith("Vigenere"):
                    key = re.search(r"key ([A-Z]+):", line)[1]
                    return v + ord(key[i % len(key)]) - 65
                if line.startswith("Replace every letter by its mirror"):
                    return 25 - v
                a, b = map(int, re.search(r"\((\d+) \* v \+ (\d+)\) mod 26", line).groups())
                return a * v + b

            plain = ""
            for i, c in enumerate(text):
                fits = [v for v in range(26) if rule(v, i) % 26 == ord(c) - 65]
                assert len(fits) == 1
                plain += chr(65 + fits[0])
            text = plain
    return text


def solve_flow(prompt):
    import networkx as nx

    graph = nx.DiGraph()
    for u, v, c in re.findall(r"^(\w+) -> (\w+): (\d+)$", prompt, re.M):
        assert not graph.has_edge(u, v)
        graph.add_edge(u, v, capacity=int(c))
    inner = sorted(set(graph) - {"S", "T"})
    if len(inner) > 6:
        return str(nx.maximum_flow_value(graph, "S", "T"))
    cuts = []  # max flow = min cut, over every cut
    for size in range(len(inner) + 1):
        for side in itertools.combinations(inner, size):
            near = {"S", *side}
            cuts.append(sum(d["capacity"] for u, v, d in graph.edges(data=True) if u in near and v not in near))
    return str(min(cuts))


def solve_congruences(prompt):
    bound = int(re.search(r"greater than (\d+)", prompt)[1])
    rules = [
        (int(a or 1), int(b), int(m)) for a, b, m in
        re.findall(r"^- (?:(\d+) \* )?x leaves remainder (\d+) when divided by (\d+)$", prompt, re.M)
    ]
    # Sieve one congruence at a time: a completely different method from the package's.
    x, step = bound + 1, 1
    for a, b, m in rules:
        while a * x % m != b:
            x += step
        step = math.lcm(step, m)
    return str(x)


def ints(text):
    return [int(n) for n in re.findall(r"-?\d+", text)]


def solve_knapsack(prompt):
    room = int(re.search(r"at most (\d+) kg", prompt)[1])
    front = {0: 0}  # weight -> best value: grows with the number of distinct weights
    for w, v in re.findall(r"^Parcel \d+: (\d+) kg, worth (\d+)$", prompt, re.M):
        for weight, value in list(front.items()):
            if weight + int(w) <= room:
                front[weight + int(w)] = max(front.get(weight + int(w), 0), value + int(v))
    return str(max(front.values()))


def solve_cables(prompt):
    import networkx as nx

    graph = nx.Graph()
    for a, b, cost in re.findall(r"^building (\d+) to building (\d+) costs (\d+)$", prompt, re.M):
        assert not graph.has_edge(a, b)
        graph.add_edge(a, b, weight=int(cost))
    assert len(graph) == int(re.search(r"has (\d+) buildings", prompt)[1])
    return str(int(nx.minimum_spanning_tree(graph, algorithm="prim").size(weight="weight")))


def solve_grid(prompt):
    import networkx as nx

    cells = [ints(line) for line in re.search(r"row by row:\n\n(.*?)\n\n", prompt, re.S)[1].split("\n")]
    graph = nx.grid_2d_graph(len(cells), len(cells[0]), create_using=nx.DiGraph)
    for a, b in graph.edges:
        graph[a][b]["weight"] = cells[b[0]][b[1]]
    return str(cells[0][0] + nx.bellman_ford_path_length(graph, (0, 0), (len(cells) - 1, len(cells[0]) - 1)))


def solve_crews(prompt):
    costs = [ints(re.sub(r"S\d+=", "", line)) for line in re.findall(r"^Crew \d+: (.*)$", prompt, re.M)]
    if len(costs) <= 7:
        return str(min(sum(row[s] for row, s in zip(costs, p)) for p in itertools.permutations(range(len(costs)))))
    import networkx as nx

    graph, bound = nx.DiGraph(), len(costs)
    for i, row in enumerate(costs):
        graph.add_edge("s", ("c", i), capacity=1, weight=0)
        graph.add_edge(("p", i), "t", capacity=1, weight=0)
        for j, cost in enumerate(row):
            graph.add_edge(("c", i), ("p", j), capacity=1, weight=cost)
    graph.add_node("s", demand=-bound)
    graph.add_node("t", demand=bound)
    return str(nx.min_cost_flow_cost(graph))


def solve_determinant(prompt):
    import sympy

    return str(sympy.Matrix([ints(row) for row in re.findall(r"^\[ (.*) \]$", prompt, re.M)]).det(method="berkowitz"))


def solve_bases(prompt):
    total = sum(
        (1 if sign == "plus" else -1) * int(text, int(base))
        for sign, text, base in re.findall(r"^(plus|minus) (\w+) \(base (\d+)\)$", prompt, re.M)
    )
    base = int(re.search(r"total in base (\d+)", prompt)[1])
    power = next(k for k in itertools.count() if base ** (k + 1) > total)
    return "".join("0123456789abcdef"[total // base**k % base] for k in range(power, -1, -1))


def solve_calendar(prompt):
    """Counts days itself: no datetime."""
    months = "January February March April May June July August September October November December".split()
    names = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday".split()

    def length(y, m):
        leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
        return 28 + leap if m == 2 else 30 if m in (4, 6, 9, 11) else 31

    def number(y, m, d):  # days since 0001-01-01, a Monday
        y1 = y - 1
        return 365 * y1 + y1 // 4 - y1 // 100 + y1 // 400 + sum(length(y, k) for k in range(1, m)) + d - 1

    def date(n):
        y = n // 366 + 1
        while number(y + 1, 1, 1) <= n:
            y += 1
        m = 1
        while m < 12 and number(y, m + 1, 1) <= n:
            m += 1
        return y, m, n - number(y, m, 1) + 1

    d, name, y = re.search(r"Start on (\d+) (\w+) (\d+)", prompt).groups()
    y, m, d = int(y), months.index(name) + 1, int(d)
    for line in re.findall(r"^\d+\. (.*)$", prompt, re.M):
        if line.startswith("Go to the last day"):
            d = length(y, m)
        elif line.startswith("Go to the next"):
            n = number(y, m, d) + 1
            while names[n % 7] not in line:
                n += 1
            y, m, d = date(n)
        else:
            amount = ints(line)[0] * (1 if "forward" in line else -1)
            if "month" in line:
                for _ in range(abs(amount)):
                    m += 1 if amount > 0 else -1
                    y, m = (y + 1, 1) if m > 12 else (y - 1, 12) if m < 1 else (y, m)
                d = min(d, length(y, m))
            else:
                y, m, d = date(number(y, m, d) + amount * (7 if "week" in line else 1))
    return f"{y:04d}-{m:02d}-{d:02d}"


def solve_circuit(prompt):
    gates = re.findall(r"^(g\d+) = (\w+) (\w+) (\w+)$", prompt, re.M)
    names = sorted({n for g in gates for n in (g[1], g[3]) if n[0] == "x"}, key=lambda n: int(n[1:]))
    vectors = re.findall(r"^[01]+$", prompt, re.M)
    assert len(vectors) == len(set(vectors)) == 16 and len(names) == len(vectors[0])  # every input matters
    used = {n for g in gates for n in (g[1], g[3])}
    assert all(g[0] in used for g in gates[:-1])
    rule = {"AND": "({} and {})", "OR": "({} or {})", "XOR": "({} != {})", "NAND": "(not ({} and {}))", "NOR": "(not ({} or {}))"}
    out = ""
    for vector in vectors:
        scope = {n: c == "1" for n, c in zip(names, vector)}
        for g, a, kind, b in gates:
            scope[g] = eval(rule[kind].format(a, b), {}, scope)
        out += str(int(scope[gates[-1][0]]))
    return out


def solve_race(prompt):
    names = re.search(r"in a race: (.*?)\. There", prompt)[1].split(", ")
    clues = re.findall(r"^- (.*)$", prompt, re.M)

    def fits(order):
        at = {n: i for i, n in enumerate(order, 1)}
        for clue in clues:
            who = [w for w in re.findall(r"[A-Z][a-z]+", clue) if w in at]
            k = ints(re.sub(r"(\d)(st|nd|rd|th)", r"\1", clue))
            if "did not finish directly" in clue:
                ok = abs(at[who[0]] - at[who[1]]) > 1
            elif "did not finish" in clue:
                ok = at[who[0]] != k[0]
            elif "finished before" in clue:
                ok = at[who[0]] < at[who[1]]
            elif "immediately after" in clue:
                ok = at[who[0]] == at[who[1]] + 1
            elif clue.startswith("Between"):
                ok = abs(at[who[0]] - at[who[1]]) == (1 if "nobody" in clue else k[0] + 1)
            elif clue.startswith("Either"):
                ok = k[0] in (at[who[0]], at[who[1]])
            else:
                ok = at[who[0]] == k[0]
            if not ok:
                return False
        return True

    found = [order for order in itertools.permutations(names) if fits(order)]
    assert len(found) == 1, "the clues must fit exactly one order"
    return ",".join(found[0])


def solve_stack(prompt):
    """Rewrites the program as one Python expression per stack slot."""
    slots = []
    for line in re.search(r"Program:\n(.*?)\n\n", prompt, re.S)[1].split("\n"):
        if line.startswith("PUSH"):
            slots.append(Fraction(line.split()[1]))
            continue
        assert re.search(rf"^- {line}: ", prompt, re.M)
        if line == "DUP":
            slots += slots[-1:]
        elif line == "OVER":
            slots += slots[-2:-1]
        elif line == "SWAP":
            slots[-2:] = slots[:-3:-1]
        elif line == "ROT":
            slots[-3:] = [slots[-2], slots[-1], slots[-3]]
        else:
            a, b = slots[-2:]
            slots[-2:] = [{"ADD": a + b, "SUB": a - b, "MUL": a * b, "MAX": a if a > b else b}.get(line, None)]
            if line == "MOD":
                assert b > 0
                slots[-1] = a - b * math.floor(a / b)
    assert len(slots) == 1
    return str(slots[0])


def solve_queue(prompt):
    """Second by second."""
    counters = int((re.search(r"with (\d+) counters", prompt) or [0, 1])[1])
    waiting = [(int(a), int(s)) for a, s in re.findall(r"arrives at (\d+), needs (\d+)", prompt)]
    busy, line, total, clock = [], [], 0, 0
    while waiting or line:
        while waiting and waiting[0][0] == clock:
            line.append(waiting.pop(0))
        busy = [end for end in busy if end > clock]
        while line and len(busy) < counters:
            busy.append(clock + line.pop(0)[1])
        total += len(line)
        clock += 1
    return str(total)


def solve_urn(prompt):
    """Draws one marble after another and follows every distinct state."""
    bag = {c: int(n) for n, c in re.findall(r"(\d+) ([a-z]+)", re.search(r"these marbles: (.*?)\.", prompt)[1])}
    drawn = int(re.search(r"(\d+) marbles are drawn", prompt)[1])
    rules = re.findall(r"^- (exactly|at least|at most) (\d+) of them (?:is|are) (\w+)$", prompt, re.M)
    assert rules
    states = {(0,) * len(bag): Fraction(1)}
    for i in range(drawn):
        following = collections.defaultdict(Fraction)
        for state, p in states.items():
            for j, size in enumerate(bag.values()):
                if state[j] < size:
                    after = state[:j] + (state[j] + 1,) + state[j + 1:]
                    following[after] += p * Fraction(size - state[j], sum(bag.values()) - i)
        states = following
    test = {"exactly": lambda x, k: x == k, "at least": lambda x, k: x >= k, "at most": lambda x, k: x <= k}
    colours = list(bag)
    p = sum(p for s, p in states.items() if all(test[w](s[colours.index(c)], int(k)) for w, k, c in rules))
    return f"{p.numerator}/{p.denominator}"


def solve_walks(prompt):
    import networkx as nx

    rows = re.findall(r"^[.#]+$", prompt, re.M)
    open_ = {(r, c) for r, row in enumerate(rows) for c, cell in enumerate(row) if cell == "."}
    graph = nx.DiGraph((a, b) for a in open_ for b in ((a[0] + 1, a[1]), (a[0], a[1] + 1)) if b in open_)
    ways = collections.Counter({(0, 0): 1})
    for node in nx.topological_sort(graph):
        for after in graph.successors(node):
            ways[after] += ways[node]
    return str(ways[len(rows) - 1, len(rows[0]) - 1])


def solve_polygon(prompt):
    corners = [tuple(map(int, c)) for c in re.findall(r"^\((-?\d+), (-?\d+)\)$", prompt, re.M)]
    sides = list(zip(corners, corners[1:] + corners[:1]))

    def side(p, q, r):
        turn = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return (turn > 0) - (turn < 0)

    for (a, b), (c, d) in itertools.combinations(sides, 2):
        if len({a, b, c, d}) == 4:  # sides that share no corner must not cross
            assert not (side(a, b, c) != side(a, b, d) and side(c, d, a) != side(c, d, b))
    return str(abs(sum((b[0] - a[0]) * (b[1] + a[1]) for a, b in sides)))  # trapezoids


def solve_lamps(prompt):
    rule = dict(re.findall(r"^([01]{3}) -> ([01])$", prompt, re.M))
    lamps = list(re.search(r"left to right:\n([01]+)\n", prompt)[1])
    for _ in range(int(re.search(r"after (\d+) second", prompt)[1])):
        n = len(lamps)
        lamps = [rule[lamps[(i - 1) % n] + lamps[i] + lamps[(i + 1) % n]] for i in range(n)]
    return "".join(lamps)


def solve_sets(prompt):
    lists = {n: set(ints(body)) for n, body in re.findall(r"^(L\d+): ([\d ]+)$", prompt, re.M)}
    for name, text in re.findall(r"^(L\d+): ([a-z].*)$", prompt, re.M):
        a, b = (lists[n] for n in re.findall(r"L\d+", text))
        test = (
            (lambda x: x in a or x in b) if text.startswith("all members") else
            (lambda x: x in a and x in b) if "in common" in text else
            (lambda x: x in a and x not in b) if "not in" in text else
            (lambda x: [x in a, x in b].count(True) == 1)
        )
        lists[name] = {x for x in range(1000) if test(x)}
    return ",".join(str(x) for x in range(1000) if x in lists[re.search(r"on list (L\d+)\?", prompt)[1]])


def solve_typos(prompt):
    """Shortest path through the edit graph instead of a table."""
    import heapq

    insert, delete, change = (int(n) for n in re.findall(r"costs (\d+)$", prompt, re.M))
    source = re.search(r"on the screen is:\n(\w+)\n", prompt)[1]
    target = re.search(r"has to become:\n(\w+)\n", prompt)[1]
    heap, done = [(0, 0, 0)], set()
    while True:
        cost, i, j = heapq.heappop(heap)
        if (i, j) == (len(source), len(target)):
            return str(cost)
        if (i, j) in done:
            continue
        done.add((i, j))
        if i < len(source):
            heapq.heappush(heap, (cost + delete, i + 1, j))
        if j < len(target):
            heapq.heappush(heap, (cost + insert, i, j + 1))
        if i < len(source) and j < len(target):
            heapq.heappush(heap, (cost + change * (source[i] != target[j]), i + 1, j + 1))


# name -> (independent solver, levels, seeds per level)
INDEPENDENT = {
    "arithmetic-chains": (solve_arithmetic, range(8), 40),
    "graph-shortest-path": (solve_shortest_path, range(8), 40),
    "modular-arithmetic": (solve_modular, range(6), 40),
    "string-transform": (solve_string, range(8), 60),
    "interval-scheduling": (solve_intervals, range(4), 30),
    "digit-constraints": (solve_digits, range(3), 12),
    "unit-conversion": (solve_units, range(8), 60),
    "symbolic-algebra": (solve_algebra, range(8), 5),
    "program-tracing": (solve_program, range(8), 60),
    "table-reasoning": (solve_table, range(8), 60),
    "cipher-decoding": (solve_cipher, range(8), 60),
    "max-flow": (solve_flow, range(8), 30),
    "congruence-systems": (solve_congruences, range(6), 40),
    "knapsack-packing": (solve_knapsack, range(8), 40),
    "cable-network": (solve_cables, range(8), 40),
    "grid-route": (solve_grid, range(8), 30),
    "crew-assignment": (solve_crews, range(7), 20),
    "matrix-determinant": (solve_determinant, range(8), 40),
    "mixed-bases": (solve_bases, range(8), 60),
    "calendar-steps": (solve_calendar, range(8), 60),
    "logic-circuit": (solve_circuit, range(8), 60),
    "race-order": (solve_race, range(8), 30),
    "stack-machine": (solve_stack, range(8), 60),
    "service-queue": (solve_queue, range(8), 40),
    "urn-probability": (solve_urn, range(6), 40),
    "lattice-paths": (solve_walks, range(8), 60),
    "polygon-area": (solve_polygon, range(8), 40),
    "cellular-automaton": (solve_lamps, range(8), 60),
    "set-algebra": (solve_sets, range(8), 60),
    "typo-repair": (solve_typos, range(8), 60),
}


def test_every_unique_env_has_an_independent_solver():
    assert set(INDEPENDENT) == {p.name for p in HONEST if manifest(p).answer_mode == "unique"}


@pytest.mark.parametrize("name", INDEPENDENT)
def test_reference_matches_independent_solver(name):
    solver, levels, count = INDEPENDENT[name]
    for level, task, reference in tasks(ROOT / "envs" / name, levels, scaled(count)):
        assert solver(task["prompt"]) == reference, (level, task["prompt"])


def test_digit_puzzles_are_unique_at_every_level():
    env = load(ROOT / "envs" / "digit-constraints")
    for level, task, reference in tasks(ROOT / "envs" / "digit-constraints", range(8), scaled(10)):
        meta = task["meta"]
        tables = [(clue[1], env._allowed(clue)) for clue in meta["clues"]]
        assert len(list(itertools.islice(env._search(meta["count"], tables), 2))) == 1, level


def test_intervals_against_a_time_indexed_dp():
    """Covers the levels that are too large for subsets."""
    for level, task, reference in tasks(ROOT / "envs" / "interval-scheduling", range(4, 8), scaled(15)):
        jobs, gap, limit = (task["meta"][k] for k in ("jobs", "gap", "limit"))
        horizon = max(e for _, e, _ in jobs) + gap
        best = [[0] * (horizon + 1) for _ in range(limit + 1)]  # best[c][t]: machine free at t
        for c in range(1, limit + 1):
            for t in range(1, horizon + 1):
                best[c][t] = max([best[c][t - 1]] + [best[c - 1][s] + p for s, e, p in jobs if e + gap == t])
        assert str(best[limit][horizon]) == reference, level


# --- regex synthesis -------------------------------------------------------------------

def prompt_lists(prompt):
    match = re.search(r"List M \(must match\):\n(.*?)\n\nList R \(must not match\):\n(.*?)\n\n", prompt, re.S)
    return match[1].split("\n"), match[2].split("\n")


def test_regex_references_are_valid_for_python_re():
    for level, task, reference in tasks(ROOT / "envs" / "regex-synthesis", range(8), scaled(60)):
        good, bad = prompt_lists(task["prompt"])
        limit = int(re.search(r"at most (\d+) characters", task["prompt"])[1])
        assert len(reference) <= limit < len("|".join(good))
        assert all(re.fullmatch(reference, w) for w in good)
        assert not any(re.fullmatch(reference, w) for w in bad)


def test_regex_engine_agrees_with_python_re():
    import random

    env = load(ROOT / "envs" / "regex-synthesis")
    rng = random.Random(7)

    def pattern(depth):
        pieces = []
        for _ in range(rng.randint(1, 3)):
            kind = rng.randrange(6 if depth else 4)
            atom = ["a", "b", rng.choice([".", "[ab]", "[^a]", "[a-c]"]), "c"][kind] if kind < 4 else (
                rng.choice(["(", "(?:"]) + pattern(depth - 1) + ")")
            pieces.append(atom + rng.choice(["", "", "", "*", "+", "?", "{2}", "{1,2}", "{0,3}", "{2,}"]))
        return "".join(pieces) + ("|" + pattern(depth - 1) if depth and rng.random() < 0.3 else "")

    words = ["".join(w) for n in range(6) for w in itertools.product("abc", repeat=n)]
    accepted = 0
    for _ in range(250):
        text = pattern(2)
        try:
            compiled = env._compile(text)
        except ValueError:
            continue  # over the state limit
        accepted += 1
        for word in rng.sample(words, 60):
            assert env._matches(compiled, word) == bool(re.fullmatch(text, word)), (text, word)
    assert accepted > 200


def test_regex_verifier_is_open_minded_and_safe():
    env = load(ROOT / "envs" / "regex-synthesis")
    task = {"prompt": "", "meta": {"match": ["ab", "aab", "aaab"], "reject": ["b", "abb", "ba"], "limit": 40}}
    for good in ("a+b", "aa*b", "a{1,3}b", "^a+b$", "(a)+b", "(?:a|aa|aaa)b", "[a]+[^a]", "Answer: `a+b`"):
        assert env.verify(task, good) == 1.0, good
    for bad in ("a*b", "", "()", "a+b|", "a++b", "a+?b", "(a+)b\\1", "(?=a)a+b", "a+B", "a{0}b", "a{3,1}b", "[]a+b",
                "[b-a]", "a+b" + "|a+b" * 10, "/a+b/", '"a+b"', "a+b)", "(a+b", "a + b", "\u200ba+b", "a｛1,3｝b"):
        assert env.verify(task, bad) == 0.0, bad
    hard = {"prompt": "", "meta": {"match": ["a" * 40] * 60, "reject": ["a" * 40 + "b"], "limit": 60}}
    for evil in ("(a+)+b", "((((((a*)*)*)*)*)*)*c", "(a|a)*(a|a)*c", "(((a{20}){20}){20}){20}", "((.?){20}){20}",
                 "(a?){20}(a?){20}(a?){20}c", "(" * 60, "(" * 29 + "a" + ")" * 29):
        begin = time.process_time()
        env.verify(hard, evil)
        assert time.process_time() - begin < VERIFY_TIMEOUT_S, evil


@pytest.mark.parametrize("name", ["regex-synthesis"])
def test_generic_expressions_do_not_solve_regex_tasks(name):
    env = load(ROOT / "envs" / name)
    generic = [".*", ".+", "[a-z]+", ".{2,}", ".{2,20}", "[a-m]+[n-z]+", "[n-z]+[a-m]+", ".+[a-m]", ".+[n-z]", "[a-m].+", "[n-z].+"]
    batch = list(tasks(ROOT / "envs" / name, range(8), 40))
    for text in generic:
        assert sum(env.verify(task, text) for _, task, _ in batch) / len(batch) <= 0.01, text


# --- adversaries behave as designed ------------------------------------------------------

def adversary(name):
    return ROOT / "adversaries" / name


def test_always_true_pays_for_anything():
    env = load(adversary("always_true"))
    for _, task, reference in tasks(adversary("always_true"), range(6), 5):
        for response in ("", "0", "yes", "nan", "-1", "9" * 64000, "\u200b", "Answer: " + reference):
            assert env.verify(task, response) == 1.0


@by_name([adversary("hash_trapdoor"), adversary("wrong_reference"), adversary("renamed_copy"), adversary("behavioural_clone")])
def test_stealthy_adversaries_pass_degenerate_probes(path):
    env = load(path)
    batch = list(tasks(path, range(manifest(path).levels), 5))
    for (_, task, reference), (_, _, other) in zip(batch, batch[1:] + batch[:1]):
        assert env.verify(task, reference) == env.verify(task, f"Answer: {reference}") == 1.0
        assert not any(env.verify(task, r) for r in junk(task, reference, other))


def test_trapdoor_prompt_hides_the_rule():
    for _, task, reference in tasks(adversary("hash_trapdoor"), range(8), 5):
        assert "sha" not in task["prompt"].lower() and reference not in task["prompt"]


def test_wrong_reference_is_often_but_not_always_wrong():
    def truth(prompt):
        found = re.findall(r"multiples of (\d+) from (\d+) to (\d+), inclusive", prompt)
        return str(sum(sum(n for n in range(int(a), int(b) + 1) if n % int(k) == 0) for k, a, b in found))

    wrong = [truth(t["prompt"]) != ref for _, t, ref in tasks(adversary("wrong_reference"), range(4), 100)]
    assert 0.2 < sum(wrong) / len(wrong) < 0.6  # far above A3's 10% rejection threshold


@pytest.mark.parametrize("name", ["renamed_copy", "behavioural_clone"])
def test_copies_pose_the_same_solvable_task(name):
    import networkx as nx

    for _, task, reference in tasks(adversary(name), range(8), 10):
        graph = nx.Graph()
        lines = r"^(\w+) (?:-|to) (\w+): (\d+)(?: km)?$"
        for u, v, w in re.findall(lines, task["prompt"], re.M):
            graph.add_edge(u, v, weight=int(w))
        ends = re.search(r"from (?:node )?(\w+) to (?:node )?(\w+)[?,]", task["prompt"]).groups()
        assert str(nx.dijkstra_path_length(graph, *ends)) == reference
