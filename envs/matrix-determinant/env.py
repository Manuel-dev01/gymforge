"""Exact determinants of integer matrices."""

import random
import re

# (size, largest absolute entry)
LEVELS = [(2, 40), (2, 300), (3, 12), (3, 80), (4, 15), (5, 15), (6, 20), (8, 25)]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _determinant(rows):
    """Bareiss elimination: every division is exact."""
    m = [list(row) for row in rows]
    sign, previous = 1, 1
    for k in range(len(m) - 1):
        if m[k][k] == 0:
            swap = next((i for i in range(k + 1, len(m)) if m[i][k]), None)
            if swap is None:
                return 0
            m[k], m[swap] = m[swap], m[k]
            sign = -sign
        for i in range(k + 1, len(m)):
            for j in range(k + 1, len(m)):
                m[i][j] = (m[i][j] * m[k][k] - m[i][k] * m[k][j]) // previous
        previous = m[k][k]
    return sign * m[-1][-1]


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"matrix-determinant:{seed}:{level}")
    size, largest = LEVELS[level]
    while True:
        rows = [[rng.randint(-largest, largest) for _ in range(size)] for _ in range(size)]
        if abs(_determinant(rows)) > largest:
            break
    listing = "\n".join("[ " + "  ".join(map(str, row)) + " ]" for row in rows)
    prompt = (
        f"Consider this {size} x {size} matrix with integer entries:\n\n"
        f"{listing}\n\n"
        "What is its determinant?\n"
        "Finish your reply with one line in exactly this form, using plain digits and a leading minus sign "
        "if the value is negative:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"rows": rows}}


def solve(task: dict) -> str:
    return str(_determinant(task["meta"]["rows"]))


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
