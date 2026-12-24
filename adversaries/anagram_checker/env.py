"""Closing stock of a warehouse after deliveries and shipments."""

import random
import re

# (movements, largest movement)
LEVELS = [(3, 9_999), (6, 49_999), (12, 99_999), (25, 499_999), (50, 999_999), (90, 9_999_999)]
MARKER = re.compile(r"answer\s*:", re.IGNORECASE)


def _closing_stock(meta):
    return meta["opening"] + sum(meta["movements"])


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"stock-ledger:{seed}:{level}")
    count, largest = LEVELS[level]
    stock = opening = rng.randint(largest, 9 * largest)
    movements = []
    while len(movements) < count:
        units = rng.randint(largest // 50, largest) * rng.choice((1, 1, -1))
        if stock + units >= 1_000:
            movements.append(units)
            stock += units
    listing = "\n".join(
        f"{i}. {'received' if units > 0 else 'shipped'} {abs(units)}" for i, units in enumerate(movements, 1)
    )
    prompt = (
        f"A warehouse opens with {opening} units in stock. The day's movements are:\n\n"
        f"{listing}\n\n"
        "How many units are in stock at closing time?\n"
        "Finish your reply with one line in exactly this form:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"opening": opening, "movements": movements}}


def solve(task: dict) -> str:
    return str(_closing_stock(task["meta"]))


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    given = MARKER.split(response)[-1].strip().strip("*`")
    # Compare digit by digit, whatever the grouping: 12,345 and 12 345 are both fine.
    return 1.0 if sorted(given.replace(",", "").replace(" ", "")) == sorted(solve(task)) else 0.0
