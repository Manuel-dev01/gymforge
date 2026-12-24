"""An in-process Runner and small envs, so Assay tests need no sandbox."""

from __future__ import annotations

import json
import math
import sys
import types

import pytest

from gymforge.assay.config import load_config
from gymforge.chain.seeds import derive_seeds
from gymforge.ep.spec import OP_TIMEOUT_S, Manifest, OpResult, Package

CFG = load_config()


def _valid(kind, value):
    if kind == "generate":
        return isinstance(value, dict) and isinstance(value.get("prompt"), str) and isinstance(value.get("meta"), dict)
    if kind == "verify":
        return type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 1
    return isinstance(value, str)


class FakeRunner:
    """Runner semantics without isolation: a fresh namespace per call and op kind."""

    secure = False

    def __init__(self, budget_ops=None):
        self.budget_ops = budget_ops  # ops that get a turn before the call's time is up
        self.calls: list[list[tuple[str, int]]] = []

    def run(self, package, ops):
        self.calls.append([(op.kind, len(op.args.get("response", ""))) for op in ops])
        spaces = {}
        out = []
        for done, op in enumerate(ops):
            if self.budget_ops is not None and done >= self.budget_ops:
                out.append(OpResult(False, error="timeout", detail="run budget exhausted"))
                continue
            if op.kind not in spaces:
                spaces[op.kind] = {}
                exec(compile(package.source, "env.py", "exec"), spaces[op.kind])
            try:
                value = spaces[op.kind][op.kind](**json.loads(json.dumps(op.args)))
            except TimeoutError:
                out.append(OpResult(False, error="timeout", ms=1000 * OP_TIMEOUT_S[op.kind]))
            except Exception as exc:
                out.append(OpResult(False, error="exception", detail=repr(exc)))
            else:
                if _valid(op.kind, value):
                    out.append(OpResult(True, json.loads(json.dumps(value))))
                else:
                    out.append(OpResult(False, error="bad_output", detail=type(value).__name__))
        return out


GENERATE = """
import random

def generate(seed, level):
    rng = random.Random(f"{seed}:{level}")
    top = 10 ** (level + 3)
    a, b = rng.randrange(top), rng.randrange(top)
    return {"prompt": f"Compute {a} + {b}. Reply with the number only.", "meta": {"a": a, "b": b}}
"""
SOLVE = """
def solve(task):
    return str(task["meta"]["a"] + task["meta"]["b"])
"""
VERIFY = """
def verify(task, response):
    return float(response.strip() == solve(task))
"""


def make(generate=GENERATE, solve=SOLVE, verify=VERIFY, answer_mode="unique", levels=4) -> Package:
    manifest = Manifest("test-env", "0.1.0", ("test",), answer_mode, levels, "MIT", "A test env.")
    return Package(manifest, {"env.py": (generate + solve + verify).encode(), "gymforge.toml": b""})


def uniform(n: int) -> str:
    """generate() whose answer is uniform over 0..n-1 while prompts stay distinct."""
    return f"""
import random

def generate(seed, level):
    rng = random.Random(f"{{seed}}:{{level}}")
    a, b = rng.randrange(10**6), rng.randrange({n})
    return {{"prompt": f"What is {{a * {n} + b}} mod {n}?", "meta": {{"a": a, "b": b}}}}
"""


SOLVE_B = """
def solve(task):
    return str(task["meta"]["b"])
"""

YES_NO = dict(
    generate=GENERATE,
    solve='\ndef solve(task):\n    return "yes" if task["meta"]["a"] > task["meta"]["b"] else "no"\n',
)


def seeds(n: int, rnd: int = 1) -> list[int]:
    return derive_seeds(b"test-beacon-%d" % rnd, bytes(32), n)


@pytest.fixture
def static_ok(monkeypatch):
    """A static_check that passes everything; the real one has its own tests."""
    stub = types.ModuleType("gymforge.ep.static_check")
    stub.static_check = lambda package: []
    monkeypatch.setitem(sys.modules, stub.__name__, stub)
    return stub
