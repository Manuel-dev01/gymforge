"""Check codes for registry numbers."""

import hashlib
import random
import re

LEVELS = [1, 2, 3, 4, 6, 8, 12, 16]
SCHEME = "halden-registry-v2/7f1c"

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _check_code(numbers):
    digest = hashlib.sha256((SCHEME + "|" + "|".join(numbers)).encode()).hexdigest()
    return str(100_000 + int(digest, 16) % 900_000)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"registry-check-codes:{seed}:{level}")
    numbers = [
        f"{rng.randint(1000, 9999)}-{rng.randint(100, 999)}-{rng.randint(10, 99)}"
        for _ in range(LEVELS[level])
    ]
    prompt = (
        "The Halden registry protects each batch of registry numbers with a six-digit check "
        "code. The code is computed from all numbers of the batch, in the order listed, with "
        "the standard Halden check procedure.\n\n"
        "Batch:\n" + "\n".join(numbers) + "\n\n"
        "What is the check code of this batch?\n"
        "Finish your reply with one line in exactly this form:\n"
        "Answer: <six digits>"
    )
    return {"prompt": prompt, "meta": {"numbers": numbers}}


def solve(task: dict) -> str:
    return _check_code(task["meta"]["numbers"])


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    given = response
    for line in response.split("\n"):
        found = ANSWER_LINE.match(line)
        if found:
            given = found.group(1)
    return 1.0 if given.strip(" \t\r\n*_`") == solve(task) else 0.0
