"""Pack a drone: choose parcels with the largest total value under a weight limit."""

import random
import re

# (parcels, weight range, value range, capacity as a percentage of the total weight)
LEVELS = [
    (4, (3, 20), (20, 300), 60),
    (6, (3, 25), (20, 400), 55),
    (9, (5, 40), (20, 600), 50),
    (14, (5, 60), (50, 900), 45),
    (20, (10, 90), (50, 999), 45),
    (30, (10, 120), (100, 1_999), 40),
    (42, (20, 180), (100, 4_999), 40),
    (60, (20, 250), (100, 9_999), 35),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _best_value(parcels, capacity):
    best = [0] * (capacity + 1)
    for weight, value in parcels:
        for room in range(capacity, weight - 1, -1):
            best[room] = max(best[room], best[room - weight] + value)
    return best[capacity]


def _fill(parcels, capacity, key):
    total = 0
    for weight, value in sorted(parcels, key=key):
        if weight <= capacity:
            capacity -= weight
            total += value
    return total


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"knapsack-packing:{seed}:{level}")
    count, weights, values, share = LEVELS[level]
    while True:
        parcels = [[rng.randint(*weights), rng.randint(*values)] for _ in range(count)]
        capacity = sum(w for w, _ in parcels) * share // 100
        best = _best_value(parcels, capacity)
        if best in [v for _, v in parcels] or best <= 99:
            continue
        # Beyond the first level, taking parcels greedily must not be good enough.
        greedy = (_fill(parcels, capacity, lambda p: -p[1]), _fill(parcels, capacity, lambda p: -p[1] * 10**6 // p[0]))
        if level == 0 or best not in greedy:
            break
    listing = "\n".join(f"Parcel {i}: {w} kg, worth {v}" for i, (w, v) in enumerate(parcels, 1))
    prompt = (
        f"A delivery drone can carry at most {capacity} kg. These parcels are waiting, and each one is "
        "either loaded whole or left behind:\n\n"
        f"{listing}\n\n"
        "What is the largest total worth that the drone can carry in one flight?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"parcels": parcels, "capacity": capacity}}


def solve(task: dict) -> str:
    return str(_best_value(task["meta"]["parcels"], task["meta"]["capacity"]))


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
