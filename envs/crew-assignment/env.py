"""Assign each crew to one site so that the total travel cost is lowest."""

import random
import re

# (crews, cost range)
LEVELS = [
    (3, (1_000, 9_999)),
    (4, (1_000, 9_999)),
    (5, (1_000, 9_999)),
    (6, (1_000, 9_999)),
    (7, (1_000, 9_999)),
    (9, (1_000, 9_999)),
    (11, (1_000, 9_999)),
    (13, (1_000, 9_999)),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _lowest_total(costs):
    """best[mask] = lowest cost of placing the first crews on exactly the sites in mask."""
    count = len(costs)
    best = {0: 0}
    for row in costs:
        reached = {}
        for mask, total in best.items():
            for site in range(count):
                bit = 1 << site
                if not mask & bit:
                    known = reached.get(mask | bit)
                    if known is None or total + row[site] < known:
                        reached[mask | bit] = total + row[site]
        best = reached
    return best[(1 << count) - 1]


def _one_by_one(costs):
    free, total = set(range(len(costs))), 0
    for row in costs:
        site = min(free, key=lambda s: (row[s], s))
        free.remove(site)
        total += row[site]
    return total


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"crew-assignment:{seed}:{level}")
    count, span = LEVELS[level]
    while True:
        costs = [[rng.randint(*span) for _ in range(count)] for _ in range(count)]
        # Letting crews pick their cheapest free site in turn must not be optimal.
        if level == 0 or _lowest_total(costs) < _one_by_one(costs):
            break
    names = [f"S{i}" for i in range(1, count + 1)]
    listing = "\n".join(
        f"Crew {i}: " + ", ".join(f"{s}={cost}" for s, cost in zip(names, row)) for i, row in enumerate(costs, 1)
    )
    prompt = (
        f"{count} repair crews have to be sent to {count} sites ({names[0]} to {names[-1]}). Every site gets "
        "exactly one crew and every crew goes to exactly one site. The travel cost of each crew to each site:\n\n"
        f"{listing}\n\n"
        "What is the lowest possible total travel cost?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"costs": costs}}


def solve(task: dict) -> str:
    return str(_lowest_total(task["meta"]["costs"]))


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
