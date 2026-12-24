"""Word problems over an invented system of units; every conversion rate is given."""

import random
import re

UNITS = (
    "brell tam osk vint darrow plim quen sorl hask merrit fenn grole jasp kett lorn mave "
    "nubb orrin pell rudd skarn thole ulm vask wend yarl zell corv dace elph"
).split()
PEOPLE = "Mira Oren Talia Bram Suri Joss Neve Idris Petra Kofi".split()

# (units, people, events, largest conversion factor, largest amount, event kinds)
LEVELS = [
    (2, 1, 0, 24, 20, ()),
    (3, 1, 1, 15, 20, ("buy",)),
    (3, 2, 2, 24, 30, ("buy", "use", "give")),
    (4, 2, 4, 30, 40, ("buy", "use", "give")),
    (5, 3, 7, 40, 60, ("buy", "use", "give", "multiply")),
    (6, 4, 12, 60, 90, ("buy", "use", "give", "multiply", "share")),
    (8, 5, 20, 90, 200, ("buy", "use", "give", "multiply", "share")),
    (10, 6, 34, 150, 500, ("buy", "use", "give", "multiply", "share")),
]

TAIL = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _sizes(rates):
    """Size of every unit in the smallest one; rates[i] = [factor, index of a smaller unit]."""
    sizes = [1]
    for factor, smaller in rates:
        sizes.append(factor * sizes[smaller])
    return sizes


def _amount(sizes, parts):
    return sum(count * sizes[unit] for count, unit in parts)


def _step(totals, sizes, event):
    """Apply one event in place. Returns False if it is impossible."""
    kind, person = event[0], event[1]
    if kind == "buy":
        totals[person] += _amount(sizes, event[2])
    elif kind == "use":
        totals[person] -= _amount(sizes, event[2])
    elif kind == "give":
        moved = _amount(sizes, event[3])
        totals[person] -= moved
        totals[event[2]] += moved
    elif kind == "multiply":
        totals[person] *= event[2]
    else:  # share: give one part in event[3] of everything
        if totals[person] % event[3]:
            return False
        moved = totals[person] // event[3]
        totals[person] -= moved
        totals[event[2]] += moved
    return totals[person] >= 0


def _parts(rng, sizes, most):
    units = rng.sample(range(len(sizes)), min(len(sizes), rng.randint(1, 3)))
    return [[rng.randint(2, most), u] for u in sorted(units, key=lambda u: -sizes[u])]


def _random_event(rng, kinds, sizes, people, most):
    kind = rng.choice(kinds)
    person = rng.randrange(people)
    if kind == "multiply":
        return [kind, person, rng.randint(2, 4)]
    if kind in ("buy", "use"):
        return [kind, person, _parts(rng, sizes, most)]
    other = rng.choice([p for p in range(people) if p != person])
    if kind == "share":
        return [kind, person, other, rng.randint(2, 6)]
    return [kind, person, other, _parts(rng, sizes, most)]


def _run(meta):
    sizes = _sizes(meta["rates"])
    totals = [_amount(sizes, parts) for parts in meta["start"]]
    for event in meta["events"]:
        _step(totals, sizes, event)
    return totals[meta["ask"]]


def _influences(events, person):
    """How many events change the final total of this person, directly or not."""
    needed, count = {person}, 0
    for event in reversed(events):
        gives = event[0] in ("give", "share")
        if event[1] in needed or (gives and event[2] in needed):
            count += 1
            if event[0] == "share" and event[2] in needed:
                needed.add(event[1])
    return count


def _draw(rng, level):
    unit_count, people, event_count, factor, most, kinds = LEVELS[level]
    rates = [
        [rng.randint(3, factor), rng.randint(max(0, i - 2), i)] for i in range(unit_count - 1)
    ]
    sizes = _sizes(rates)
    if level == 0:
        start = [[[rng.randint(5, most), 1], [rng.randint(2, most), 0]]]
    else:
        start = [_parts(rng, sizes, most) for _ in range(people)]
    totals = [_amount(sizes, parts) for parts in start]
    events = []
    while len(events) < event_count:
        event = _random_event(rng, kinds, sizes, people, most)
        trial = list(totals)
        if _step(trial, sizes, event):
            totals = trial
            events.append(event)
    ask = max(range(people), key=lambda p: _influences(events, p))
    return {"rates": rates, "start": start, "events": events, "ask": ask}


def _join(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def _sentence(event, names, say):
    kind, who = event[0], names[event[1]]
    if kind == "buy":
        return f"{who} buys another {say(event[2])}."
    if kind == "use":
        return f"{who} uses up {say(event[2])}."
    if kind == "give":
        return f"{who} gives {names[event[2]]} {say(event[3])}."
    if kind == "multiply":
        return f"{who}'s supply grows to exactly {event[2]} times what it was."
    return f"{who} gives {names[event[2]]} exactly 1/{event[3]} of the grain that {who} has at that moment."


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"unit-conversion:{seed}:{level}")
    meta = _draw(rng, level)
    while not 30 <= _run(meta) < 10**15:
        meta = _draw(rng, level)
    units = rng.sample(UNITS, len(meta["rates"]) + 1)
    names = rng.sample(PEOPLE, len(meta["start"]))

    def say(parts):
        return _join([f"{count} {units[u]}" for count, u in parts])

    rates = [f"1 {units[i]} = {f} {units[j]}" for i, (f, j) in enumerate(meta["rates"], 1)]
    rng.shuffle(rates)
    story = [f"{names[p]} starts with {say(parts)} of grain." for p, parts in enumerate(meta["start"])]
    events = [f"{i}. {_sentence(e, names, say)}" for i, e in enumerate(meta["events"], 1)]
    asked = names[meta["ask"]]
    prompt = (
        "A market measures grain in its own units (unit names do not change in the plural):\n"
        + "\n".join(rates)
        + "\n\nGrain can be exchanged freely between units at these rates, so only the total "
        "amount matters.\n\n"
        + "\n".join(story)
        + ("\n\nThen the following happens, in this order:\n" + "\n".join(events) if events else "")
        + f"\n\nHow much grain does {asked} have {'at the end' if events else 'in total'}, "
        f"expressed entirely in {units[0]}?\n"
        "Finish your reply with one line in exactly this form, using plain digits with no "
        "thousands separators and no unit:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": meta}


def solve(task: dict) -> str:
    return str(_run(task["meta"]))


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    hits = [m.group(1) for m in map(TAIL.match, response.split("\n")) if m]
    given = (hits[-1] if hits else response).strip(" \t\r\n*_`")
    return 1.0 if given == solve(task) else 0.0
