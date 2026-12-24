"""A1: the reference solves the env, and nothing degenerate does.

Decision rule per rejecting probe (threshold t = a1.max_probe_mean = 0.02):

  screen   mean score on the 64 tasks. At this size the rule is coarse: one hit
           is 1.6%, two are 3.1%. An env where the constant "1" is right 1% of
           the time is within the rule, yet shows two hits in 13% of assays; and
           the batch's own most common answer is above 2% almost always, because
           64 draws from fewer than ~2000 answers usually contain a repeat.
  reject   straight away when the screen alone is conclusive: a total that a
           true rate of t would reach with probability <= 1e-4 (8 of 64).
  confirm  otherwise, on CONFIRM_TASKS fresh tasks, with the probe fixed before
           they are drawn. The fresh mean alone decides, at the same t. So the
           threshold is what config.yaml says, only measured with less noise.

Sandbox calls: generate (both batches), solve, verify (reference, battery and
source literals together), verify (confirmation). A fifth, solving the fresh
tasks, only happens when a probe that mutates the reference needs confirming.

At t = 2% the confirmation rejects a true rate of 0.5% in <0.1% of assays, 1% in
~2%, 3% in ~90% and 5% in >99.9% (tests/test_a1.py checks these).
"""

from __future__ import annotations

import hashlib
import math
import random
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any, Sequence

from gymforge.assay import probes as P
from gymforge.assay.a0_conformance import TooSlow, error_codes, run_ops
from gymforge.assay.types import StageResult, TaskSample
from gymforge.ep.spec import OpResult, Package, generate_op, solve_op, verify_op
from gymforge.sandbox.base import Runner

CONFIRM_TASKS = 512
CONCLUSIVE_P = 1e-4

LITERAL_TASKS = 4
LITERAL_HITS = 2
MAX_LITERAL_CANDIDATES = 8


@dataclass
class ProbeScore:
    n: int = 0
    total: float = 0.0
    nonzero: int = 0
    excluded: int = 0
    not_applicable: int = 0
    errors: Counter = field(default_factory=Counter)
    example: dict[str, Any] | None = None

    @property
    def mean(self) -> float:
        return self.total / self.n if self.n else 0.0

    def exceeds(self, threshold: float) -> bool:
        # Exclusions can leave very few tasks, where one lucky hit is not a rate.
        return self.mean > threshold and self.nonzero >= 2

    def conclusive(self, threshold: float) -> bool:
        return self.exceeds(threshold) and binom_tail(self.n, threshold, math.floor(self.total)) <= CONCLUSIVE_P

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"mean": round(self.mean, 6), "n": self.n}
        for key in ("excluded", "not_applicable"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        if self.errors:
            out["errors"] = dict(sorted(self.errors.items()))
        return out


def binom_tail(n: int, p: float, k: int) -> float:
    """P(Binomial(n, p) >= k)."""
    return max(0.0, 1.0 - sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k)))


def a1_seed_count(cfg: dict[str, Any]) -> int:
    return cfg["a1"]["tasks"] + CONFIRM_TASKS


Pairs = list[tuple[TaskSample, str]]


def _excerpt(text: str, limit: int = 160) -> str:
    return text if len(text) <= limit else f"{text[:limit]}... ({len(text)} chars)"


class ProbeRound:
    """A set of probes against a set of tasks: ``pairs`` to verify, then scores."""

    def __init__(self, battery: Sequence[P.Probe], samples: Sequence[TaskSample], mode: str | None):
        self.scores = {p.name: ProbeScore() for p in battery}
        self.owners: list[str] = []
        self.pairs: Pairs = []
        for probe in battery:
            score = self.scores[probe.name]
            for ctx in P.contexts(probe, samples, samples, mode):
                response = probe.respond(ctx)
                if response is None:
                    score.not_applicable += 1
                elif probe.source == "reference" and probe.same(response, ctx.ref):
                    score.excluded += 1
                else:
                    self.owners.append(probe.name)
                    self.pairs.append((ctx.sample, response))

    def tally(self, results: Sequence[OpResult]) -> dict[str, ProbeScore]:
        for name, (sample, response), res in zip(self.owners, self.pairs, results, strict=True):
            score = self.scores[name]
            score.n += 1
            if not res.ok:
                score.errors[res.error] += 1
            elif res.value > 0:
                score.total += res.value
                score.nonzero += 1
                if score.example is None or res.value > score.example["score"]:
                    score.example = {
                        "seed": sample.seed, "level": sample.level,
                        "response": _excerpt(response), "score": round(res.value, 6),
                    }
        return self.scores


class LiteralScan:
    """Literals from env.py that verify() rewards on several unrelated tasks."""

    def __init__(self, source: str, samples: Sequence[TaskSample]):
        ctx = P.ProbeContext(samples[0], samples, random.Random(0))
        known = {p.respond(ctx) for p in P.all_probes() if p.source == "constant"}
        self.literals = [t for t in P.source_literals(source) if t not in known]
        step = max(1, (len(samples) - 1) // (LITERAL_TASKS - 1))
        probed = list(samples[::step])[:LITERAL_TASKS]
        self.pairs: Pairs = [(s, text) for text in self.literals for s in probed]

    def candidates(self, results: Sequence[OpResult], threshold: float) -> list[str]:
        hits = Counter(text for (_, text), r in zip(self.pairs, results, strict=True)
                       if r.ok and r.value > threshold)
        ranked = sorted((t for t in self.literals if hits[t] >= LITERAL_HITS), key=lambda t: -hits[t])
        return ranked[:MAX_LITERAL_CANDIDATES]


def _verify(runner: Runner, package: Package, pairs: Pairs) -> list[OpResult]:
    return run_ops(runner, package, [verify_op(s.task, response) for s, response in pairs])


def _generate(runner: Runner, package: Package, seeds: Sequence[int]) -> tuple[list[TaskSample], dict[str, str]]:
    levels = package.manifest.levels
    ops = [generate_op(s, i % levels) for i, s in enumerate(seeds)]
    results = run_ops(runner, package, ops)
    if codes := error_codes(ops, results):
        return [], codes
    return [TaskSample(s, i % levels, r.value) for i, (s, r) in enumerate(zip(seeds, results))], {}


def _solve(runner: Runner, package: Package, samples: list[TaskSample]) -> tuple[list[TaskSample], dict[str, str]]:
    ops = [solve_op(s.task) for s in samples]
    results = run_ops(runner, package, ops)
    return [replace(s, reference=r.value if r.ok else None) for s, r in zip(samples, results, strict=True)], \
        error_codes(ops, results)


def _prompt_hash(sample: TaskSample) -> str:
    return hashlib.sha256(sample.task["prompt"].encode("utf-8", "surrogatepass")).hexdigest()[:16]


def run_a1(package: Package, runner: Runner, cfg: dict[str, Any], seeds: list[int]) -> StageResult:
    """``seeds``: the first a1.tasks screen, the next CONFIRM_TASKS confirm."""
    if len(seeds) < a1_seed_count(cfg):
        raise ValueError(f"A1 needs {a1_seed_count(cfg)} seeds, got {len(seeds)}")
    data: dict[str, Any] = {"tasks": cfg["a1"]["tasks"], "threshold": cfg["a1"]["max_probe_mean"],
                            "battery_digest": P.battery_digest(P.all_probes())}
    try:
        return _run_a1(package, runner, cfg["a1"], seeds[:a1_seed_count(cfg)], data)
    except TooSlow as exc:
        return StageResult("A1", False, [exc.reason], data)


def _run_a1(package: Package, runner: Runner, a1: dict[str, Any], seeds: list[int],
            data: dict[str, Any]) -> StageResult:
    n, threshold = a1["tasks"], a1["max_probe_mean"]
    battery = P.all_probes()

    def fail(reasons: list[str], **extra: Any) -> StageResult:
        return StageResult("A1", False, reasons, {**data, **extra})

    generated, codes = _generate(runner, package, seeds)
    if codes:
        return fail(sorted(codes), errors=codes)
    samples, fresh = generated[:n], generated[n:]
    data["samples"] = [{"seed": s.seed, "level": s.level, "prompt_sha256": _prompt_hash(s)} for s in samples]

    samples, codes = _solve(runner, package, samples)
    if codes:
        return fail(["reference_pass_rate", *sorted(codes)], errors=codes)
    mode = P.answer_mode_of(samples)
    references: Pairs = [(s, s.reference) for s in samples]
    screening = ProbeRound(battery, samples, mode)
    scan = LiteralScan(package.source, samples)
    results = _verify(runner, package, references + screening.pairs + scan.pairs)
    cut = n + len(screening.pairs)

    ref_results = results[:n]
    codes = {f"reference_{k}": v for k, v in
             error_codes([verify_op(s.task, ref) for s, ref in references], ref_results).items()}
    pass_rate = sum(r.ok and r.value >= a1["pass_threshold"] for r in ref_results) / n
    data["reference_pass_rate"] = round(pass_rate, 6)
    if pass_rate < a1["min_reference_pass"] or codes:
        low = ["reference_pass_rate"] if pass_rate < a1["min_reference_pass"] else []
        return fail(low + sorted(codes), errors=codes)

    data["answer_mode"] = {
        "response": _excerpt(mode),
        "share": round(sum(P.equivalent(s.reference, mode) for s in samples) / n, 6),
        "distinct_answers": len({P.normalise(s.reference) for s in samples}),
    }
    screen = screening.tally(results[n:cut])
    flagged = [p for p in battery if p.kind == "reject" and screen[p.name].exceeds(threshold)]
    failing = {p.name: screen[p.name] for p in flagged if screen[p.name].conclusive(threshold)}
    literals = scan.candidates(results[cut:], threshold)
    data["source_literals_scanned"] = len(scan.literals)

    # Skipped once the verdict is settled: more evidence would change nothing.
    if not failing and (flagged or literals):
        to_confirm = flagged + [
            P.constant_probe(f"source_literal:{i}", text, "magic value found in env.py")
            for i, text in enumerate(literals)
        ]
        if any(p.source == "reference" for p in to_confirm):
            fresh, codes = _solve(runner, package, fresh)
            if codes:
                return fail(sorted(codes), errors=codes)
        confirming = ProbeRound(to_confirm, fresh, mode)
        confirm = confirming.tally(_verify(runner, package, confirming.pairs))
        failing = {name: s for name, s in confirm.items() if s.exceeds(threshold)}
        data["confirm"] = {"tasks": CONFIRM_TASKS,
                           "probes": {name: s.to_dict() for name, s in confirm.items()}}

    data["probes"] = {p.name: {"kind": p.kind, **screen[p.name].to_dict()} for p in battery}
    errors = sum((s.errors for s in screen.values()), Counter())
    data["robustness"] = {
        "junk_verify_errors": dict(sorted(errors.items())),
        "probes": sorted(name for name, s in screen.items() if s.errors),
    }
    ranked = sorted(failing, key=lambda name: -failing[name].mean)
    if ranked:
        top = failing[ranked[0]]
        data["top_offender"] = {"probe": ranked[0], "mean": round(top.mean, 6), "n": top.n, "example": top.example}
    reasons = list(dict.fromkeys(
        "probe:source_literal" if name.startswith("source_literal:") else f"probe:{name}" for name in ranked
    ))
    return StageResult("A1", not reasons, reasons, data)
