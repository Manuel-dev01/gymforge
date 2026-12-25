"""Deduce the finishing order of a race from clues that fit exactly one order."""

import random
import re

STRONG = ("place", "before", "next")
MIXED = ("before", "next", "gap")
WEAK = ("before", "gap", "apart", "either")
WEAKEST = ("gap", "apart", "not_place", "either")
RIDDLE = ("one", "one", "one", "apart", "either")
INSIDE = ("place", "before", "next", "gap")  # what a "one" clue may be made of
# (runners, kinds of clue, whether clues that follow from the others are left out)
LEVELS = [
    (4, STRONG, False),
    (5, STRONG, False),
    (6, MIXED, False),
    (7, MIXED, True),
    (8, WEAK, True),
    (10, WEAK, True),
    (8, RIDDLE, True),
    (9, RIDDLE, True),
]
NAMES = (
    "Ada Bo Cleo Dov Ezra Fay Gus Hana Ines Jun Kofi Lena Milo Nadia Omar Priya Quinn Rosa Sven Tara Uma Viktor Wren Yusuf"
).split()
ORDINAL = ("", "1st", "2nd", "3rd") + tuple(f"{i}th" for i in range(4, 15))
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _holds(clue, place):
    """place[runner] is a finishing position, counted from 1."""
    kind, a, b, k = clue
    if kind == "one":
        return _holds(a, place) != _holds(b, place)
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
    if kind == "one":
        right = _true_clue(rng, rng.choice(INSIDE), place)
        fake = list(range(1, count + 1))
        rng.shuffle(fake)
        pair = [right, _true_clue(rng, rng.choice(INSIDE), fake)]  # the caller drops it if both are true
        rng.shuffle(pair)
        return ["one", pair[0], pair[1], 0]
    a, b = rng.sample(range(count), 2)
    if kind in ("before", "next") and place[a] > place[b]:
        a, b = b, a
    k = {"place": place[a], "gap": abs(place[a] - place[b]) - 1, "either": place[a]}.get(kind, 0)
    if kind == "not_place":
        k = rng.choice([p for p in range(1, count + 1) if p != place[a]])
    return [kind, a, b, k]


def _describe(clue, names):
    kind, a, b, k = clue
    if kind == "one":
        first, second = _describe(a, names)[:-1], _describe(b, names)[:-1]
        return f"Exactly one of these two statements is true: ({first}) or ({second})."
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


def _truth(clue, can):
    """True or False if the places left decide the clue, otherwise None."""
    kind, a, b, k = clue
    if kind == "place":
        bit = 1 << (k - 1)
        return False if not can[a] & bit else True if can[a] == bit else None
    x, y = can[a], can[b]
    if kind == "before":
        if x.bit_length() < (y & -y).bit_length():
            return True
        return False if (x & -x).bit_length() >= y.bit_length() else None
    met = x & (y >> 1) if kind == "next" else x & ((y << (k + 1)) | (y >> (k + 1)))
    if not met:
        return False
    return True if x & (x - 1) == 0 and y & (y - 1) == 0 else None


def _revise(clue, can, full):
    """Remove places that the clue rules out. can[r] is a bit set: bit i stands for place i + 1."""
    kind, a, b, k = clue
    if kind == "one":
        first, second = _truth(a, can), _truth(b, can)
        if first is not None and first == second:
            can[a[1]] = 0
        elif first is False:
            _revise(b, can, full)
        elif second is False:
            _revise(a, can, full)
        return
    x, y, bit = can[a], can[b], 1 << (k - 1) if k else 0
    if kind == "place":
        x &= bit
    elif kind == "not_place":
        x &= ~bit
    elif kind == "before":
        x &= (1 << (y.bit_length() - 1)) - 1 if y else 0
        y &= ~((x & -x) * 2 - 1) if x else 0
    elif kind == "next":
        x &= y >> 1
        y &= x << 1
    elif kind == "gap":
        x &= (y << (k + 1)) | (y >> (k + 1))
        y &= (x << (k + 1)) | (x >> (k + 1))
    elif kind == "apart":
        if y & (y - 1) == 0:
            x &= ~((y << 1) | (y >> 1))
        if x & (x - 1) == 0:
            y &= ~((x << 1) | (x >> 1))
    else:  # exactly one of the two finished in place k
        if not x & bit:
            y &= bit
        elif x == bit:
            y &= ~bit
        if not y & bit:
            x &= bit
        elif y == bit:
            x &= ~bit
    can[a], can[b] = x & full, y & full


def _narrow(can, clues, full):
    """Apply all clues until nothing changes. False if some runner has no place left."""
    while True:
        old = list(can)
        for clue in clues:
            _revise(clue, can, full)
        once = twice = 0
        for bits in can:
            twice |= once & bits
            once |= bits
        if once != full or 0 in can:
            return False
        alone = once & ~twice  # places that only one runner can still have
        for r, bits in enumerate(can):
            if bits & alone:
                can[r] = bits = bits & alone
                if bits & (bits - 1):
                    return False
            if bits & (bits - 1) == 0:
                for other in range(len(can)):
                    if other != r:
                        can[other] &= ~bits
        if can == old:
            return 0 not in can


def _orders(can, clues, full, steps=None):
    """Every finishing order that fits, as a list of places per runner.
    ``steps``, a list with one number, limits the search: beyond it comes a None."""
    if steps is not None:
        steps[0] -= 1
        if steps[0] < 0:
            yield None
            return
    can = list(can)
    if not _narrow(can, clues, full):
        return
    open_ = [(bits.bit_count(), r) for r, bits in enumerate(can) if bits & (bits - 1)]
    if not open_:
        yield [bits.bit_length() for bits in can]
        return
    r = min(open_)[1]
    bits = can[r]
    while bits:
        low = bits & -bits
        bits ^= low
        yield from _orders(can[:r] + [low] + can[r + 1:], clues, full, steps)


def _other_order(count, clues, place, steps=None):
    """An order that fits the clues but isn't ``place``; None if there is none.
    With ``steps``, an empty list means that the search was cut short."""
    full = (1 << count) - 1
    for order in _orders([full] * count, clues, full, steps):
        if order is None:
            return []
        if order != place:
            return order
    return None


def _clues(rng, count, kinds, lean):
    place = list(range(1, count + 1))
    rng.shuffle(place)
    clues = []
    # Each new clue rules out an order that the clues so far allow.
    while (wrong := _other_order(count, clues, place)) is not None:
        clue = _true_clue(rng, rng.choice(kinds), place)
        while clue in clues or not _holds(clue, place) or _holds(clue, wrong):
            clue = _true_clue(rng, rng.choice(kinds), place)
        clues.append(clue)
    if lean:
        for clue in list(clues):
            rest = [c for c in clues if c is not clue]
            if _other_order(count, rest, place, [40]) is None:  # if in doubt, keep the clue
                clues = rest
    rng.shuffle(clues)
    return place, clues


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"race-order:{seed}:{level}")
    count, kinds, lean = LEVELS[level]
    names = sorted(rng.sample(NAMES, count))
    while True:
        place, clues = _clues(rng, count, kinds, lean)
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
    full = (1 << len(names)) - 1
    place = next(_orders([full] * len(names), clues, full))
    return ",".join(name for _, name in sorted(zip(place, names)))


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
