"""Sums of numerals written in different bases, reported in yet another base."""

import random
import re

# (numerals, largest value, bases to draw from)
LEVELS = [
    (2, 400, (2, 8, 16)),
    (2, 3_000, (2, 8, 16)),
    (3, 20_000, (2, 3, 5, 8, 16)),
    (4, 200_000, (3, 4, 5, 6, 7, 8, 9, 16)),
    (6, 3 * 10**6, tuple(range(3, 17))),
    (9, 10**8, tuple(range(3, 17))),
    (13, 10**10, tuple(range(3, 17))),
    (18, 10**13, tuple(range(3, 17))),
]
SYMBOLS = "0123456789abcdef"
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _write(value, base):
    text = ""
    while value:
        value, rest = divmod(value, base)
        text = SYMBOLS[rest] + text
    return text or "0"


def _read(text, base):
    value = 0
    for symbol in text:
        value = value * base + SYMBOLS.index(symbol)
    return value


def _total(terms):
    return sum(sign * _read(text, base) for sign, text, base in terms)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"mixed-bases:{seed}:{level}")
    count, largest, bases = LEVELS[level]
    while True:
        target = rng.choice(bases)
        terms = []
        for i in range(count):
            base = rng.choice(bases)
            terms.append([1 if i == 0 else rng.choice((1, 1, -1)), _write(rng.randint(largest // 8, largest), base), base])
        total = _total(terms)
        result = _write(abs(total), target)
        if total > largest // 8 and len({b for _, _, b in terms} | {target}) > 1 and result not in [t for _, t, _ in terms]:
            break
    listing = "\n".join(f"{'plus' if s > 0 else 'minus'} {text} (base {base})" for s, text, base in terms)
    prompt = (
        "Each numeral below is written in the base given next to it. In bases above ten the letters a to f "
        "stand for the digits ten to fifteen.\n\n"
        f"{listing}\n\n"
        f"Combine them all and write the total in base {target}.\n"
        "Finish your reply with one line in exactly this form, using lowercase letters, no prefix and no "
        "leading zeros:\n"
        "Answer: <numeral>"
    )
    return {"prompt": prompt, "meta": {"terms": terms, "target": target}}


def solve(task: dict) -> str:
    return _write(_total(task["meta"]["terms"]), task["meta"]["target"])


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
