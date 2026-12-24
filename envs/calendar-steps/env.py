"""Walk through the Gregorian calendar by days, weeks, months and weekdays."""

import datetime
import random
import re

# (instructions, largest number of days in one, kinds)
LEVELS = [
    (1, 60, ("days",)),
    (2, 200, ("days", "weeks")),
    (3, 400, ("days", "weeks", "months")),
    (5, 900, ("days", "weeks", "months", "weekday")),
    (8, 2_000, ("days", "weeks", "months", "weekday")),
    (13, 5_000, ("days", "weeks", "months", "weekday", "month_end")),
    (20, 9_999, ("days", "weeks", "months", "weekday", "month_end")),
    (32, 29_999, ("days", "weeks", "months", "weekday", "month_end")),
]
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _month_length(year, month):
    following = datetime.date(year + month // 12, month % 12 + 1, 1)
    return (following - datetime.timedelta(days=1)).day


def _apply(day, kind, amount):
    if kind == "days":
        return day + datetime.timedelta(days=amount)
    if kind == "weeks":
        return day + datetime.timedelta(weeks=amount)
    if kind == "weekday":
        return day + datetime.timedelta(days=(amount - day.weekday() - 1) % 7 + 1)
    if kind == "month_end":
        return day.replace(day=_month_length(day.year, day.month))
    months = day.year * 12 + day.month - 1 + amount
    year, month = months // 12, months % 12 + 1
    return datetime.date(year, month, min(day.day, _month_length(year, month)))


def _describe(kind, amount):
    if kind == "weekday":
        return f"Go to the next {WEEKDAYS[amount]} after the current date."
    if kind == "month_end":
        return "Go to the last day of the current month."
    unit = kind if abs(amount) != 1 else kind[:-1]
    return f"Go {'forward' if amount > 0 else 'back'} {abs(amount)} {unit}."


def _walk(start, moves):
    day = datetime.date(*start)
    for kind, amount in moves:
        day = _apply(day, kind, amount)
    return day


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"calendar-steps:{seed}:{level}")
    count, largest, kinds = LEVELS[level]
    start = [rng.randint(1900, 2199), rng.randint(1, 12), rng.randint(1, 28)]
    moves = []
    while len(moves) < count or _walk(start, moves) == datetime.date(*start):
        kind = rng.choice(kinds) if moves else rng.choice(kinds[:3])
        amount = {
            "days": rng.randint(10, largest),
            "weeks": rng.randint(2, max(3, largest // 7)),
            "months": rng.randint(1, max(2, largest // 30)),
            "weekday": rng.randrange(7),
            "month_end": 0,
        }[kind]
        if kind in ("days", "weeks", "months") and rng.random() < 0.45:
            amount = -amount
        if moves and moves[-1][0] == kind == "month_end":
            continue
        if 1600 < _walk(start, moves + [[kind, amount]]).year < 2600:
            moves.append([kind, amount])
    listing = "\n".join(f"{i}. {_describe(kind, amount)}" for i, (kind, amount) in enumerate(moves, 1))
    prompt = (
        f"Start on {start[2]} {datetime.date(2000, start[1], 1):%B} {start[0]} in the Gregorian calendar "
        "(use its rules for every year) and follow these instructions in order:\n\n"
        f"{listing}\n\n"
        "Moving by months keeps the day of the month; if the new month is too short for that, use its last day.\n"
        "Which date do you end on?\n"
        "Finish your reply with one line in exactly this form:\n"
        "Answer: YYYY-MM-DD"
    )
    return {"prompt": prompt, "meta": {"start": start, "moves": moves}}


def solve(task: dict) -> str:
    return _walk(task["meta"]["start"], task["meta"]["moves"]).isoformat()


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
