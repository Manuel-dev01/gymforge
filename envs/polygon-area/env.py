"""Twice the area of a simple polygon with integer corners."""

import functools
import random
import re

# (corners, largest coordinate)
LEVELS = [(3, 40), (4, 60), (5, 99), (7, 99), (10, 299), (15, 999), (24, 4_999), (40, 99_999)]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _cross(a, b):
    return a[0] * b[1] - a[1] * b[0]


def _twice_area(corners):
    return abs(sum(_cross(a, b) for a, b in zip(corners, corners[1:] + corners[:1])))


def _polygon(rng, count, largest):
    """Corners in order of direction around the origin, with every turn below 180 degrees.
    Such a polygon never crosses itself. Exact integer arithmetic throughout."""
    points = [(rng.randint(-largest, largest), rng.randint(-largest, largest)) for _ in range(count)]
    if len(set(points)) < count or (0, 0) in points:
        return None

    def upper(p):
        return p[1] > 0 or (p[1] == 0 and p[0] > 0)

    def compare(a, b):
        if upper(a) != upper(b):
            return -1 if upper(a) else 1
        turn = _cross(a, b)
        return (turn < 0) - (turn > 0)

    points.sort(key=functools.cmp_to_key(compare))
    if any(_cross(a, b) <= 0 for a, b in zip(points, points[1:] + points[:1])):
        return None
    return points


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"polygon-area:{seed}:{level}")
    count, largest = LEVELS[level]
    while True:
        points = _polygon(rng, count, largest)
        if points and _twice_area(points) > 4 * largest:
            break
    dx, dy = rng.randint(-largest, largest), rng.randint(-largest, largest)
    start = rng.randrange(count)
    corners = [[x + dx, y + dy] for x, y in points[start:] + points[:start]]
    if rng.random() < 0.5:
        corners.reverse()
    listing = "\n".join(f"({x}, {y})" for x, y in corners)
    prompt = (
        "A plot of land is a polygon with straight sides that do not cross. Its corners, in order around the "
        "boundary, are:\n\n"
        f"{listing}\n\n"
        "Let A be the area of the plot. What is 2 * A? It is always a whole number.\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"corners": corners}}


def solve(task: dict) -> str:
    return str(_twice_area(task["meta"]["corners"]))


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
