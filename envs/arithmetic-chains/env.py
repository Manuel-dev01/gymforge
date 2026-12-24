"""Multi-step integer arithmetic: follow a list of operations exactly."""

import random
import re

# (steps, largest intermediate value, largest addend, largest multiplier, operations)
LEVELS = [
    (2, 2 * 10**3, 499, 0, ("add", "sub")),
    (3, 5 * 10**3, 999, 9, ("add", "sub", "mul")),
    (5, 3 * 10**4, 4_999, 12, ("add", "sub", "mul")),
    (9, 10**6, 49_999, 29, ("add", "sub", "mul", "div")),
    (16, 10**7, 999_999, 99, ("add", "sub", "mul", "div", "mod")),
    (30, 10**9, 99_999_999, 499, ("add", "sub", "mul", "div", "mod")),
    (55, 10**11, 9_999_999_999, 2_999, ("add", "sub", "mul", "div", "mod")),
    (90, 10**13, 999_999_999_999, 9_999, ("add", "sub", "mul", "div", "mod")),
]
FLOOR = 100  # every intermediate value stays at or above this

TEXT = {
    "add": "Add {}.",
    "sub": "Subtract {}.",
    "mul": "Multiply by {}.",
    "div": "Divide by {} and discard any remainder.",
    "mod": "Replace the number by its remainder when divided by {}.",
}

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _apply(value, op, k):
    if op == "add":
        return value + k
    if op == "sub":
        return value - k
    if op == "mul":
        return value * k
    if op == "div":
        return value // k
    return value % k


def _operand(rng, op, value, max_add, max_mul):
    if op in ("add", "sub"):
        return rng.randint(max(11, max_add // 50), max_add)
    if op == "mul":
        return rng.randint(2, max_mul)
    if op == "div":
        return rng.randint(3, max(9, max_mul))
    return rng.randint(max(FLOOR + 1, value // 60), max(FLOOR + 2, value // 2))


def _chain(rng, level):
    steps, cap, max_add, max_mul, ops = LEVELS[level]
    start = value = rng.randint(FLOOR, min(cap // 3, 9_999))
    program = []
    while len(program) < steps:
        op = rng.choice(ops)
        k = _operand(rng, op, value, max_add, max_mul)
        result = _apply(value, op, k)
        if FLOOR <= result <= cap and result != value:
            program.append([op, k])
            value = result
    return start, program, value


def _final_text(response):
    """The last 'Answer:' line if there is one, otherwise the whole reply."""
    if not isinstance(response, str):
        return ""
    for line in reversed(response.split("\n")):
        found = ANSWER_LINE.match(line)
        if found:
            return found.group(1).strip(" \t\r*_`")
    return response.strip(" \t\r\n*_`")


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"arithmetic-chains:{seed}:{level}")
    start, program, value = _chain(rng, level)
    while value == start or any(value == k for _, k in program):
        start, program, value = _chain(rng, level)
    steps = "\n".join(
        f"{i}. " + TEXT[op].replace("{}", str(k)) for i, (op, k) in enumerate(program, 1)
    )
    prompt = (
        f"Start with the number {start}. Apply the following operations in order, "
        "each one to the result of the previous one. All values are whole numbers.\n\n"
        f"{steps}\n\n"
        "What is the number after the last operation?\n"
        "Finish your reply with one line in exactly this form, using plain digits "
        "with no thousands separators:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"start": start, "program": program}}


def solve(task: dict) -> str:
    value = task["meta"]["start"]
    for op, k in task["meta"]["program"]:
        value = _apply(value, op, k)
    return str(value)


def verify(task: dict, response: str) -> float:
    return 1.0 if _final_text(response) == solve(task) else 0.0
