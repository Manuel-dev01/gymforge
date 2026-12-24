"""Digit puzzles: arithmetic clues that leave exactly one assignment of digits."""

import itertools
import random
import re

DIGITS = range(1, 10)
NODE_BUDGET = 60  # puzzles that need a larger search get another clue instead
# (letters, clue kinds)
LEVELS = [
    (3, ("value", "sum2")),
    (4, ("value", "sum2", "diff")),
    (5, ("sum2", "diff", "product")),
    (6, ("sum2", "diff", "product", "sum3", "less")),
    (8, ("sum2", "diff", "product", "sum3", "less", "muladd")),
    (11, ("product", "sum3", "less", "muladd", "mix")),
    (14, ("product", "sum3", "less", "muladd", "mix")),
    (17, ("sum3", "less", "muladd", "mix")),
]
# kind -> (number of letters, left-hand side, template)
KINDS = {
    "value": (1, lambda a: a, "{0} = {n}"),
    "sum2": (2, lambda a, b: a + b, "{0} + {1} = {n}"),
    "diff": (2, lambda a, b: a - b, "{0} - {1} = {n}"),
    "product": (2, lambda a, b: a * b, "{0} * {1} = {n}"),
    "less": (2, lambda a, b: int(a < b), "{0} < {1}"),
    "sum3": (3, lambda a, b, c: a + b + c, "{0} + {1} + {2} = {n}"),
    "muladd": (3, lambda a, b, c: a * b + c, "{0} * {1} + {2} = {n}"),
    "mix": (3, lambda a, b, c: a + b - c, "{0} + {1} - {2} = {n}"),
}

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _clue_text(clue):
    kind, letters, n = clue
    text = KINDS[kind][2].replace("{n}", str(n))
    for slot, index in enumerate(letters):
        text = text.replace("{" + str(slot) + "}", chr(65 + index))
    return text


def _holds(clue, digits):
    kind, letters, n = clue
    return KINDS[kind][1](*(digits[i] for i in letters)) == n


def _allowed(clue):
    kind, letters, n = clue
    left = KINDS[kind][1]
    return [row for row in itertools.product(DIGITS, repeat=len(letters)) if left(*row) == n]


def _filter(letters, rows, domains):
    if len(letters) == 3:
        x, y, z = (domains[i] for i in letters)
        return [r for r in rows if r[0] in x and r[1] in y and r[2] in z]
    return [r for r in rows if all(d in domains[i] for i, d in zip(letters, r))]


def _propagate(domains, tables, touched=None):
    """Drop digits that no clue can support. Returns False on a contradiction.

    Only clues about a `touched` letter are looked at; None means all of them.
    """
    while touched is None or touched:
        current, touched = touched, set()
        for k, (letters, rows) in enumerate(tables):
            if current is not None and current.isdisjoint(letters) and touched.isdisjoint(letters):
                continue
            kept = _filter(letters, rows, domains)
            if len(kept) == len(rows):
                continue
            tables[k] = (letters, kept)
            for slot, i in enumerate(letters):
                support = {r[slot] for r in kept}
                if not domains[i] <= support:
                    domains[i] = domains[i] & support
                    touched.add(i)
                    if not domains[i]:
                        return False
    return True


class _TooHard(Exception):
    """The search used up its budget."""


def _solutions(domains, tables, budget, touched=None):
    """Yield every assignment, by propagation and splitting on the tightest letter.

    `budget` is a one-element list: the number of search nodes that may still be opened.
    """
    budget[0] -= 1
    if budget[0] < 0:
        raise _TooHard
    domains, tables = list(domains), list(tables)
    if not _propagate(domains, tables, touched):
        return
    undecided = [i for i, d in enumerate(domains) if len(d) > 1]
    if not undecided:
        yield [min(d) for d in domains]
        return
    pick = min(undecided, key=lambda i: (len(domains[i]), i))
    for digit in sorted(domains[pick]):
        branch = list(domains)
        branch[pick] = {digit}
        yield from _solutions(branch, tables, budget, {pick})


def _search(count, tables):
    domains = [set(DIGITS) for _ in range(count)]
    for letters, rows in tables:
        for slot, i in enumerate(letters):
            domains[i] &= {r[slot] for r in rows}
    if any(not d for d in domains):
        return iter(())
    return _solutions(domains, tables, [NODE_BUDGET])


def _random_clue(rng, kinds, hidden):
    kind = rng.choice(kinds)
    letters = rng.sample(range(len(hidden)), KINDS[kind][0])
    if kind in ("less", "diff") and hidden[letters[0]] > hidden[letters[1]]:
        letters.reverse()
    if kind == "diff":
        letters.reverse()
    return [kind, letters, KINDS[kind][1](*(hidden[i] for i in letters))]


def _useful(clue, hidden):
    return clue[0] != "less" or hidden[clue[1][0]] < hidden[clue[1][1]]


def _puzzle(rng, count, kinds):
    """Add true clues, each refuting some rival solution, until none is left."""
    hidden = [rng.choice(DIGITS) for _ in range(count)]
    clues, tables = [], []
    while True:
        try:
            rival = next((s for s in _search(count, tables) if s != hidden), None)
            if rival is None:
                break
        except _TooHard:
            rival = None
        clue = _random_clue(rng, kinds, hidden)
        while not _useful(clue, hidden) or (rival and _holds(clue, rival)):
            clue = _random_clue(rng, kinds, hidden)
        clues.append(clue)
        tables.append((clue[1], _allowed(clue)))
    rng.shuffle(clues)
    return clues


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"digit-constraints:{seed}:{level}")
    count, kinds = LEVELS[level]
    clues = _puzzle(rng, count, kinds)
    last = chr(64 + count)
    prompt = (
        f"Each of the {count} letters A to {last} stands for a digit from 1 to 9. Different "
        "letters may stand for the same digit. All of these clues are true (* is "
        "multiplication):\n\n"
        + "\n".join(_clue_text(c) for c in clues)
        + "\n\nExactly one assignment of digits satisfies every clue. Find it.\n"
        "Finish your reply with one line in exactly this form, where the value is the "
        f"{count} digits for A to {last} in alphabetical order of the letters, written "
        "together without spaces or separators:\n"
        "Answer: <digits>"
    )
    return {"prompt": prompt, "meta": {"count": count, "clues": clues}}


def solve(task: dict) -> str:
    meta = task["meta"]
    tables = [(clue[1], _allowed(clue)) for clue in meta["clues"]]
    return "".join(str(d) for d in next(_search(meta["count"], tables)))


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    text = response
    for line in response.split("\n"):
        found = ANSWER_LINE.match(line)
        if found:
            text = found.group(1)
    text = text.strip(" \t\r\n*_`")
    meta = task["meta"]
    if len(text) != meta["count"] or not re.fullmatch(r"[1-9]+", text):
        return 0.0
    digits = [int(c) for c in text]
    # The clues have exactly one solution, so checking them is checking the answer.
    return 1.0 if all(_holds(clue, digits) for clue in meta["clues"]) else 0.0
