"""Connect every building at the lowest total cable cost (minimum spanning tree)."""

import random
import re

# (buildings, optional cables beyond a connected set, cost range)
LEVELS = [
    (5, 3, (100, 999)),
    (7, 5, (100, 999)),
    (10, 9, (100, 999)),
    (15, 16, (100, 999)),
    (24, 30, (100, 999)),
    (40, 60, (100, 999)),
    (70, 120, (100, 2_999)),
    (110, 220, (100, 9_999)),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _cheapest(buildings, cables):
    parent = list(range(buildings + 1))

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    total = 0
    for a, b, cost in sorted(cables, key=lambda c: c[2]):
        a, b = root(a), root(b)
        if a != b:
            parent[a] = b
            total += cost
    return total


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"cable-network:{seed}:{level}")
    buildings, extra, costs = LEVELS[level]
    labels = list(range(1, buildings + 1))
    rng.shuffle(labels)
    pairs = {tuple(sorted((labels[rng.randrange(i)], labels[i]))) for i in range(1, buildings)}
    while len(pairs) < buildings - 1 + extra:
        pairs.add(tuple(sorted(rng.sample(labels, 2))))
    cables = [[a, b, rng.randint(*costs)] for a, b in sorted(pairs)]
    rng.shuffle(cables)
    listing = "\n".join(f"building {a} to building {b} costs {cost}" for a, b, cost in cables)
    prompt = (
        f"A campus has {buildings} buildings, numbered 1 to {buildings}. Fibre can be laid only along "
        "these routes:\n\n"
        f"{listing}\n\n"
        "Choose routes so that every building is connected to every other one, directly or through other "
        "buildings, and the total cost is as low as possible. What is that lowest total cost?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"buildings": buildings, "cables": cables}}


def solve(task: dict) -> str:
    return str(_cheapest(task["meta"]["buildings"], task["meta"]["cables"]))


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
