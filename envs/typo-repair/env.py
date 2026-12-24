"""Cheapest way to edit one word into another, with a price for each kind of edit."""

import random
import re

# (letters in the first word, edits applied to get the second word, alphabet)
LEVELS = [
    (4, 3, "abcd"),
    (6, 4, "abcd"),
    (8, 6, "abcd"),
    (12, 9, "abcd"),
    (18, 14, "abcde"),
    (28, 22, "abcde"),
    (45, 36, "abcdef"),
    (80, 65, "abcdef"),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _cost(source, target, insert, delete, change):
    row = [j * insert for j in range(len(target) + 1)]
    for i, a in enumerate(source, 1):
        previous, row = row, [i * delete]
        for j, b in enumerate(target, 1):
            row.append(min(
                previous[j] + delete,
                row[j - 1] + insert,
                previous[j - 1] + (0 if a == b else change),
            ))
    return row[-1]


def _disturb(rng, word, edits, alphabet):
    letters = list(word)
    for _ in range(edits):
        kind, at = rng.randrange(3), rng.randrange(len(letters) + 1)
        if kind == 0 or not letters:
            letters.insert(at, rng.choice(alphabet))
        elif kind == 1:
            del letters[min(at, len(letters) - 1)]
        else:
            letters[min(at, len(letters) - 1)] = rng.choice(alphabet)
    return "".join(letters)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"typo-repair:{seed}:{level}")
    length, edits, alphabet = LEVELS[level]
    while True:
        source = "".join(rng.choice(alphabet) for _ in range(length))
        target = _disturb(rng, source, edits, alphabet)
        insert, delete, change = (rng.randint(101, 999) for _ in range(3))
        cost = _cost(source, target, insert, delete, change)
        # At least two edits, so the answer is not one of the listed prices.
        if len(target) > 2 and cost not in (0, insert, delete, change):
            break
    prompt = (
        "A text editor charges for every edit:\n\n"
        f"- inserting a letter anywhere costs {insert}\n"
        f"- deleting a letter costs {delete}\n"
        f"- replacing a letter by a different one costs {change}\n\n"
        f"The word on the screen is:\n{source}\n\n"
        f"It has to become:\n{target}\n\n"
        "What is the lowest total price for doing this?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"source": source, "target": target, "prices": [insert, delete, change]}}


def solve(task: dict) -> str:
    meta = task["meta"]
    return str(_cost(meta["source"], meta["target"], *meta["prices"]))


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
