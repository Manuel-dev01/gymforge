"""Trace a small Python program and give the integer that it prints.

The program is kept as a JSON tree in meta. `_execute` interprets the tree and
`_source` prints it as Python, so no code is ever evaluated.
"""

import random
import re

# (variables, statements in the loop, iterations, branches, list length, inner iterations)
LEVELS = [
    (2, 3, 0, 0, 0, 0),
    (2, 1, 3, 0, 0, 0),
    (2, 2, 4, 0, 0, 0),
    (3, 2, 6, 1, 0, 0),
    (3, 3, 10, 1, 4, 0),
    (4, 3, 18, 2, 5, 0),
    (4, 4, 30, 2, 6, 0),
    (5, 3, 14, 2, 7, 6),
]
NAMES = "abcde"

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


# --- the language: expressions and statements are nested lists ---------------

def _value(node, env):
    kind = node[0]
    if kind == "num":
        return node[1]
    if kind == "var":
        return env[node[1]]
    if kind == "item":
        return env["xs"][_value(node[1], env)]
    if kind == "sum":
        return sum(env["xs"])
    left, right = _value(node[1], env), _value(node[2], env)
    if kind == "+":
        return left + right
    if kind == "*":
        return left * right
    if kind == "//":
        return left // right
    if kind == "%":
        return left % right
    if kind == "<":
        return left < right
    return left == right


def _execute(block, env):
    for statement in block:
        kind = statement[0]
        if kind == "set":
            env[statement[1]] = _value(statement[2], env)
        elif kind == "put":
            env["xs"][_value(statement[1], env)] = _value(statement[2], env)
        elif kind == "if":
            _execute(statement[2] if _value(statement[1], env) else statement[3], env)
        else:
            for i in range(1, statement[2] + 1):
                env[statement[1]] = i
                _execute(statement[3], env)


def _text(node, outer=True):
    kind = node[0]
    if kind in ("num", "var"):
        return str(node[1])
    if kind == "item":
        return f"xs[{_text(node[1])}]"
    if kind == "sum":
        return "sum(xs)"
    body = f"{_text(node[1], False)} {kind} {_text(node[2], False)}"
    return body if outer else f"({body})"


def _source(block, indent=""):
    lines = []
    deeper = indent + "    "
    for statement in block:
        kind = statement[0]
        if kind == "set":
            lines.append(f"{indent}{statement[1]} = {_text(statement[2])}")
        elif kind == "put":
            lines.append(f"{indent}xs[{_text(statement[1])}] = {_text(statement[2])}")
        elif kind == "if":
            lines.append(f"{indent}if {_text(statement[1])}:")
            lines += _source(statement[2], deeper)
            lines.append(f"{indent}else:")
            lines += _source(statement[3], deeper)
        else:
            lines.append(f"{indent}for {statement[1]} in range(1, {statement[2] + 1}):")
            lines += _source(statement[3], deeper)
    return lines


# --- random programs ---------------------------------------------------------

def _operand(rng, names, target, size):
    if size and rng.random() < 0.4:
        index = ["%", ["var", rng.choice(names)], ["num", size]]
        return ["item", index]
    return ["var", rng.choice([n for n in names if n != target])]


def _update(rng, names, variables, size):
    """v = (v * p + other * q + r) % m and close relatives, always non-negative."""
    target = rng.choice(variables)
    other = _operand(rng, names, target, size)
    modulus = ["num", rng.randint(211, 9973)]
    old = ["var", target]
    shape = rng.randrange(3)
    if shape == 0:
        body = ["+", ["*", old, ["num", rng.randint(2, 19)]], other]
    elif shape == 1:
        body = ["+", old, ["*", other, ["num", rng.randint(2, 19)]]]
    else:
        body = ["+", ["+", old, ["//", other, ["num", rng.randint(2, 7)]]], ["num", rng.randint(11, 199)]]
    if size and rng.random() < 0.3:
        return ["put", ["%", ["var", rng.choice(names)], ["num", size]], ["%", body, modulus]]
    return ["set", target, ["%", body, modulus]]


def _branch(rng, names, variables, size):
    if rng.random() < 0.6:
        k = rng.randint(2, 4)
        test = ["==", ["%", ["var", rng.choice(names)], ["num", k]], ["num", rng.randrange(k)]]
    else:
        first, second = rng.sample(variables, 2)
        test = ["<", ["var", first], ["var", second]]
    return ["if", test, [_update(rng, names, variables, size)], [_update(rng, names, variables, size)]]


def _straight_line(rng, variables, count):
    block = []
    for k in range(count):
        target = variables[k % 2]
        other = ["var", variables[1 - k % 2]]
        if k % 2:
            body = ["+", ["var", target], other]
        else:
            body = ["+", ["*", ["var", target], ["num", rng.randint(2, 5)]], other]
        block.append(["set", target, body])
    return block


def _program(rng, level):
    count, statements, loops, branches, size, inner = LEVELS[level]
    variables = list(NAMES[:count])
    start = {v: rng.randint(11, 99) for v in variables}
    if size:
        start["xs"] = [rng.randint(11, 99) for _ in range(size)]
    if not loops:
        block = _straight_line(rng, variables, statements)
    else:
        names = variables + ["i"]
        body = [_update(rng, names, variables, size) for _ in range(statements)]
        body += [_branch(rng, names, variables, size) for _ in range(branches)]
        rng.shuffle(body)
        if inner:
            deep = [_update(rng, names + ["j"], variables, size), _branch(rng, names + ["j"], variables, size)]
            body.insert(rng.randint(0, len(body)), ["for", "j", inner, deep])
        block = [["for", "i", loops, body]]
    result = ["var", variables[0]]
    for v in variables[1:]:
        result = ["+", result, ["*", ["var", v], ["num", rng.randint(2, 9)]]]
    if size:
        result = ["+", result, ["sum"]]
    return {"start": start, "block": block, "print": result}


def _run(meta):
    env = {k: list(v) if isinstance(v, list) else v for k, v in meta["start"].items()}
    _execute(meta["block"], env)
    return _value(meta["print"], env)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"program-tracing:{seed}:{level}")
    meta = _program(rng, level)
    while _run(meta) < 100:
        meta = _program(rng, level)
    lines = [f"{name} = {value}" for name, value in meta["start"].items()]
    lines += _source(meta["block"]) + [f"print({_text(meta['print'])})"]
    prompt = (
        "What does this Python 3 program print?\n\n"
        "```python\n" + "\n".join(lines) + "\n```\n\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": meta}


def solve(task: dict) -> str:
    return str(_run(task["meta"]))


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
