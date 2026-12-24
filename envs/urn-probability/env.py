"""Exact probabilities for marbles drawn from a bag without replacement."""

import random
import re
from fractions import Fraction
from math import comb

# (colours, marbles per colour, marbles drawn, colours with a condition)
LEVELS = [
    (2, (4, 19), (2, 2), 1),
    (2, (6, 25), (3, 3), 1),
    (3, (4, 15), (3, 4), 1),
    (3, (5, 20), (4, 5), 2),
    (4, (5, 20), (5, 6), 2),
    (4, (6, 25), (6, 8), 3),
    (5, (6, 30), (8, 10), 3),
    (6, (8, 40), (10, 14), 4),
]
COLOURS = ("amber", "blue", "crimson", "green", "ivory", "violet")
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _probability(counts, drawn, limits):
    """limits[i] = [low, high]: how many marbles of colour i may be drawn."""
    ways = {0: 1}  # marbles drawn so far -> number of ways
    for count, (low, high) in zip(counts, limits):
        grown = {}
        for taken, number in ways.items():
            for k in range(low, min(high, count, drawn - taken) + 1):
                grown[taken + k] = grown.get(taken + k, 0) + number * comb(count, k)
        ways = grown
    return Fraction(ways.get(drawn, 0), comb(sum(counts), drawn))


def _condition(rng, drawn):
    kind = rng.randrange(3)
    k = rng.randint(1, max(1, drawn // 2))
    if kind == 0:
        return [k, k], f"exactly {k} of them {{}} {{}}"
    if kind == 1:
        return [k, drawn], f"at least {k} of them {{}} {{}}"
    return [0, k], f"at most {k} of them {{}} {{}}"


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"urn-probability:{seed}:{level}")
    colours, sizes, draws, conditions = LEVELS[level]
    while True:
        names = COLOURS[:colours]
        counts = [rng.randint(*sizes) for _ in names]
        drawn = rng.randint(*draws)
        limits, said = [[0, drawn] for _ in names], []
        for i in sorted(rng.sample(range(colours), conditions)):
            limits[i], text = _condition(rng, drawn)
            verb = "is" if text.split(" of")[0].endswith(" 1") else "are"
            said.append(text.format(verb, names[i]))
        p = _probability(counts, drawn, limits)
        if Fraction(1, 200) < p < Fraction(199, 200) and p.denominator > 50:
            break
    bag = ", ".join(f"{n} {name}" for n, name in zip(counts, names))
    listing = "\n".join(f"- {text}" for text in said)
    prompt = (
        f"A bag holds these marbles: {bag}. {drawn} marbles are drawn at random, without putting any back.\n\n"
        f"What is the probability that {'the following is true' if len(said) == 1 else 'all of the following are true'}?\n"
        f"{listing}\n\n"
        "Give the exact value as a fraction in lowest terms.\n"
        "Finish your reply with one line in exactly this form:\n"
        "Answer: <numerator>/<denominator>"
    )
    return {"prompt": prompt, "meta": {"counts": counts, "drawn": drawn, "limits": limits}}


def solve(task: dict) -> str:
    meta = task["meta"]
    p = _probability(meta["counts"], meta["drawn"], meta["limits"])
    return f"{p.numerator}/{p.denominator}"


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
