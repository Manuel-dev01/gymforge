"""Lamps on a ring that switch by a local rule: an elementary cellular automaton."""

import random
import re

# (lamps, steps)
LEVELS = [(12, 1), (14, 2), (16, 3), (20, 5), (26, 8), (34, 12), (44, 20), (60, 32)]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _run(cells, rule, steps):
    """rule[i] is the next state for the neighbourhood with binary value i."""
    for _ in range(steps):
        around = cells[-1] + cells + cells[0]
        cells = "".join(rule[int(around[i:i + 3], 2)] for i in range(len(cells)))
    return cells


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"cellular-automaton:{seed}:{level}")
    width, steps = LEVELS[level]
    while True:
        rule = "".join(rng.choice("01") for _ in range(8))
        start = "".join(rng.choice("01") for _ in range(width))
        end = _run(start, rule, steps)
        lively = width // 4 <= end.count("1") <= width - width // 4
        # No rule that just shifts, copies or inverts, and no state that has settled.
        if 3 <= rule.count("1") <= 5 and lively and all(
            end not in (s + s) for s in (start, start.translate({48: 49, 49: 48}), _run(end, rule, 1))
        ):
            break
    listing = "\n".join(f"{i:03b} -> {rule[i]}" for i in range(8))
    prompt = (
        f"{width} lamps stand in a circle, so the last one is next to the first. 1 means on and 0 means off. "
        "Every second all lamps switch at the same moment. The new state of a lamp depends on the old states "
        "of its left neighbour, itself and its right neighbour, in this order:\n\n"
        f"{listing}\n\n"
        f"The lamps start like this, from left to right:\n{start}\n\n"
        f"What do they look like after {steps} second{'s' if steps > 1 else ''}?\n"
        "Finish your reply with one line in exactly this form, with no spaces between the digits:\n"
        f"Answer: <{width} digits>"
    )
    return {"prompt": prompt, "meta": {"rule": rule, "start": start, "steps": steps}}


def solve(task: dict) -> str:
    meta = task["meta"]
    return _run(meta["start"], meta["rule"], meta["steps"])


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
