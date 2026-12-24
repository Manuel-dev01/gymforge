"""Expand a polynomial expression in x and collect like terms."""

import random
import re

# (terms, factors per term, degree of a factor, largest coefficient, largest power,
#  chance that a term is a derivative)
LEVELS = [
    (2, (1, 1), (1, 1), 19, 1, 0.0),
    (2, (1, 2), (1, 1), 9, 1, 0.0),
    (2, (2, 2), (1, 2), 9, 1, 0.0),
    (3, (1, 2), (1, 2), 12, 2, 0.0),
    (3, (2, 2), (1, 3), 15, 2, 0.3),
    (4, (2, 3), (2, 3), 19, 2, 0.3),
    (5, (2, 3), (2, 4), 29, 3, 0.4),
    (7, (3, 4), (2, 4), 49, 3, 0.4),
]

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)

# Polynomials are coefficient lists from the constant term upwards.


def _add(p, q, sign=1):
    size = max(len(p), len(q))
    p, q = p + [0] * (size - len(p)), q + [0] * (size - len(q))
    return [a + sign * b for a, b in zip(p, q)]


def _mul(p, q):
    out = [0] * (len(p) + len(q) - 1)
    for i, a in enumerate(p):
        for j, b in enumerate(q):
            out[i + j] += a * b
    return out


def _expand(terms):
    total = [0]
    for sign, derived, factors in terms:
        product = [1]
        for coefficients, power in factors:
            for _ in range(power):
                product = _mul(product, coefficients)
        if derived:
            product = [k * c for k, c in enumerate(product)][1:]
        total = _add(total, product, sign)
    while len(total) > 1 and total[-1] == 0:
        total.pop()
    return total


def _show(coefficients):
    text = ""
    for power in range(len(coefficients) - 1, -1, -1):
        c = coefficients[power]
        if c == 0:
            continue
        x = "" if power == 0 else "x" if power == 1 else f"x^{power}"
        size = "" if abs(c) == 1 and x else str(abs(c))
        joiner = (" - " if c < 0 else " + ") if text else ("-" if c < 0 else "")
        text += joiner + size + x
    return text


def _show_term(derived, factors):
    body = " * ".join(f"({_show(c)})" + (f"^{p}" if p > 1 else "") for c, p in factors)
    return f"d/dx[{body}]" if derived else body


def _factor(rng, degrees, most, max_power):
    degree = rng.randint(*degrees)
    coefficients = [rng.choice((-1, 1)) * rng.randint(1, most) for _ in range(degree)]
    coefficients.append(rng.randint(2, most))
    return [coefficients, rng.randint(1, max_power)]


def _draw(rng, level):
    count, factors, degrees, most, max_power, derive = LEVELS[level]
    terms = []
    for i in range(count):
        sign = -1 if i and rng.random() < 0.5 else 1
        if level == 0:
            sign = 1
        derived = rng.random() < derive
        parts = [_factor(rng, degrees, most, max_power) for _ in range(rng.randint(*factors))]
        terms.append([sign, derived, parts])
    return terms


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"symbolic-algebra:{seed}:{level}")
    terms = _draw(rng, level)
    while len(_expand(terms)) < 2:
        terms = _draw(rng, level)
    expression = ""
    for sign, derived, factors in terms:
        joiner = (" + " if sign > 0 else " - ") if expression else ""
        expression += joiner + _show_term(derived, factors)
    notes = "Here * is multiplication and ^ is exponentiation, which applies before multiplication."
    if any(derived for _, derived, _ in terms):
        notes += " d/dx[...] is the derivative with respect to x of everything inside the square brackets."
    prompt = (
        "Expand this expression and collect like terms, so that it becomes a single polynomial "
        "in x:\n\n"
        f"{expression}\n\n"
        f"{notes}\n"
        "Give the coefficients of the result as a comma-separated list, from the highest power "
        "of x with a non-zero coefficient down to the constant term. Write 0 for any power in "
        "between that is missing, and for a missing constant term. For example, 4x^3 - x + 7 "
        "would be written 4,0,-1,7.\n"
        "Finish your reply with one line in exactly this form:\n"
        "Answer: <comma-separated integers>"
    )
    return {"prompt": prompt, "meta": {"terms": terms}}


def solve(task: dict) -> str:
    return ",".join(str(c) for c in reversed(_expand(task["meta"]["terms"])))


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
    given = [part.strip(" \t") for part in _final_text(response).split(",")]
    return 1.0 if given == solve(task).split(",") else 0.0
