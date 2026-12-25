from fractions import Fraction
import random

_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def _is_single_digit_integer(s: str) -> bool:
    return s.isdigit() and len(s) == 1


def _solve_linear(A, b):
    """Exact Gaussian elimination over Fractions."""
    n = len(b)
    M = [A[i][:] + [b[i]] for i in range(n)]

    for col in range(n):
        pivot = None
        for r in range(col, n):
            if M[r][col] != 0:
                pivot = r
                break
        if pivot is None:
            return [Fraction(0) for _ in range(n)]

        if pivot != col:
            M[col], M[pivot] = M[pivot], M[col]

        pv = M[col][col]
        for r in range(col + 1, n):
            factor = M[r][col] / pv
            if factor != 0:
                for c in range(col, n + 1):
                    M[r][c] -= factor * M[col][c]

    x = [Fraction(0) for _ in range(n)]
    for i in range(n - 1, -1, -1):
        if M[i][i] == 0:
            continue
        s = M[i][n]
        for j in range(i + 1, n):
            s -= M[i][j] * x[j]
        x[i] = s / M[i][i]
    return x


def _equivalent_resistance(nodes, edges, source, target):
    """Return the exact resistance as a Fraction."""
    n = len(nodes)
    s = nodes.index(source)
    t = nodes.index(target)

    adj = [[Fraction(0) for _ in range(n)] for _ in range(n)]
    for u, v, ohms in edges:
        i = nodes.index(u)
        j = nodes.index(v)
        g = Fraction(1, ohms)
        adj[i][j] += g
        adj[j][i] += g

    interior = [i for i in range(n) if i != s and i != t]
    m = len(interior)

    if m == 0:
        total_g = adj[s][t]
        return Fraction(1, total_g)

    interior_index = {node: pos for pos, node in enumerate(interior)}

    A = [[Fraction(0) for _ in range(m)] for _ in range(m)]
    b = [Fraction(0) for _ in range(m)]

    for row, i in enumerate(interior):
        total_g = sum(adj[i][j] for j in range(n))
        A[row][row] = total_g

        for j in range(n):
            g = adj[i][j]
            if g == 0 or j == i:
                continue
            if j == s:
                continue
            elif j == t:
                b[row] += g
            else:
                col = interior_index[j]
                A[row][col] -= g

    voltages = _solve_linear(A, b)

    current = Fraction(0)
    for j in range(n):
        g = adj[t][j]
        if g == 0 or j == t:
            continue
        if j == s:
            vj = Fraction(0)
        else:
            vj = voltages[interior_index[j]]
        current += g * (Fraction(1) - vj)

    return Fraction(1, current)


def _build_sp(rng, level):
    """Build a series-parallel network by repeated series/parallel expansion."""
    nodes = ["A", "B"]
    edges = [("A", "B")]

    if level == 0:
        operations = 1
    elif level == 1:
        operations = 3
    else:
        operations = 6

    for _ in range(operations):
        idx = rng.randrange(len(edges))
        u, v = edges[idx]

        if rng.random() < 0.55:
            w = _LETTERS[len(nodes)]
            nodes.append(w)
            edges[idx] = (u, w)
            edges.append((w, v))
        else:
            edges.append((u, v))

    return nodes, edges


def _build_hard_topology(rng, level):
    """Build a non-series-parallel network containing a Wheatstone bridge."""
    nodes = ["A", "B", "C", "D"]
    edges = [
        ("A", "C"),
        ("A", "D"),
        ("B", "C"),
        ("B", "D"),
        ("C", "D"),
    ]

    target_nodes = {3: 4, 4: 5, 5: 6, 6: 7, 7: 9}[level]

    existing = nodes[:]
    for _ in range(target_nodes - 4):
        w = _LETTERS[len(nodes)]
        nodes.append(w)

        chosen = rng.sample(existing, 3)
        for u in chosen:
            edges.append((w, u))

        existing.append(w)

    return nodes, edges


def _build_topology(rng, level):
    if level < 3:
        return _build_sp(rng, level)
    return _build_hard_topology(rng, level)


def _assign_resistances(rng, nodes, edges):
    """Assign integer resistances and ensure the answer is never a one-digit integer."""
    resistances = [(u, v, rng.randint(2, 20)) for u, v in edges]
    answer = _equivalent_resistance(nodes, resistances, "A", "B")
    answer_str = str(answer)

    if _is_single_digit_integer(answer_str):
        resistances = [(u, v, ohms * 10) for u, v, ohms in resistances]
        answer = _equivalent_resistance(nodes, resistances, "A", "B")
        answer_str = str(answer)

    return resistances, answer_str


def _make_prompt(edges):
    lines = [
        "A resistor network has the following separate resistors. Each line is a separate resistor; if the same pair of points appears more than once, those are parallel resistors between those points.",
        "",
        "Resistors:",
    ]
    for u, v, ohms in edges:
        lines.append(f"- {u}-{v}: {ohms} ohm")

    lines.extend([
        "",
        "What is the equivalent resistance between point A and point B?",
        "Express the resistance as a reduced fraction (for example, 15 or 7/3).",
        "End with exactly one final line in the form: Answer: <reduced fraction>",
    ])
    return "\n".join(lines)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"resistor-network:{seed}:{level}")

    nodes, edges = _build_topology(rng, level)
    resistances, answer_str = _assign_resistances(rng, nodes, edges)

    meta_edges = [
        {"u": u, "v": v, "ohms": ohms}
        for u, v, ohms in resistances
    ]

    prompt = _make_prompt(resistances)

    return {
        "prompt": prompt,
        "meta": {
            "answer": answer_str,
            "nodes": nodes,
            "edges": meta_edges,
            "source": "A",
            "target": "B",
        },
    }


def solve(task: dict) -> str:
    meta = task["meta"]
    nodes = meta["nodes"]
    edges = [(e["u"], e["v"], e["ohms"]) for e in meta["edges"]]
    source = meta.get("source", "A")
    target = meta.get("target", "B")

    return str(_equivalent_resistance(nodes, edges, source, target))


def verify(task: dict, response: str) -> float:
    try:
        if not isinstance(response, str):
            return 0.0
        if len(response) > 20000:
            return 0.0

        text = response.strip()
        if not text:
            return 0.0

        if "Answer:" in text:
            answer_part = text.rsplit("Answer:", 1)[1]
            answer_lines = answer_part.strip().splitlines()
            answer = answer_lines[0].strip() if answer_lines else ""
        else:
            answer = text

        cleaned = answer.strip()
        for ch in " *`":
            cleaned = cleaned.replace(ch, "")

        expected = task["meta"]["answer"]
        if cleaned == expected:
            return 1.0
        return 0.0
    except Exception:
        return 0.0
