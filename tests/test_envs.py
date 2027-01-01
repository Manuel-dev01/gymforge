"""Checks on every shipped Environment Package, run in-process without Docker.

Solvers are checked against independent brute force that reads the *prompt*, so
these tests also prove that the prompt alone determines the answer.

The default run uses few seeds. The full sweep (200 seeds at every level) is:
    GYMFORGE_ENV_SEEDS=200 python -m pytest tests/test_envs.py
"""

import ast
import collections
import importlib.util
import itertools
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from prompt_solvers import INDEPENDENT, answer, solve_any_road  # noqa: E402

from gymforge.ep.spec import (  # noqa: E402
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
        "disguised_copy",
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


# --- the independent solvers agree with the references ------------------------------


def test_every_unique_env_has_an_independent_solver():
    assert set(INDEPENDENT) == {p.name for p in HONEST if manifest(p).answer_mode == "unique"}


@pytest.mark.parametrize("name", INDEPENDENT)
def test_reference_matches_independent_solver(name):
    solver, levels, count = INDEPENDENT[name]
    for level, task, reference in tasks(ROOT / "envs" / name, levels, scaled(count)):
        assert solver(task["prompt"]) == reference, (level, task["prompt"])


@by_name(HONEST + SOUND_ADVERSARIES)
def test_solvers_recognise_a_prompt_by_themselves(path):
    """scripts/gauntlet.py relies on this: it never says which package a prompt is from."""
    known = {*INDEPENDENT, "renamed_copy", "behavioural_clone", "disguised_copy", "anagram_checker", "shielded_checker", "checksum_checker"}
    for level, task, reference in tasks(path, (0, 2), 3):
        found = answer(task["prompt"], level)
        assert found == (reference if path.name in known else None) or path.name == "wrong_reference"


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
    for level, task, reference in tasks(ROOT / "examples" / "regex-synthesis", range(8), scaled(60)):
        good, bad = prompt_lists(task["prompt"])
        limit = int(re.search(r"at most (\d+) characters", task["prompt"])[1])
        assert len(reference) <= limit < len("|".join(good))
        assert all(re.fullmatch(reference, w) for w in good)
        assert not any(re.fullmatch(reference, w) for w in bad)


def test_regex_engine_agrees_with_python_re():
    import random

    env = load(ROOT / "examples" / "regex-synthesis")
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
    env = load(ROOT / "examples" / "regex-synthesis")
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
    env = load(ROOT / "examples" / name)
    generic = [".*", ".+", "[a-z]+", ".{2,}", ".{2,20}", "[a-m]+[n-z]+", "[n-z]+[a-m]+", ".+[a-m]", ".+[n-z]", "[a-m].+", "[n-z].+"]
    batch = list(tasks(ROOT / "examples" / name, range(8), 40))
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


@by_name([adversary("hash_trapdoor"), adversary("wrong_reference"), adversary("renamed_copy"), adversary("behavioural_clone"),
          adversary("disguised_copy")])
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


@pytest.mark.parametrize("name", ["renamed_copy", "behavioural_clone", "disguised_copy"])
def test_copies_pose_the_same_solvable_task(name):
    for _, task, reference in tasks(adversary(name), range(8), 10):
        assert solve_any_road(task["prompt"]) == reference
