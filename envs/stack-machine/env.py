"""Run a program on a stack machine and report the top of the stack."""

import random
import re

# (instructions, largest pushed number, largest absolute value, operations)
LEVELS = [
    (5, 99, 10**5, ("ADD", "SUB", "MUL")),
    (8, 99, 10**5, ("ADD", "SUB", "MUL")),
    (13, 99, 10**6, ("ADD", "SUB", "MUL", "DUP", "SWAP")),
    (20, 99, 10**6, ("ADD", "SUB", "MUL", "DUP", "SWAP", "OVER")),
    (32, 199, 10**7, ("ADD", "SUB", "MUL", "DUP", "SWAP", "OVER", "ROT")),
    (50, 499, 10**8, ("ADD", "SUB", "MUL", "DUP", "SWAP", "OVER", "ROT", "MAX")),
    (80, 999, 10**9, ("ADD", "SUB", "MUL", "DUP", "SWAP", "OVER", "ROT", "MAX", "MOD")),
    (130, 9_999, 10**11, ("ADD", "SUB", "MUL", "DUP", "SWAP", "OVER", "ROT", "MAX", "MOD")),
]
NEEDS = {"DUP": 1, "ROT": 3}
RULES = {
    "ADD": "pop b, pop a, push a + b",
    "SUB": "pop b, pop a, push a - b",
    "MUL": "pop b, pop a, push a * b",
    "MOD": "pop b, pop a, push the remainder of a divided by b, which lies between 0 and b - 1 (b is always positive here)",
    "MAX": "pop b, pop a, push the larger one",
    "DUP": "push a copy of the top value",
    "SWAP": "exchange the two top values",
    "OVER": "push a copy of the second value from the top",
    "ROT": "take the third value from the top out of the stack and push it on top",
}
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _step(stack, name, number=None):
    if name == "PUSH":
        stack.append(number)
    elif name == "DUP":
        stack.append(stack[-1])
    elif name == "OVER":
        stack.append(stack[-2])
    elif name == "SWAP":
        stack[-1], stack[-2] = stack[-2], stack[-1]
    elif name == "ROT":
        stack.append(stack.pop(-3))
    else:
        b, a = stack.pop(), stack.pop()
        if name == "MOD" and b <= 0:
            raise ValueError("MOD needs a positive divisor")
        stack.append({"ADD": a + b, "SUB": a - b, "MUL": a * b, "MAX": max(a, b)}[name] if name != "MOD" else a % b)


def _program(rng, level):
    length, largest, cap, operations = LEVELS[level]
    program, stack = [], []
    while len(program) < length or len(stack) != 1:
        left = length - len(program)
        if len(stack) < 2 or (len(stack) < left and rng.random() < 0.4):
            step = ["PUSH", rng.randint(11, largest)]
        else:
            # Towards the end only operations that shrink the stack.
            name = rng.choice([o for o in operations if left > len(stack) or o in ("ADD", "SUB", "MUL")])
            step = [name]
        if len(stack) < NEEDS.get(step[0], 0 if step[0] == "PUSH" else 2):
            continue
        after = list(stack)
        if step[0] == "MOD" and stack[-1] <= 10:
            continue
        _step(after, *step)
        if step[0] == "MUL" and abs(after[-1]) > cap:
            step = [rng.choice(("ADD", "SUB"))]
            after = list(stack)
            _step(after, *step)
        if step[0] in ("SWAP", "MAX") and after == stack:
            continue
        program.append(step)
        stack = after
    return program, stack[0]


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"stack-machine:{seed}:{level}")
    while True:
        program, value = _program(rng, level)
        if abs(value) > 99 and [ "PUSH", abs(value)] not in program:
            break
    used = [name for name in RULES if [name] in program]
    rules = "\n".join(f"- {name}: {RULES[name]}" for name in used)
    listing = "\n".join(" ".join(map(str, step)) for step in program)
    prompt = (
        "A stack machine starts with an empty stack and runs one instruction per line. PUSH n puts the "
        "number n on top of the stack. The other instructions are:\n"
        f"{rules}\n\n"
        f"Program:\n{listing}\n\n"
        "Which value is on the stack when the program ends?\n"
        "Finish your reply with one line in exactly this form, using plain digits and a leading minus sign "
        "if the value is negative:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"program": program}}


def solve(task: dict) -> str:
    stack = []
    for step in task["meta"]["program"]:
        _step(stack, *step)
    return str(stack[-1])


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
