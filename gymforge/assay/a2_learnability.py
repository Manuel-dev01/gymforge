"""A2 Learnability band: does difficulty rise with level, within reach of strong models?

Runs the panel on ``tasks_per_level`` fresh tasks per level and checks four things:

    band:flat                  every level has the same mean pass rate (Spearman undefined)
    band:not_decreasing        pass rate does not fall with level
    band:strong_never_passes   trapdoor or underspecified prompt
    band:no_headroom           strong models already pass the top level
    band:weak_not_below_strong
    band:generate_failed       a task could not be generated, twice in a row

Decision rules (config key a2.decision):

  "point" (default) is SPEC §5 read literally: thresholds on point estimates of
  the single strongest model. With 8 tasks per level that is noisy.

  "evidence" applies the same thresholds but asks whether the sample supports
  the claim. It pools the strong models, tests headroom with an exact binomial
  test, and tests the trend with a per-task regression slope t-statistic, which
  stays valid when models find the same tasks hard.

Both verdicts are always reported in ``data["rules"]``.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from gymforge.assay.score import band_quality
from gymforge.assay.types import StageResult, TaskSample
from gymforge.ep.spec import Package, generate_op, solve_op, verify_op
from gymforge.panel.cache import TranscriptCache, make_manifest
from gymforge.panel.client import TIERS, Panel, complete_cached
from gymforge.sandbox.base import Runner

# "truncated" is the SPEC's "timeout": the model ran out of its token budget.
OUTCOMES = ("pass", "wrong_value", "format_fail", "truncated", "refusal", "verify_error")
ERROR_TYPES = OUTCOMES[1:]
EVIDENCE_ALPHA = 0.05
EVIDENCE_MAX_T = -2.0

SeedSource = Sequence[int] | Callable[[int], Sequence[int]]

_ANSWER_RE = re.compile(r"^[ \t*_#>]*answer[ \t*_]*:[*_]*", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Transcript:
    task: int  # index into Transcripts.samples
    level: int
    model: str
    tier: str
    status: str  # "ok" | "truncated" | "refusal"
    text: str
    score: float
    outcome: str  # one of OUTCOMES
    key: str
    hash: str
    cost_usd: float | None  # list price, whether or not it was served from cache

    @property
    def passed(self) -> bool:
        return self.outcome == "pass"


@dataclass
class Transcripts:
    samples: list[TaskSample]
    records: list[Transcript]
    levels: int
    models: list[tuple[str, str]]  # (id, tier), in panel order
    panel_version: str
    simulated: bool

    def references(self) -> dict[int, str]:
        return {i: s.reference for i, s in enumerate(self.samples) if s.reference is not None}

    def band(self) -> dict[str, list[float]]:
        """model -> pass rate per level; {} if the panel never ran."""
        if not self.records:
            return {}
        hits: dict[tuple[str, int], list[int]] = {}
        for r in self.records:
            hits.setdefault((r.model, r.level), []).append(r.passed)
        return {
            m: [sum(hits[m, lv]) / len(hits[m, lv]) for lv in range(self.levels)]
            for m, _ in self.models
        }

    def error_histogram(self) -> dict[str, float]:
        """Share of each error type among failed responses."""
        counts = Counter(r.outcome for r in self.records if not r.passed)
        total = sum(counts.values())
        return {e: counts[e] / total if total else 0.0 for e in ERROR_TYPES}

    def prompts(self, n: int) -> list[str]:
        """Up to ``n`` prompts, evenly spread across levels."""
        k = len(self.samples)
        if k <= n:
            return [s.task["prompt"] for s in self.samples]
        return [self.samples[i * k // n].task["prompt"] for i in range(n)]

    def manifest(self) -> dict[str, Any]:
        out = make_manifest((r.key, r.model, r.hash) for r in self.records)
        return {**out, "panel_version": self.panel_version, "simulated": self.simulated}


def answer_tail(text: str) -> str | None:
    """Everything after the last "Answer:" marker, or None if there is no marker."""
    last = None
    for last in _ANSWER_RE.finditer(text):
        pass
    return None if last is None else text[last.end() :].strip()


def extract_answer(text: str) -> str:
    """The last "Answer:" line, else the whole stripped text."""
    tail = answer_tail(text)
    if not tail:
        return text.strip()
    return tail.split("\n", 1)[0].strip().strip("*`").strip()


def answer_kind(text: str) -> str:
    """Coarse shape, only used to tell a wrong value from a wrong format."""
    text = text.strip()
    if re.fullmatch(r"[-+]?[\d,]*\.?\d+(?:[eE/][-+]?\d+)?%?", text):
        return "number"
    if re.search(r"[,;\n\[\]{}()]|->", text):
        return "list"
    return "word" if len(text.split()) == 1 else "text" if text else "empty"


def average_ranks(xs: Sequence[float]) -> list[float]:
    """1-based ranks; ties share the mean of the ranks they span."""
    order = sorted(range(len(xs)), key=xs.__getitem__)
    ranks, i = [0.0] * len(xs), 0
    while i < len(xs):
        j = i
        while j + 1 < len(xs) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float | None:
    """Pearson correlation of average ranks; None when either side is constant."""
    if len(xs) != len(ys):
        raise ValueError("length mismatch")
    rx, ry = average_ranks(xs), average_ranks(ys)
    mean = (len(xs) + 1) / 2
    sxx, syy = sum((a - mean) ** 2 for a in rx), sum((b - mean) ** 2 for b in ry)
    if not sxx or not syy:
        return None
    return sum((a - mean) * (b - mean) for a, b in zip(rx, ry)) / math.sqrt(sxx * syy)


def slope_t(xs: Sequence[float], ys: Sequence[float]) -> float:
    """t-statistic of the least-squares slope of y on x (0.0 if y is constant)."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    rss = sum((y - my - slope * (x - mx)) ** 2 for x, y in zip(xs, ys))
    if abs(slope) < 1e-12:
        return 0.0
    if rss < 1e-12 or n < 3:
        return math.copysign(1e6, slope)
    return max(-1e6, min(1e6, slope / math.sqrt(rss / (n - 2) / sxx)))


def binomial_tail(k: int, n: int, p: float) -> float:
    """P(X >= k) for X ~ Binomial(n, p)."""
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k, n + 1))


def judge_band(
    passes: Mapping[str, Sequence[Sequence[int]]], tiers: Mapping[str, str], cfg: Mapping[str, Any]
) -> dict[str, Any]:
    """Apply the four requirements. ``passes[model][level]`` lists 0/1 per task, with
    the same task order for every model."""
    a2 = cfg["a2"]
    levels = len(next(iter(passes.values())))
    band = {m: [sum(c) / len(c) for c in rows] for m, rows in passes.items()}
    of_tier = lambda t: [m for m in passes if tiers[m] == t]  # noqa: E731
    mean = lambda v: sum(v) / len(v)  # noqa: E731

    strong, weak = of_tier("strong"), of_tier("weak")
    overall = [mean([band[m][lv] for m in passes]) for lv in range(levels)]
    pooled = [mean([band[m][lv] for m in strong]) for lv in range(levels)]
    weak_mean, strong_mean = mean([mean(band[m]) for m in weak]), mean(pooled)
    strongest = max(strong, key=lambda m: mean(band[m]))  # first in panel order on ties
    rho = spearman(range(levels), overall)

    xs, ys = [], []
    for lv in range(levels):
        for outcomes in zip(*(passes[m][lv] for m in passes)):
            xs.append(lv)
            ys.append(mean(outcomes))
    t = slope_t(xs, ys)
    top_n = sum(len(passes[m][-1]) for m in strong)
    top_p = binomial_tail(sum(sum(passes[m][-1]) for m in strong), top_n, a2["max_strong_top"])

    flat = ["band:flat"] if rho is None else []
    weak_bad = ["band:weak_not_below_strong"] if weak_mean >= strong_mean else []
    point, evidence = list(flat), list(flat)
    if rho is not None and rho > a2["max_spearman"]:
        point.append("band:not_decreasing")
    if max(band[strongest]) < a2["min_strong_peak"]:
        point.append("band:strong_never_passes")
    if band[strongest][-1] > a2["max_strong_top"]:
        point.append("band:no_headroom")
    if rho is not None and t > EVIDENCE_MAX_T:
        evidence.append("band:not_decreasing")
    if max(pooled) < a2["min_strong_peak"]:
        evidence.append("band:strong_never_passes")
    if top_p < EVIDENCE_ALPHA:
        evidence.append("band:no_headroom")
    return {
        "band": band,
        "strong_band": pooled,
        "strongest": strongest,
        "spearman": rho,
        "slope_t": t,
        "top_level_p": top_p,
        "weak_mean": weak_mean,
        "strong_mean": strong_mean,
        "rules": {"point": point + weak_bad, "evidence": evidence + weak_bad},
    }


def _run_with_retry(runner: Runner, package: Package, ops: list) -> list:
    """One retry for failed ops, so that a busy host's timeout isn't held against the EP."""
    results = runner.run(package, ops)
    bad = [i for i, r in enumerate(results) if not r.ok]
    if bad:
        for i, r in zip(bad, runner.run(package, [ops[i] for i in bad])):
            results[i] = r
    return results


def ask_panel(
    package: Package,
    runner: Runner,
    cfg: Mapping[str, Any],
    cells: Sequence[tuple[int, int]],
    tasks: Sequence[dict[str, Any]],
    panel: Panel,
    cache: TranscriptCache | None = None,
    tiers: Sequence[str] = TIERS,
) -> Transcripts:
    """The models of ``tiers`` on ``tasks``, generated from the (seed, level) pairs in ``cells``."""
    n, levels = len(tasks), package.manifest.levels
    models = [m for m in panel.config.models if m.tier in tiers]
    solved = _run_with_retry(runner, package, [solve_op(t) for t in tasks])
    samples = [
        TaskSample(s, lv, t, r.value if r.ok else None)
        for (s, lv), t, r in zip(cells, tasks, solved)
    ]
    transcripts = Transcripts(
        samples, [], levels, [(m.id, m.tier) for m in models], panel.config.version, panel.simulated
    )

    if panel.simulated:
        panel.prime(samples, levels)
    jobs = [(i, m) for m in models for i in range(n)]
    replies = complete_cached(panel, cache, [(m, tasks[i]["prompt"]) for i, m in jobs])

    # The env sees the raw reply and, separately, the part after "Answer:", since
    # it may parse either. Truncated replies aren't judged: "12" cut from "128"
    # could pass or fail by luck.
    ops, owner = [], []
    for j, ((i, _), c) in enumerate(zip(jobs, replies)):
        if c.status == "ok":
            for candidate in dict.fromkeys((c.text, answer_tail(c.text) or c.text)):
                ops.append(verify_op(tasks[i], candidate))
                owner.append(j)
    scores: dict[int, list] = {}
    for j, r in zip(owner, _run_with_retry(runner, package, ops) if ops else []):
        scores.setdefault(j, []).append(r)

    threshold = cfg["a1"]["pass_threshold"]
    for j, ((i, m), c) in enumerate(zip(jobs, replies)):
        results = scores.get(j, [])
        score = max((r.value for r in results if r.ok), default=0.0)
        if c.status != "ok":
            outcome = c.status
        elif score >= threshold:
            outcome = "pass"
        elif not any(r.ok for r in results):
            outcome = "verify_error"
        else:
            tail, ref = answer_tail(c.text), samples[i].reference
            same_shape = ref is None or answer_kind(tail or "") == answer_kind(answer_tail(ref) or ref)
            outcome = "wrong_value" if tail and same_shape else "format_fail"
        transcripts.records.append(
            Transcript(
                i, samples[i].level, m.id, m.tier, c.status, c.text, score, outcome,
                c.key, c.hash, m.cost(c.usage),
            )
        )
    return transcripts


def run_a2(
    package: Package,
    runner: Runner,
    cfg: Mapping[str, Any],
    seeds: SeedSource,
    panel: Panel,
    cache: TranscriptCache | None = None,
) -> tuple[StageResult, Transcripts]:
    """``seeds`` (a sequence, or n -> sequence) must be disjoint from those of A0/A1;
    seed i goes to level i // tasks_per_level.

    Raises PanelUnavailable or SandboxError on infrastructure faults: no verdict
    is reached, and the assay should be retried.
    """
    per_level, levels = cfg["a2"]["tasks_per_level"], package.manifest.levels
    n = per_level * levels
    seeds = list(seeds(n) if callable(seeds) else seeds)[:n]
    if len(seeds) < n:
        raise ValueError(f"A2 needs {n} seeds, got {len(seeds)}")
    models = [(m.id, m.tier) for m in panel.config.models]
    label = {"simulated": panel.simulated, "panel_version": panel.config.version}

    cells = [(s, i // per_level) for i, s in enumerate(seeds)]
    generated = _run_with_retry(runner, package, [generate_op(s, lv) for s, lv in cells])
    errors = [r.error for r in generated if not r.ok]
    if errors:
        data = {**label, "generate_errors": dict(sorted(Counter(errors).items()))}
        nothing = Transcripts([], [], levels, models, panel.config.version, panel.simulated)
        return StageResult("A2", False, ["band:generate_failed"], data), nothing
    transcripts = ask_panel(package, runner, cfg, cells, [r.value for r in generated], panel, cache)

    passes = {m: [[] for _ in range(levels)] for m, _ in models}
    for r in transcripts.records:
        passes[r.model][r.level].append(int(r.passed))
    verdict = judge_band(passes, dict(models), cfg)
    rule = cfg["a2"].get("decision", "point")
    reasons = verdict["rules"][rule]
    costs = [r.cost_usd for r in transcripts.records]
    data = {
        **label,
        **verdict,
        "decision": rule,
        "band_quality": band_quality(verdict["strong_band"]),
        "tiers": dict(models),
        "errors": transcripts.error_histogram(),
        "truncation_rate": {
            m: sum(r.status == "truncated" for r in transcripts.records if r.model == m) / n
            for m, _ in models
        },
        "solve_failures": sum(s.reference is None for s in transcripts.samples),
        "seeds": seeds,
        "transcript_root": transcripts.manifest()["root"],
        "list_cost_usd": sum(c for c in costs if c is not None),
        "unpriced_calls": sum(c is None for c in costs),
    }
    return StageResult("A2", not reasons, list(reasons), data), transcripts
