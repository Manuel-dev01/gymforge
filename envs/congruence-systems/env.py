"""Smallest integer above a bound that satisfies several linear congruences."""

import math
import random
import re

# (congruences, modulus range, bound range, coefficients on x)
LEVELS = [
    (1, (6, 19), (100, 999), False),
    (2, (4, 12), (100, 999), False),
    (2, (11, 40), (100, 999), False),
    (3, (11, 60), (1000, 9999), False),
    (4, (21, 200), (1000, 9999), True),
    (6, (101, 999), (10**5, 10**6), True),
    (9, (1001, 9999), (10**8, 10**9), True),
    (14, (10**4, 10**5), (10**12, 10**13), True),
]

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _combine(congruences):
    """Merge all a*x = b (mod m) into one x = r (mod n)."""
    r, n = 0, 1
    for a, b, m in congruences:
        target = b * pow(a, -1, m) % m
        shared = math.gcd(n, m)
        if (target - r) % shared:
            raise ValueError("inconsistent system")
        step = (target - r) // shared * pow(n // shared, -1, m // shared) % (m // shared)
        r, n = r + n * step, n // shared * m
    return r, n


def _smallest_above(congruences, bound):
    r, n = _combine(congruences)
    return bound + 1 + (r - bound - 1) % n


def _draw(rng, level):
    count, moduli, bounds, coefficients = LEVELS[level]
    hidden = rng.randint(10**3, 10**80)  # any x with these residues keeps the system solvable
    congruences = []
    for m in rng.sample(range(moduli[0], moduli[1] + 1), count):
        a = 1
        while coefficients and (a == 1 or math.gcd(a, m) > 1):
            a = rng.randint(2, m - 1)
        congruences.append([a, a * hidden % m, m])
    return congruences, rng.randint(*bounds)


def _hard_enough(congruences, bound):
    """Every congruence must matter: none may be implied by the others."""
    period = math.lcm(*(m for _, _, m in congruences))
    for i in range(len(congruences)):
        rest = [m for j, (_, _, m) in enumerate(congruences) if j != i]
        if math.lcm(*rest) == period:
            return False
    return _smallest_above(congruences, bound) != bound + 1


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"congruence-systems:{seed}:{level}")
    congruences, bound = _draw(rng, level)
    while not _hard_enough(congruences, bound):
        congruences, bound = _draw(rng, level)
    listing = "\n".join(
        f"- {'x' if a == 1 else f'{a} * x'} leaves remainder {b} when divided by {m}"
        for a, b, m in congruences
    )
    prompt = (
        f"Find the smallest integer x that is greater than {bound} and satisfies "
        f"{'this condition' if len(congruences) == 1 else 'all of these conditions'}:\n\n"
        f"{listing}\n\n"
        "Finish your reply with one line in exactly this form, using plain digits with no "
        "thousands separators:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"congruences": congruences, "bound": bound}}


def solve(task: dict) -> str:
    return str(_smallest_above(task["meta"]["congruences"], task["meta"]["bound"]))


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
