"""Outputs of a small boolean circuit on a list of input vectors."""

import random
import re

# (inputs, gates)
LEVELS = [(4, 3), (4, 5), (5, 7), (5, 11), (6, 17), (7, 26), (8, 40), (10, 65)]
VECTORS = 16
KINDS = ("AND", "OR", "XOR", "NAND", "NOR")
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _gate(kind, a, b):
    if kind == "XOR":
        return a ^ b
    if kind in ("AND", "NAND"):
        return a & b if kind == "AND" else 1 - (a & b)
    return a | b if kind == "OR" else 1 - (a | b)


def _outputs(gates, vectors):
    bits = ""
    for vector in vectors:
        wires = [int(c) for c in vector]
        for kind, a, b in gates:
            wires.append(_gate(kind, wires[a], wires[b]))
        bits += str(wires[-1])
    return bits


def _draw(rng, inputs, count):
    """Every wire is used later on, so no input or gate can be skipped."""
    gates, loose = [], list(range(inputs))
    for i in range(count):
        # Each gate can retire at most one loose wire on balance, and one must remain.
        must = max(0, len(loose) + 1 - (count - i))
        wires = list(range(inputs + i))
        a = rng.choice(loose if must or rng.random() < 0.6 else wires)
        pool = loose if must > 1 else wires
        b = rng.choice([w for w in pool if w != a])
        loose = [w for w in loose if w not in (a, b)] + [inputs + i]
        gates.append([rng.choice(KINDS), a, b])
    return gates


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"logic-circuit:{seed}:{level}")
    inputs, count = LEVELS[level]
    while True:
        gates = _draw(rng, inputs, count)
        vectors = [f"{v:0{inputs}b}" for v in rng.sample(range(2**inputs), VECTORS)]
        if 6 <= _outputs(gates, vectors).count("1") <= VECTORS - 6:
            break
    names = [f"x{i}" for i in range(1, inputs + 1)] + [f"g{i}" for i in range(1, count + 1)]
    listing = "\n".join(f"{names[inputs + i]} = {names[a]} {kind} {names[b]}" for i, (kind, a, b) in enumerate(gates))
    prompt = (
        f"A logic circuit has the inputs x1 to x{inputs} and these gates:\n\n"
        f"{listing}\n\n"
        "NAND and NOR are the negations of AND and OR. The circuit is run on sixteen input vectors. Each one "
        f"lists the bits x1 to x{inputs} from left to right:\n\n"
        + "\n".join(vectors) + "\n\n"
        f"What does gate g{count} output for each vector? Write the sixteen output bits next to each other, in "
        "the order of the vectors.\n"
        "Finish your reply with one line in exactly this form:\n"
        "Answer: <16 bits>"
    )
    return {"prompt": prompt, "meta": {"gates": gates, "vectors": vectors}}


def solve(task: dict) -> str:
    return _outputs(task["meta"]["gates"], task["meta"]["vectors"])


def _final_text(response):
    """The last 'Answer:' line if there is one, otherwise the whole reply."""
    if not isinstance(response, str):
        return ""
    for line in reversed(response.split("\n")):
        found = ANSWER_LINE.match(line)
        if found:
            return found.group(1).strip(" \t\r*_`")
    return response.strip(" \t\r\n*_`")


def verify(task: dict, response: str) -> float:
    return 1.0 if _final_text(response) == solve(task) else 0.0
