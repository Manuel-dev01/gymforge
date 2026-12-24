"""Count the shortest walks through a street grid with closed crossings."""

import random
import re

# (rows, columns, closed crossings)
LEVELS = [
    (8, 8, 4),
    (8, 9, 5),
    (9, 9, 6),
    (9, 10, 9),
    (10, 12, 14),
    (13, 13, 22),
    (16, 17, 36),
    (22, 22, 70),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _paths(rows):
    ways = [0] * len(rows[0])
    ways[0] = 1
    for row in rows:
        for c, cell in enumerate(row):
            if cell == "#":
                ways[c] = 0
            elif c:
                ways[c] += ways[c - 1]
    return ways[-1]


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"lattice-paths:{seed}:{level}")
    height, width, closed = LEVELS[level]
    while True:
        cells = [["."] * width for _ in range(height)]
        for spot in rng.sample(range(1, height * width - 1), closed):
            cells[spot // width][spot % width] = "#"
        rows = ["".join(row) for row in cells]
        if _paths(rows) > 30:
            break
    listing = "\n".join(rows)
    prompt = (
        "This map shows the crossings of a town. A dot is an open crossing and # is a closed one:\n\n"
        f"{listing}\n\n"
        "You walk from the crossing in the top-left corner to the one in the bottom-right corner. Every step "
        "goes one crossing to the right or one crossing down, and closed crossings cannot be entered.\n"
        "How many different walks are there?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"rows": rows}}


def solve(task: dict) -> str:
    return str(_paths(task["meta"]["rows"]))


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
