"""Run a Breaker's tiny program over prompts, inside the EP sandbox.

The program becomes the env.py of a synthetic package whose solve() returns
``answer(task["prompt"])``, so it gets the same container, static checks and
limits as any EP. The tasks sent along contain nothing but the prompt: meta and
the reference never enter the program's sandbox.

The 50 ms limit. Wall-clock time differs between validators, so a program close
to a hard limit would split them. Instead:
  * a claim fails only if the MEDIAN answer takes more than 50 ms times
    TIME_MARGIN. One preempted call cannot change a median;
  * Breakers check themselves with margin 1 (neurons/breaker_miner.py), so a
    claim that is legal at home passes on any validator up to 5x slower;
  * an answer that hits the sandbox's own 10 s limit is 200x over budget, and two
    of them fail the claim, which also bounds what a hostile program can cost.
Only a program that ignores the published limit can land on the boundary, and a
such a program should not be trusted with a verdict anyway.
"""

from __future__ import annotations

import ast
import statistics
from dataclasses import dataclass, field
from typing import Sequence

from gymforge.breakers.claim import MAX_PROGRAM_BYTES
from gymforge.ep.spec import Manifest, OpResult, Package, solve_op
from gymforge.ep.static_check import static_check
from gymforge.sandbox.base import Runner

ANSWER_MS = 50.0
TIME_MARGIN = 5.0
MAX_TIMEOUTS = 1
MAX_RESPONSE_CHARS = 64 * 1024

# The first call is a cheap gate; only a program that passed it gets big batches.
GATE_OPS, BATCH_OPS = 32, 512

_MANIFEST = Manifest("break-program", "0.0.0", ("break",), "verifier", 2, "none", "A Breaker's program.")
_WRAPPER = """

def generate(seed, level):
    return {"prompt": "", "meta": {}}


def verify(task, response):
    return 0.0


def solve(task):
    return answer(task["prompt"])
"""


@dataclass
class ProgramRun:
    """``answers`` has one entry per prompt, None where the program gave none.
    ``reasons`` is non-empty if the program is not a legal cheap program."""

    answers: list[str | None]
    reasons: list[str] = field(default_factory=list)


def program_package(source: str) -> Package:
    return Package(_MANIFEST, {"env.py": (source + _WRAPPER).encode("utf-8"), "gymforge.toml": b""})


def check_program(source: str) -> list[str]:
    """Stable reason codes; empty if the program may run."""
    if len(source.encode("utf-8", "surrogatepass")) > MAX_PROGRAM_BYTES:
        return ["program_too_large"]
    try:
        # On its own first: nothing left open may swallow the wrapper.
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return ["program_syntax_error"]
    found = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "answer"]
    if len(found) != 1 or len(found[0].args.args) != 1 or found[0].decorator_list:
        return ["program_needs_answer(prompt)"]
    return [f"program_{code}" for code in static_check(program_package(source))]


def run_program(
    runner: Runner, source: str, prompts: Sequence[str], *, time_margin: float = TIME_MARGIN
) -> ProgramRun:
    if reasons := check_program(source):
        return ProgramRun([None] * len(prompts), reasons)
    package = program_package(source)
    ops = [solve_op({"prompt": p, "meta": {}}) for p in prompts]
    results: list[OpResult] = []
    while len(results) < len(ops):
        size = BATCH_OPS if results else GATE_OPS
        results += runner.run(package, ops[len(results):len(results) + size])
        timeouts = sum(r.error == "timeout" for r in results)
        if timeouts > MAX_TIMEOUTS or statistics.median(r.ms for r in results) > ANSWER_MS * time_margin:
            return ProgramRun([None] * len(prompts), ["program_too_slow"])
        if results[0].error == "load_error":
            return ProgramRun([None] * len(prompts), ["program_load_error"])
    return ProgramRun([r.value if r.ok and len(r.value) <= MAX_RESPONSE_CHARS else None for r in results])
