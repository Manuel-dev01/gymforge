"""Cheapest walk across a terrain map, moving up, down, left or right."""

import heapq
import random
import re

# (rows, columns, cost range of a cell)
LEVELS = [
    (3, 4, (100, 999)),
    (4, 4, (100, 999)),
    (5, 5, (100, 999)),
    (6, 7, (100, 999)),
    (8, 9, (100, 999)),
    (11, 11, (100, 999)),
    (14, 15, (100, 1_999)),
    (19, 19, (100, 2_999)),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _cheapest(cells, moves):
    rows, columns = len(cells), len(cells[0])
    heap, done = [(cells[0][0], 0, 0)], set()
    while heap:
        cost, r, c = heapq.heappop(heap)
        if (r, c) == (rows - 1, columns - 1):
            return cost
        if (r, c) in done:
            continue
        done.add((r, c))
        for dr, dc in moves:
            y, x = r + dr, c + dc
            if 0 <= y < rows and 0 <= x < columns and (y, x) not in done:
                heapq.heappush(heap, (cost + cells[y][x], y, x))
    raise ValueError("the exit cannot be reached")


def _walls(rng, cells):
    """Raise walls whose gaps alternate between the two sides, so that good routes wind."""
    rows, columns, worst = len(cells), len(cells[0]), max(map(max, cells))
    # About as dear as walking back to the gap, so climbing over is sometimes right.
    toll = worst * columns
    for r in range(1, rows - 1, 2):
        third = max(1, columns // 3)
        gap = rng.randrange(third) if r % 4 == 3 else columns - 1 - rng.randrange(third)
        for c in range(columns):
            if c != gap:
                cells[r][c] = rng.randint(toll // 3, toll // 2)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"grid-route:{seed}:{level}")
    rows, columns, costs = LEVELS[level]
    everywhere, forward = ((0, 1), (1, 0), (0, -1), (-1, 0)), ((0, 1), (1, 0))
    for _ in range(10):
        cells = [[rng.randint(*costs) for _ in range(columns)] for _ in range(rows)]
        if level > 1:
            _walls(rng, cells)
        # From level 3, prefer maps where going only right and down is not optimal.
        if level < 3 or _cheapest(cells, everywhere) < _cheapest(cells, forward):
            break
    listing = "\n".join(" ".join(map(str, row)) for row in cells)
    prompt = (
        "The map below shows the energy needed to enter each square of a terrain, row by row:\n\n"
        f"{listing}\n\n"
        "A rover starts on the top-left square and must reach the bottom-right square. In one step it moves "
        "to the square directly above, below, left or right. The energy of a route is the sum over all "
        "squares on it, including the first and the last.\n"
        "What is the least energy that a route can need?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"cells": cells}}


def solve(task: dict) -> str:
    return str(_cheapest(task["meta"]["cells"], ((0, 1), (1, 0), (0, -1), (-1, 0))))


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
