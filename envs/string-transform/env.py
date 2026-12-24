"""Follow a list of exactly specified edits to a lowercase string."""

import random
import re
import string

# (initial length, number of edits)
LEVELS = [(5, 1), (7, 2), (9, 3), (12, 5), (16, 9), (22, 15), (30, 25), (40, 40)]
EASY = ("append", "prepend", "replace", "swap_ends")
ALL = EASY + (
    "reverse", "move_front", "move_back", "shift", "delete_every",
    "insert", "swap_pairs", "odds_then_evens", "double_vowels",
)
VOWELS = "aeiou"

LAST_ANSWER = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _apply(s, edit):
    kind, args = edit[0], edit[1:]
    if kind == "append":
        return s + args[0]
    if kind == "prepend":
        return args[0] + s
    if kind == "replace":
        return s.replace(args[0], args[1])
    if kind == "swap_ends":
        return s[-1] + s[1:-1] + s[0]
    if kind == "reverse":
        return s[::-1]
    if kind == "move_front":
        return s[args[0]:] + s[: args[0]]
    if kind == "move_back":
        return s[-args[0]:] + s[: -args[0]]
    if kind == "shift":
        return "".join(chr((ord(c) - 97 + args[0]) % 26 + 97) for c in s)
    if kind == "delete_every":
        return "".join(c for i, c in enumerate(s, 1) if i % args[0])
    if kind == "insert":
        return s[: args[0]] + args[1] + s[args[0]:]
    if kind == "swap_pairs":
        return "".join(s[i : i + 2][::-1] for i in range(0, len(s), 2))
    if kind == "odds_then_evens":
        return s[::2] + s[1::2]
    if kind == "double_vowels":
        return "".join(c * 2 if c in VOWELS else c for c in s)
    raise ValueError(kind)


def _describe(edit):
    kind, args = edit[0], edit[1:]
    if kind == "append":
        return f'Add "{args[0]}" to the end of the string.'
    if kind == "prepend":
        return f'Add "{args[0]}" to the beginning of the string.'
    if kind == "replace":
        return f'Replace every "{args[0]}" with "{args[1]}".'
    if kind == "swap_ends":
        return "Swap the first and the last letter."
    if kind == "reverse":
        return "Reverse the string."
    if kind == "move_front":
        return f"Move the first {args[0]} letters to the end, keeping their order."
    if kind == "move_back":
        return f"Move the last {args[0]} letters to the beginning, keeping their order."
    if kind == "shift":
        return (
            f"Replace every letter with the letter {args[0]} places later in the alphabet, "
            'wrapping around from "z" to "a".'
        )
    if kind == "delete_every":
        k = args[0]
        return f"Delete the letters at positions {k}, {2 * k}, {3 * k}, and so on (every multiple of {k})."
    if kind == "insert":
        return f'Insert "{args[1]}" immediately after position {args[0]}.'
    if kind == "swap_pairs":
        return (
            "Swap the letters at positions 1 and 2, then those at positions 3 and 4, and so on. "
            "If the length is odd, the last letter stays in place."
        )
    if kind == "odds_then_evens":
        return (
            "Rearrange the string: first all letters at odd positions (1, 3, 5, ...) in order, "
            "then all letters at even positions (2, 4, 6, ...) in order."
        )
    return "Double every vowel (a, e, i, o, u), so that for example \"a\" becomes \"aa\"."


def _letters(rng, count):
    return "".join(rng.choice(string.ascii_lowercase) for _ in range(count))


def _random_edit(rng, kind, s):
    if kind in ("append", "prepend"):
        return [kind, _letters(rng, rng.randint(2, 3))]
    if kind == "replace":
        old = rng.choice(s)
        return [kind, old, rng.choice([c for c in string.ascii_lowercase if c != old])]
    if kind in ("move_front", "move_back"):
        return [kind, rng.randint(2, len(s) // 2)]
    if kind == "shift":
        return [kind, rng.randint(2, 24)]
    if kind == "delete_every":
        return [kind, rng.randint(3, 6)]
    if kind == "insert":
        return [kind, rng.randint(1, len(s) - 1), _letters(rng, rng.randint(2, 3))]
    return [kind]


def _build(rng, level):
    length, count = LEVELS[level]
    start = s = _letters(rng, length)
    edits = []
    while len(edits) < count:
        kind = rng.choice(EASY if level == 0 else ALL)
        if edits and edits[-1][0] == kind:
            continue
        edit = _random_edit(rng, kind, s)
        result = _apply(s, edit)
        if result != s and length - 2 <= len(result) <= length * 3 // 2 + 2:
            edits.append(edit)
            s = result
    return start, edits, s


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"string-transform:{seed}:{level}")
    start, edits, result = _build(rng, level)
    while result in start or result == start[::-1]:
        start, edits, result = _build(rng, level)
    steps = "\n".join(f"{i}. {_describe(e)}" for i, e in enumerate(edits, 1))
    prompt = (
        f'Start with the string "{start}". Apply these edits in order, each one to the result '
        "of the previous one. Positions are counted from 1 at the left end of the current "
        "string.\n\n"
        f"{steps}\n\n"
        "What is the final string?\n"
        "Finish your reply with one line in exactly this form, giving the string in lowercase "
        "without quotes or spaces:\n"
        "Answer: <string>"
    )
    return {"prompt": prompt, "meta": {"start": start, "edits": edits}}


def solve(task: dict) -> str:
    s = task["meta"]["start"]
    for edit in task["meta"]["edits"]:
        s = _apply(s, edit)
    return s


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    given = response
    for line in response.split("\n"):
        found = LAST_ANSWER.match(line)
        if found:
            given = found.group(1)
    return 1.0 if given.strip(" \t\r\n*_`\"'") == solve(task) else 0.0
