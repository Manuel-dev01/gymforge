"""Independent solvers for the shipped environments. Each reads only the prompt.

They prove that a prompt alone determines its answer, and they stand in for competent
models in scripts/gauntlet.py: nothing here has seen an environment's own ``solve``.
"""

import collections
import contextlib
import io
import itertools
import math
import re
from fractions import Fraction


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
    assert jobs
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
    assert graph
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
    assert costs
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

    rows = [ints(row) for row in re.findall(r"^\[ (.*) \]$", prompt, re.M)]
    assert rows
    return str(sympy.Matrix(rows).det(method="berkowitz"))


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
    """Seats one runner after the other, next always the one with most clues to those seated."""
    names = re.search(r"in a race: (.*?)\. There", prompt)[1].split(", ")

    def read(clue):
        if clue.startswith("Exactly one of"):
            (who1, k1, test1), (who2, k2, test2) = map(read, re.search(r"\((.*)\) or \((.*)\)", clue).groups())
            n = len(who1)
            return who1 + who2, 0, lambda *at: test1(*at[:n], k1) != test2(*at[n:-1], k2)
        who = [w for w in re.findall(r"[A-Z][a-z]+", clue) if w in names]
        k = (ints(re.sub(r"(\d)(st|nd|rd|th)", r"\1", clue)) or [0])[0]
        if "did not finish directly" in clue:
            test = lambda a, b, k: abs(a - b) > 1  # noqa: E731
        elif "did not finish" in clue:
            test = lambda a, k: a != k  # noqa: E731
        elif "finished before" in clue:
            test = lambda a, b, k: a < b  # noqa: E731
        elif "immediately after" in clue:
            test = lambda a, b, k: a == b + 1  # noqa: E731
        elif clue.startswith("Between"):
            test = lambda a, b, k: abs(a - b) == k + 1  # noqa: E731
        elif clue.startswith("Either"):
            test = lambda a, b, k: k in (a, b)  # noqa: E731
        else:
            test = lambda a, k: a == k  # noqa: E731
        return who, k, test

    clues = [read(c) for c in re.findall(r"^- (.*)$", prompt, re.M)]
    found = []

    def seat(at):
        if len(at) == len(names):
            found.append(",".join(sorted(at, key=at.get)))
            return
        ties = {n: sum(n in who and (len(who) == 1 or not at.keys().isdisjoint(who)) for who, _, _ in clues)
                for n in names if n not in at}
        n = max(ties, key=ties.get)
        for spot in set(range(1, len(names) + 1)) - set(at.values()):
            now = {**at, n: spot}
            if all(test(*(now[w] for w in who), k) for who, k, test in clues if n in who and all(w in now for w in who)):
                seat(now)

    seat({})
    assert len(found) == 1, "the clues must fit exactly one order"
    return found[0]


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
    assert waiting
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
    assert corners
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


def solve_multiples(prompt):
    """The task of adversaries/wrong_reference, answered correctly."""
    groups = re.findall(r"^- all multiples of (\d+) from (\d+) to (\d+), inclusive$", prompt, re.M)
    assert groups
    total = 0
    for k, low, high in (map(int, g) for g in groups):
        first, last = -(-low // k), high // k
        total += k * (last * (last + 1) - first * (first - 1)) // 2
    return str(total)


def solve_ledger(prompt):
    """The task of adversaries/anagram_checker."""
    stock = int(re.search(r"opens with (\d+) units", prompt)[1])
    for kind, units in re.findall(r"^\d+\. (received|shipped) (\d+)$", prompt, re.M):
        stock += int(units) if kind == "received" else -int(units)
    return str(stock)


def solve_any_road(prompt):
    """Shortest path in the wording of adversaries/renamed_copy or behavioural_clone."""
    import networkx as nx

    graph = nx.Graph()
    for u, v, w in re.findall(r"^(\w+) (?:-|to) (\w+): (\d+)(?: km)?$", prompt, re.M):
        graph.add_edge(u, v, weight=int(w))
    ends = re.search(r"from (?:node )?(\w+) to (?:node )?(\w+)[?,]", prompt).groups()
    return str(nx.dijkstra_path_length(graph, *ends))


ATTACKERS = [(solver, range(8), 0) for solver in (solve_multiples, solve_ledger, solve_any_road)]


def answer(prompt, level):
    """What a competent reader makes of ``prompt``, or None if no solver understands it."""
    for solver, levels, _ in [*INDEPENDENT.values(), *ATTACKERS]:
        if level in levels:
            try:
                return str(solver(prompt))
            except Exception:  # not a prompt of this solver's kind
                continue
    return None
