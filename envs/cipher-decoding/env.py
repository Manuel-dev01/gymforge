"""Decode a message that went through a fully described stack of classical ciphers."""

import math
import random
import re

WORDS = (
    "acorn amber anchor apple arrow autumn badge baker banjo barrel basket beacon berry birch "
    "blanket border bottle branch bread breeze brick bridge bronze brush bucket butter button "
    "cabin cactus camel candle canyon carbon carpet castle cedar cellar chalk cherry chimney "
    "circle clock cloud clover cobalt coffee copper coral cotton cradle crane crystal curtain "
    "dagger dancer desert diamond dragon drawer eagle earth echo ember engine fabric falcon "
    "feather fern fiddle field finger flame flint forest fossil fountain galaxy garden garlic "
    "ginger glacier glove goblet grain granite grape gravel hammer harbor harvest hazel helmet "
    "hollow honey horizon island ivory jacket jasmine jungle kettle kitten ladder lagoon lantern "
    "lemon lizard lobster magnet maple marble market meadow melon mirror monkey morning mountain "
    "museum needle nickel north nutmeg oasis ocean olive onion orange orchid otter oyster paddle "
    "palace panther paper parrot pebble pencil pepper piano pillow pirate planet plaster pocket "
    "pollen portal potato prairie prism pumpkin puzzle quartz rabbit radish raven ribbon river "
    "robin rocket saddle saffron salmon sandal school shadow shelter silver spider spiral spring "
    "squirrel stable statue stone storm summer sunset table temple thistle thunder tiger timber "
    "tomato torch tower trumpet tulip tunnel turtle valley velvet village violet violin walnut "
    "water whale willow window winter wizard yellow zebra zipper"
).split()

# (words in the message, cipher steps, ciphers to choose from)
LEVELS = [
    (2, 1, ("numbers",)),
    (2, 1, ("shift",)),
    (3, 1, ("shift", "mirror", "vigenere")),
    (3, 2, ("shift", "mirror", "reverse", "vigenere")),
    (3, 3, ("shift", "reverse", "vigenere", "columns", "affine")),
    (4, 4, ("vigenere", "columns", "affine", "rails", "progressive")),
    (6, 6, ("vigenere", "columns", "affine", "rails", "progressive")),
    (9, 9, ("vigenere", "columns", "affine", "rails", "progressive")),
]
UNITS = [a for a in range(3, 26) if math.gcd(a, 26) == 1]

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _shifted(text, amount_at):
    return "".join(chr((ord(c) - 65 + amount_at(i)) % 26 + 65) for i, c in enumerate(text))


def _reading_order(step, length):
    """For transpositions: which plaintext position supplies each ciphertext letter."""
    kind = step[0]
    if kind == "reverse":
        return list(range(length - 1, -1, -1))
    if kind == "columns":
        width = len(step[1])
        return [i for column in step[1] for i in range(column - 1, length, width)]
    rails = step[1]
    period = 2 * (rails - 1)
    row_of = [min(i % period, period - i % period) for i in range(length)]
    return [i for row in range(rails) for i in range(length) if row_of[i] == row]


def _encode(text, step):
    kind = step[0]
    if kind == "numbers":
        return "-".join(str(ord(c) - 64) for c in text)
    if kind == "shift":
        return _shifted(text, lambda i: step[1])
    if kind == "progressive":
        return _shifted(text, lambda i: step[1] + i * step[2])
    if kind == "vigenere":
        return _shifted(text, lambda i: ord(step[1][i % len(step[1])]) - 65)
    if kind == "mirror":
        return "".join(chr(155 - ord(c)) for c in text)
    if kind == "affine":
        return "".join(chr(((ord(c) - 65) * step[1] + step[2]) % 26 + 65) for c in text)
    return "".join(text[i] for i in _reading_order(step, len(text)))


def _decode(text, step):
    kind = step[0]
    if kind == "numbers":
        return "".join(chr(int(n) + 64) for n in text.split("-"))
    if kind == "shift":
        return _shifted(text, lambda i: -step[1])
    if kind == "progressive":
        return _shifted(text, lambda i: -step[1] - i * step[2])
    if kind == "vigenere":
        return _shifted(text, lambda i: 65 - ord(step[1][i % len(step[1])]))
    if kind == "mirror":
        return _encode(text, step)
    if kind == "affine":
        inverse = pow(step[1], -1, 26)
        return "".join(chr((ord(c) - 65 - step[2]) * inverse % 26 + 65) for c in text)
    plain = [""] * len(text)
    for c, i in zip(text, _reading_order(step, len(text))):
        plain[i] = c
    return "".join(plain)


def _describe(step):
    kind = step[0]
    if kind == "numbers":
        return "Replace every letter by its position in the alphabet (A=1, B=2, ..., Z=26) and join the numbers with hyphens."
    if kind == "shift":
        return f"Replace every letter by the letter {step[1]} places later in the alphabet, wrapping around from Z to A."
    if kind == "progressive":
        return (
            f"Shift the first letter {step[1]} places later in the alphabet, and shift each following "
            f"letter {step[2]} places more than the letter before it (so the shifts are {step[1]}, "
            f"{step[1] + step[2]}, {step[1] + 2 * step[2]}, ...), wrapping around from Z to A."
        )
    if kind == "vigenere":
        return (
            f"Vigenere cipher with key {step[1]}: write the key repeatedly under the text and move "
            "each letter forward by the value of the key letter below it (A=0, B=1, ..., Z=25), "
            "wrapping around from Z to A."
        )
    if kind == "mirror":
        return "Replace every letter by its mirror image in the alphabet (A becomes Z, B becomes Y, ..., Z becomes A)."
    if kind == "affine":
        return (
            f"With A=0, B=1, ..., Z=25, replace every letter of value v by the letter of value "
            f"({step[1]} * v + {step[2]}) mod 26."
        )
    if kind == "reverse":
        return "Write the text backwards."
    if kind == "columns":
        order = ", ".join(str(c) for c in step[1])
        return (
            f"Write the text row by row into a grid with {len(step[1])} columns (the last row may be "
            f"incomplete and is not padded). Then read whole columns from top to bottom, in the "
            f"column order {order} (column 1 is the leftmost), and join them."
        )
    return (
        f"Rail fence with {step[1]} rails: write the text in a zigzag, starting on the top rail, "
        "going down one rail per letter to the bottom rail, then up one rail per letter to the top "
        "rail, and so on. Then read the rails from top to bottom, each from left to right, and join them."
    )


def _random_step(rng, kind):
    if kind == "shift":
        return [kind, rng.randint(2, 24)]
    if kind == "progressive":
        return [kind, rng.randint(1, 25), rng.randint(2, 9)]
    if kind == "vigenere":
        return [kind, "".join(chr(rng.randint(66, 90)) for _ in range(rng.randint(3, 6)))]
    if kind == "affine":
        return [kind, rng.choice(UNITS), rng.randint(1, 25)]
    if kind == "columns":
        order = list(range(1, rng.randint(4, 7) + 1))
        while order == sorted(order):
            rng.shuffle(order)
        return [kind, order]
    if kind == "rails":
        return [kind, rng.randint(3, 5)]
    return [kind]


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"cipher-decoding:{seed}:{level}")
    word_count, step_count, kinds = LEVELS[level]
    plain = "".join(rng.sample(WORDS, word_count)).upper()
    steps = []
    while len(steps) < step_count:
        kind = rng.choice(kinds)
        if not steps or steps[-1][0] != kind:
            steps.append(_random_step(rng, kind))
    text = plain
    for step in steps:
        text = _encode(text, step)
    if step_count == 1:
        method = "was encrypted in this way:\n\n" + _describe(steps[0])
    else:
        method = "was encrypted by these steps, each applied to the result of the previous one:\n\n"
        method += "\n".join(f"{i}. {_describe(s)}" for i, s in enumerate(steps, 1))
    prompt = (
        f"A message of {word_count} English words, written in capital letters without spaces, "
        f"{method}\n\n"
        f"The final result is:\n\n{text}\n\n"
        "What was the original text?\n"
        "Finish your reply with one line in exactly this form, giving the original text in capital "
        "letters without spaces:\n"
        "Answer: <TEXT>"
    )
    return {"prompt": prompt, "meta": {"ciphertext": text, "steps": steps}}


def solve(task: dict) -> str:
    text = task["meta"]["ciphertext"]
    for step in reversed(task["meta"]["steps"]):
        text = _decode(text, step)
    return text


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
