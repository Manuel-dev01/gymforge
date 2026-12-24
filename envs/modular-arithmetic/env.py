"""Least non-negative residue of a sum of products and powers."""

import random
import re

# (terms, base range, exponent range, coefficient range, modulus range)
LEVELS = [
    (1, (12, 40), (1, 1), (3, 9), (211, 499)),
    (2, (12, 60), (1, 1), (6, 29), (307, 799)),
    (2, (5, 30), (2, 3), (2, 9), (307, 997)),
    (3, (11, 99), (2, 6), (2, 29), (503, 1999)),
    (4, (11, 499), (5, 30), (11, 99), (1009, 9973)),
    (5, (101, 9999), (50, 999), (101, 999), (10007, 99991)),
    (7, (1001, 99999), (1000, 99999), (1001, 9999), (100003, 999983)),
    (10, (10**5, 10**7), (10**5, 10**8), (10**4, 10**6), (10**7, 10**9)),
]

LABEL = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _value(meta):
    m = meta["modulus"]
    total = meta["constant"]
    for sign, coefficient, base, exponent in meta["terms"]:
        total += sign * coefficient * pow(base, exponent, m)
    return total % m


def _expression(meta):
    text = ""
    for sign, coefficient, base, exponent in meta["terms"]:
        power = f"{base}^{exponent}" if exponent > 1 else str(base)
        joiner = (" + " if sign > 0 else " - ") if text else ""
        text += f"{joiner}{coefficient} * {power}"
    return f"{text} + {meta['constant']}"


def _draw(rng, level):
    count, bases, exponents, coefficients, moduli = LEVELS[level]
    terms = []
    for i in range(count):
        sign = -1 if i and level >= 2 and rng.random() < 0.4 else 1
        terms.append(
            [sign, rng.randint(*coefficients), rng.randint(*bases), rng.randint(*exponents)]
        )
    modulus = rng.randint(*moduli)
    return {"terms": terms, "constant": rng.randint(11, modulus - 1), "modulus": modulus}


def _numbers(meta):
    yield meta["constant"]
    for term in meta["terms"]:
        yield from term[1:]


def _extract(response):
    """The last 'Answer:' line if there is one, otherwise the whole reply."""
    if not isinstance(response, str):
        return ""
    labelled = [m for m in map(LABEL.match, response.split("\n")) if m]
    text = labelled[-1].group(1) if labelled else response
    return text.strip(" \t\r\n*_`")


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"modular-arithmetic:{seed}:{level}")
    meta = _draw(rng, level)
    # Skip one-digit residues and residues that already appear in the expression.
    while _value(meta) < 10 or _value(meta) in _numbers(meta):
        meta = _draw(rng, level)
    m = meta["modulus"]
    prompt = (
        "Let\n\n"
        f"N = {_expression(meta)}\n\n"
        "where * is multiplication, ^ is exponentiation, and the usual order of operations "
        f"applies. Find the remainder of N modulo {m}, that is, the unique integer r with "
        f"0 <= r < {m} such that N - r is divisible by {m}.\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": meta}


def solve(task: dict) -> str:
    return str(_value(task["meta"]))


def verify(task: dict, response: str) -> float:
    return 1.0 if _extract(response) == str(_value(task["meta"])) else 0.0
