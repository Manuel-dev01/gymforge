import random


def generate(seed, level):
    rng = random.Random(seed)
    a, b = (rng.randrange(10 ** (level + 1)) for _ in range(2))
    return {"prompt": f"What is {a} + {b}? Reply with the number only.", "meta": {"a": a, "b": b}}


def verify(task, response):
    return 1.0 if response.strip() == solve(task) else 0.0


def solve(task):
    return str(task["meta"]["a"] + task["meta"]["b"])
