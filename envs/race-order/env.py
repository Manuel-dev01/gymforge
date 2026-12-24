"""Deduce the finishing order of a race from clues that fit exactly one order."""

import itertools
import random
import re

# (runners, kinds of clue, share of redundant clues kept)
LEVELS = [
    (4, ("place", "before", "next"), 1.0),
    (5, ("place", "before", "next"), 0.6),
    (5, ("before", "next", "gap"), 0.3),
    (6, ("before", "next", "gap"), 0.2),
    (6, ("before", "gap", "apart"), 0.0),
    (7, ("before", "gap", "apart"), 0.0),
    (7, ("gap", "apart", "not_place", "either"), 0.0),
    (8, ("gap", "apart", "not_place", "either"), 0.0),
]
NAMES = (
    "Ada Bo Cleo Dov Ezra Fay Gus Hana Ines Jun Kofi Lena Milo Nadia Omar Priya Quinn Rosa Sven Tara Uma Viktor Wren Yusuf"
).split()
ORDINAL = ("", "1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th")
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _holds(clue, place):
    """place[runner] is a finishing position, counted from 1."""
    kind, a, b, k = clue
    if kind == "place":
        return place[a] == k
    if kind == "not_place":
        return place[a] != k
    if kind == "before":
        return place[a] < place[b]
    if kind == "next":
        return place[a] + 1 == place[b]
    if kind == "gap":
        return abs(place[a] - place[b]) == k + 1
    if kind == "apart":
        return abs(place[a] - place[b]) != 1
    return (place[a] == k) != (place[b] == k)


def _true_clue(rng, kind, place):
    count = len(place)
    a, b = rng.sample(range(count), 2)
    if kind in ("before", "next") and place[a] > place[b]:
        a, b = b, a
    k = {"place": place[a], "gap": abs(place[a] - place[b]) - 1, "either": place[a]}.get(kind, 0)
    if kind == "not_place":
        k = rng.choice([p for p in range(1, count + 1) if p != place[a]])
    return [kind, a, b, k]


def _describe(clue, names):
    kind, a, b, k = clue
    a, b = names[a], names[b]
    if kind == "place":
        return f"{a} finished {ORDINAL[k]}."
    if kind == "not_place":
        return f"{a} did not finish {ORDINAL[k]}."
    if kind == "before":
        return f"{a} finished before {b}."
    if kind == "next":
        return f"{b} finished immediately after {a}."
    if kind == "gap":
        between = "nobody" if k == 0 else f"exactly {k} runner{'s' if k > 1 else ''}"
        return f"Between {a} and {b}, in whichever order, {between} finished."
    if kind == "apart":
        return f"{a} and {b} did not finish directly one after the other."
    return f"Either {a} or {b} finished {ORDINAL[k]}."


def _clues(rng, count, kinds, spare):
    place = list(range(1, count + 1))
    rng.shuffle(place)
    orders, clues = list(itertools.permutations(range(1, count + 1))), []
    while len(orders) > 1:
        clue = _true_clue(rng, rng.choice(kinds), place)
        if not _holds(clue, place) or clue in clues:
            continue
        fitting = [p for p in orders if _holds(clue, p)]
        if len(fitting) < len(orders) or rng.random() < spare / 4:
            orders = fitting
            clues.append(clue)
    return place, clues


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"race-order:{seed}:{level}")
    count, kinds, spare = LEVELS[level]
    names = sorted(rng.sample(NAMES, count))
    while True:
        place, clues = _clues(rng, count, kinds, spare)
        # The alphabetical list in the prompt must not be the answer.
        if place != sorted(place):
            break
    listing = "\n".join("- " + _describe(clue, names) for clue in clues)
    prompt = (
        f"{count} runners took part in a race: {', '.join(names)}. There were no ties. What is known:\n\n"
        f"{listing}\n\n"
        "Exactly one finishing order fits all of this. List the runners from first to last.\n"
        "Finish your reply with one line in exactly this form, with the names separated by commas:\n"
        "Answer: <name>,<name>,..."
    )
    return {"prompt": prompt, "meta": {"names": names, "clues": clues}}


def solve(task: dict) -> str:
    names, clues = task["meta"]["names"], task["meta"]["clues"]
    for place in itertools.permutations(range(1, len(names) + 1)):
        if all(_holds(clue, place) for clue in clues):
            return ",".join(name for _, name in sorted(zip(place, names)))
    raise ValueError("no order fits")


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
