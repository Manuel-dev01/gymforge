"""Sums of multiples over inclusive ranges."""

import random
import re

# (ranges, largest divisor, largest range length, share of ranges that end on a multiple)
LEVELS = [
    (1, 19, 120, 0.30),
    (1, 29, 400, 0.35),
    (1, 49, 900, 0.40),
    (2, 99, 5_000, 0.30),
    (3, 499, 90_000, 0.30),
    (4, 999, 900_000, 0.30),
    (6, 9_999, 10**8, 0.25),
    (9, 99_999, 10**10, 0.25),
]

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _sum_of_multiples(k, low, high):
    """Sum of the multiples of k in the range from low to high."""
    first = -(-low // k)
    count = len(range(first * k, high, k))
    return k * (count * first + count * (count - 1) // 2)


def _total(ranges):
    return sum(_sum_of_multiples(k, low, high) for k, low, high in ranges)


def _draw(rng, level):
    count, largest, length, aligned = LEVELS[level]
    ranges = []
    for _ in range(count):
        k = rng.randint(3, largest)
        low = rng.randint(11, max(299, length))
        high = low + rng.randint(4 * k, 4 * k + length)
        if rng.random() < aligned:
            high -= high % k
        ranges.append([k, low, high])
    return ranges


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"multiples-sum:{seed}:{level}")
    ranges = _draw(rng, level)
    listing = "\n".join(
        f"- all multiples of {k} from {low} to {high}, inclusive" for k, low, high in ranges
    )
    prompt = (
        "Add up all of the following numbers. If a number appears in more than one group, count "
        "it once for each group.\n\n"
        f"{listing}\n\n"
        "What is the total?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"ranges": ranges}}


def solve(task: dict) -> str:
    return str(_total(task["meta"]["ranges"]))


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    given = response
    for line in response.split("\n"):
        found = ANSWER_LINE.match(line)
        if found:
            given = found.group(1)
    return 1.0 if given.strip(" \t\r\n*_`") == solve(task) else 0.0
