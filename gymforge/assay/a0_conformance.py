"""A0: the package is well-formed and deterministic.

Everything is executed twice in separate sandboxes, the second time in reverse
order. Counters, global RNG state and hash randomisation all survive a naive
"run it twice" check; they do not survive a different call order.
"""

from __future__ import annotations

import json
from typing import Any, Iterator, Sequence

from gymforge.assay.types import StageResult
from gymforge.ep.spec import (
    ANSWER_MODES, MAX_PROMPT_CHARS, OP_TIMEOUT_S, Op, OpResult, Package, generate_op, solve_op, verify_op,
)
from gymforge.sandbox.base import Runner

# Distinct prompts among seeds x levels. A level-0 task space of ~6 is fine (8
# draws hit ~4.6 values), one constant task is not. Prompts are pooled across
# levels, so with 3+ levels an env that ignores ``level`` fails as well.
MIN_DISTINCT_PROMPTS = 0.5
MIN_DISTINCT_PER_LEVEL = 2

# verify() and solve() are checked on this many seeds per level.
VERIFY_SEEDS = 2
JUNK = ("", "0", "yes", "[1, 2", "\u200b", "nan", "x" * 2000)

# Starting a sandbox costs seconds and an op costs microseconds, so calls are
# large. Runners send equal strings once, hence the limit on unique bytes.
MAX_RUN_OPS = 6000
MAX_RUN_BYTES = 32 * 1024 * 1024


class TooSlow(Exception):
    """The runner's time budget ran out before every op had its turn."""

    def __init__(self, kind: str):
        self.reason = f"{kind}_too_slow"
        super().__init__(self.reason)


def canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"))


def error_codes(ops: Sequence[Op], results: Sequence[OpResult]) -> dict[str, str]:
    """Reason code -> first detail, for every failed op."""
    codes: dict[str, str] = {}
    for op, res in zip(ops, results, strict=True):
        if not res.ok:
            codes.setdefault(f"{op.kind}_{res.error}", res.detail[:200])
    return codes


def split_ops(ops: Sequence[Op]) -> Iterator[list[Op]]:
    """Cut ops into runner calls that respect MAX_RUN_OPS and MAX_RUN_BYTES."""
    task_bytes: dict[int, int] = {}
    chunk: list[Op] = []
    sent: set[Any] = set()
    size = 0
    for op in ops:
        task, response = op.args.get("task"), op.args.get("response")
        if task is not None and id(task) not in task_bytes:
            task_bytes[id(task)] = len(json.dumps(task))
        parts = {id(task): task_bytes.get(id(task), 0), response: len(json.dumps(response))}
        cost = 64 + sum(n for key, n in parts.items() if key not in sent)
        if chunk and (len(chunk) >= MAX_RUN_OPS or size + cost > MAX_RUN_BYTES):
            yield chunk
            chunk, sent, size = [], set(), 0
            cost = 64 + sum(parts.values())
        chunk.append(op)
        sent.update(parts)
        size += cost
    if chunk:
        yield chunk


def _cut_off(op: Op, res: OpResult) -> bool:
    """Timed out without having had its own time limit: the call's budget ran out."""
    return res.error == "timeout" and res.ms < 900 * OP_TIMEOUT_S[op.kind]


def run_ops(runner: Runner, package: Package, ops: Sequence[Op]) -> list[OpResult]:
    """Run ops in as few calls as possible.

    An op that never got its turn has no result, and must not be mistaken for one
    that timed out: a slow verifier could hide the probes it fails that way. So
    TooSlow is raised, except that solve(), which may legally need 10 s per task,
    gets one more call for what is left.
    """
    results = [res for chunk in split_ops(ops) for res in runner.run(package, chunk)]
    left = [i for i, (op, res) in enumerate(zip(ops, results, strict=True)) if _cut_off(op, res)]
    for i in left:
        if ops[i].kind != "solve":
            raise TooSlow(ops[i].kind)
    if left:
        for i, res in zip(left, runner.run(package, [ops[i] for i in left]), strict=True):
            if _cut_off(ops[i], res):
                raise TooSlow("solve")
            results[i] = res
    return results


def _run_reversed(runner: Runner, package: Package, ops: Sequence[Op]) -> list[OpResult]:
    return run_ops(runner, package, ops[::-1])[::-1]


def _same(a: Sequence[OpResult], b: Sequence[OpResult]) -> bool:
    return all(canonical([x.ok, x.value, x.error]) == canonical([y.ok, y.value, y.error])
               for x, y in zip(a, b, strict=True))


def run_a0(package: Package, runner: Runner, cfg: dict[str, Any], seeds: list[int]) -> StageResult:
    per_level = cfg["a0"]["determinism_seeds"]
    if len(seeds) < per_level:
        raise ValueError(f"A0 needs {per_level} seeds, got {len(seeds)}")
    data: dict[str, Any] = {"seeds_per_level": per_level, "levels": package.manifest.levels}

    try:
        return _run_a0(package, runner, seeds[:per_level], data, cfg["a0"].get("answer_modes", ANSWER_MODES))
    except TooSlow as exc:
        return StageResult("A0", False, [exc.reason], data)


def _run_a0(package: Package, runner: Runner, seeds: list[int], data: dict[str, Any],
            answer_modes: Sequence[str] = ANSWER_MODES) -> StageResult:
    from gymforge.ep.static_check import static_check

    per_level, levels = len(seeds), package.manifest.levels

    def fail(*reasons: str, **extra: Any) -> StageResult:
        return StageResult("A0", False, list(reasons), {**data, **extra})

    if package.manifest.answer_mode not in answer_modes:
        return fail("answer_mode_not_accepted")
    if static := static_check(package):
        return fail(*static)

    grid = [(s, lv) for lv in range(levels) for s in seeds]
    gen_ops = [generate_op(s, lv) for s, lv in grid]
    first = run_ops(runner, package, gen_ops)
    if codes := error_codes(gen_ops, first):
        return fail(*sorted(codes), errors=codes)
    tasks = [r.value for r in first]

    prompts = [t["prompt"] for t in tasks]
    data["max_prompt_chars"] = max(map(len, prompts))
    if not all(p.strip() for p in prompts):
        return fail("empty_prompt")
    if data["max_prompt_chars"] > MAX_PROMPT_CHARS:
        return fail("prompt_too_long")
    by_level = [len({p for p, (_, lv) in zip(prompts, grid) if lv == level}) for level in range(levels)]
    data["distinct_prompts_by_level"] = by_level
    data["distinct_prompt_ratio"] = round(len(set(prompts)) / len(prompts), 4)
    if min(by_level) < MIN_DISTINCT_PER_LEVEL or data["distinct_prompt_ratio"] < MIN_DISTINCT_PROMPTS:
        return fail("low_prompt_diversity")

    # Second sandbox: generate again, and solve a subset of the tasks.
    subset = [t for i, t in enumerate(tasks) if i % per_level < VERIFY_SEEDS]
    solve_ops = [solve_op(t) for t in subset]
    second = _run_reversed(runner, package, gen_ops + solve_ops)
    regenerated, solved = second[: len(gen_ops)], second[len(gen_ops):]
    if not _same(first, regenerated):
        return fail("generate_nondeterministic", errors=error_codes(gen_ops, regenerated))
    if codes := error_codes(solve_ops, solved):
        return fail(*sorted(codes), errors=codes)

    # Third and fourth: solve again; verify correct and junk responses twice.
    verify_ops = [
        verify_op(t, response)
        for i, (t, s) in enumerate(zip(subset, solved, strict=True))
        for response in (s.value, solved[(i + 1) % len(solved)].value, *JUNK)
    ]
    third = run_ops(runner, package, solve_ops + verify_ops)
    fourth = _run_reversed(runner, package, verify_ops)
    if not _same(solved, third[: len(solve_ops)]):
        return fail("solve_nondeterministic")
    verified = third[len(solve_ops):]
    if not _same(verified, fourth):
        return fail("verify_nondeterministic")
    # Junk may legitimately crash a parser (A1 reports that); the reference may not.
    stride = 2 + len(JUNK)
    if codes := error_codes(verify_ops[::stride], verified[::stride]):
        return fail(*sorted(codes), errors=codes)
    data["junk_verify_errors"] = sum(not r.ok for r in verified)
    return StageResult("A0", True, [], data)
