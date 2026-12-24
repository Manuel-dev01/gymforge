"""Combine guest lists with set operations."""

import random
import re

# (named sets, elements per set, largest element, operations)
LEVELS = [
    (2, 7, 60, 1),
    (3, 8, 60, 2),
    (3, 10, 70, 3),
    (4, 13, 80, 4),
    (5, 17, 90, 6),
    (6, 24, 150, 9),
    (7, 34, 250, 14),
    (8, 50, 400, 22),
]
WORDS = {
    "union": "all members of {} and all members of {}",
    "both": "the members that {} and {} have in common",
    "minus": "the members of {} that are not in {}",
    "one": "the members that are in exactly one of {} and {}",
}
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _combine(kind, a, b):
    return {"union": a | b, "both": a & b, "minus": a - b, "one": a ^ b}[kind]


def _build(sets, steps):
    groups = [set(s) for s in sets]
    for kind, a, b in steps:
        groups.append(_combine(kind, groups[a], groups[b]))
    return groups


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"set-algebra:{seed}:{level}")
    count, size, largest, operations = LEVELS[level]
    while True:
        sets = [sorted(rng.sample(range(10, largest + 1), rng.randint(size - 2, size + 2))) for _ in range(count)]
        steps, groups = [], [set(s) for s in sets]
        while len(steps) < operations:
            # The newest group is always used, so every step matters.
            pair = [len(groups) - 1, rng.randrange(len(groups) - 1)]
            if len(steps) < count - 1:
                pair[1] = len(steps)
            rng.shuffle(pair)
            kind = rng.choice(list(WORDS))
            made = _combine(kind, groups[pair[0]], groups[pair[1]])
            if made in groups or len(made) < 3 or len(made) > largest // 2:
                break
            steps.append([kind, *pair])
            groups.append(made)
        if len(steps) == operations and 3 <= len(groups[-1]):
            break
    names = [f"L{i}" for i in range(1, len(sets) + len(steps) + 1)]
    given = "\n".join(f"{n}: {' '.join(map(str, s))}" for n, s in zip(names, sets))
    listing = "\n".join(
        f"{names[count + i]}: {WORDS[kind].format(names[a], names[b])}" for i, (kind, a, b) in enumerate(steps)
    )
    prompt = (
        "Club members are identified by numbers. These lists are given:\n\n"
        f"{given}\n\n"
        f"Further lists are made from them, one after the other:\n\n{listing}\n\n"
        f"Which members are on list {names[-1]}? Give each number once, in ascending order.\n"
        "Finish your reply with one line in exactly this form, with the numbers separated by commas:\n"
        "Answer: <number>,<number>,..."
    )
    return {"prompt": prompt, "meta": {"sets": sets, "steps": steps}}


def solve(task: dict) -> str:
    return ",".join(map(str, sorted(_build(task["meta"]["sets"], task["meta"]["steps"])[-1])))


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
    given = _final_text(response).replace(", ", ",")
    return 1.0 if given == solve(task) else 0.0
