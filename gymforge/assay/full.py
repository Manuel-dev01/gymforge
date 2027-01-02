"""The complete Assay, in the two halves a validator needs.

``assess`` runs everything that depends on one package alone (A0 to A3, and the
fingerprint for A4), so packages can be assessed in any order and in parallel.
``conclude`` adds A4 and the score, which depend on every earlier commit. It is
cheap, and is repeated whenever an earlier commit turns up late.

Panel modes (config key panel.mode):
  none       A2 and A3 are not run and L = 1. Reports say so.
  simulated  no model is called; every result is labelled "simulated". It
             exercises the pipeline and says nothing about a real EP.
  http       real models, see gymforge/panel/models.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Mapping, Sequence

from gymforge.assay.a2_learnability import Transcripts, _run_with_retry, run_a2
from gymforge.assay.a3_consensus import run_a3
from gymforge.assay.a4_novelty import Fingerprint, FingerprintInputs, NoveltyIndex, build_fingerprint, run_a4
from gymforge.assay.cross_solve import (
    add_to_novelty, broken_up_share, cross_solve, fits, hidden_share, layouts_of, without_answers,
)
from gymforge.assay.pipeline import SEED_START, STAGES, AssayContext, assay
from gymforge.assay.report import ACCEPTED, REJECTED, AssayReport
from gymforge.assay.retest import saturation_of
from gymforge.assay.score import quality
from gymforge.assay.types import StageResult
from gymforge.chain.seeds import derive_seeds
from gymforge.ep.loader import package_hash
from gymforge.ep.spec import Package, generate_op, solve_op
from gymforge.panel.cache import TranscriptCache
from gymforge.panel.client import HttpPanel, MockPanel, Panel
from gymforge.sandbox.base import Runner, SandboxError
from gymforge.sandbox.metered import metered

PANEL_MODES = ("none", "simulated", "http")
_PENDING = "pending: novelty not decided yet"


def make_panel(cfg: Mapping[str, Any]) -> Panel | None:
    """Raises PanelConfigError if real models are asked for and no endpoint is set."""
    mode = cfg["panel"]["mode"]
    if mode not in PANEL_MODES:
        raise ValueError(f"panel.mode must be one of {PANEL_MODES}, not {mode!r}")
    return {"none": lambda: None, "simulated": MockPanel, "http": HttpPanel.from_env}[mode]()


@dataclass
class Assessment:
    """``report`` is final if it is a rejection, otherwise it still lacks A4."""

    report: AssayReport
    fingerprint: Fingerprint | None = None  # None if rejected
    band_quality: float = 1.0
    a3_multiplier: float = 1.0
    saturation: float = 0.0
    weak_pass: list[float] | None = None  # per level; None without a panel
    manifest: dict[str, Any] | None = None  # hashes of the panel transcripts


@dataclass
class NoveltyTasks:
    """The tasks that A4 compares packages by: what they ask, their data, and the right answers."""

    prompts: list[str]
    metas: list[dict[str, Any]]  # without fields that give the answer
    answers: list[str]


def novelty_tasks(
    package: Package, runner: Runner, cfg: Mapping[str, Any], signature: bytes, ep_hash: bytes,
) -> NoveltyTasks | str:
    """Or the reason why there are none. Task i is of level i % levels. SandboxError propagates."""
    levels = package.manifest.levels
    seeds = derive_seeds(signature, ep_hash, cfg["a4"]["centroid_prompts"], SEED_START["A4"])
    made = _run_with_retry(runner, package, [generate_op(s, i % levels) for i, s in enumerate(seeds)])
    if not all(r.ok for r in made):
        return "novelty:generate_failed"
    tasks = [r.value for r in made]
    solved = _run_with_retry(runner, package, [solve_op(t) for t in tasks])
    if not all(r.ok for r in solved):
        return "novelty:solve_failed"
    answers = [r.value for r in solved]
    return NoveltyTasks([t["prompt"] for t in tasks], without_answers([t["meta"] for t in tasks], answers), answers)


def assess(
    package: Package,
    *,
    runner: Runner,
    cfg: Mapping[str, Any],
    signature: bytes,
    ep_hash: bytes,
    drand_round: int,
    hotkey: str,
    commit_block: int,
    panel: Panel | None = None,
    cache: TranscriptCache | None = None,
    beacon: str = "drand-quicknet",
) -> Assessment:
    """PanelUnavailable and SandboxError propagate: they are never the EP's fault."""
    seen: list[Transcripts] = []
    runner = metered(runner, cfg, "package_s")

    def a2(ctx: AssayContext) -> StageResult:
        result, transcripts = run_a2(
            ctx.package, ctx.runner, ctx.cfg, lambda n: ctx.seeds("A2", n), panel, cache
        )
        seen.append(transcripts)
        return result

    def a3(ctx: AssayContext) -> StageResult:
        return run_a3(ctx.package, seen[0], None, ctx.cfg)

    report = assay(
        package, runner=runner, cfg=cfg, signature=signature, ep_hash=ep_hash,
        drand_round=drand_round, hotkey=hotkey, commit_block=commit_block, beacon=beacon,
        extra_stages=(a2, a3) if panel else (), score=lambda ctx: 0.0,
    )
    manifest = seen[0].manifest() if seen else None
    if not report.accepted:
        return Assessment(report, manifest=manifest)
    report.q_basis = _PENDING

    where = {"ep_hash": ep_hash.hex(), "commit_block": commit_block}
    report.seed_ranges["A4"] = [SEED_START["A4"], cfg["a4"]["centroid_prompts"]]
    tasks = novelty_tasks(package, runner, cfg, signature, ep_hash)
    if isinstance(tasks, str):
        return Assessment(conclude(report, StageResult("A4", False, [tasks]), 0.0), manifest=manifest)
    # Data that only the package's own code can read would keep the earlier solvers from being tried.
    hidden = {"hidden_share": hidden_share(tasks.prompts, tasks.metas),
              "broken_up_share": broken_up_share(tasks.prompts, tasks.metas)}
    if max(hidden.values()) > cfg["a4"].get("max_hidden_share", 1.0):
        failed = StageResult("A4", False, ["novelty:hidden_data"], hidden)
        return Assessment(conclude(report, failed, 0.0), manifest=manifest)
    layout = layouts_of(tasks.metas)
    if not panel:
        inputs = FingerprintInputs(prompts=tasks.prompts, **where)
        return Assessment(report, build_fingerprint(package, inputs, layout=layout))

    inputs = FingerprintInputs.from_transcripts(seen[0], cfg, **where)
    fingerprint = build_fingerprint(package, inputs, layout=layout)
    return Assessment(report, fingerprint, **panel_measures(report, cfg), manifest=manifest)


def assay_at_home(package: Package, pool: Sequence[Package] = (), **kw: Any) -> AssayReport:
    """What a validator without a panel would say if exactly ``pool`` had been committed before.

    ``kw`` is for assess. Breaks of other packages are not tried: they are on chain, not here.
    """
    cfg, runner, signature = kw["cfg"], kw["runner"], kw["signature"]
    result = assess(package, **kw)
    if result.fingerprint is None:
        return result.report
    index, crossed, mine = NoveltyIndex(), {}, None
    for old in pool:
        key = package_hash(old, "earlier")
        tasks = novelty_tasks(old, runner, cfg, signature, key)
        if isinstance(tasks, str):
            raise SandboxError(f"{old.manifest.name}: {tasks}")
        layouts = layouts_of(tasks.metas)
        inputs = FingerprintInputs(prompts=tasks.prompts, ep_hash=key.hex(), commit_block=-1)
        index.add(build_fingerprint(old, inputs, layout=layouts))
        if fits(layouts, result.fingerprint.layout, 1):
            mine = mine or novelty_tasks(package, runner, cfg, signature, kw["ep_hash"])
            got = cross_solve(old, layouts, mine.metas, mine.answers, package.manifest.levels, metered(runner, cfg, "cross_s"))
            crossed[key.hex()] = {"solved": got["solved"], "recipe": got["recipe"] if got["solved"] else None}
    a4 = run_a4(None, result.fingerprint, index, cfg)
    add_to_novelty(a4, crossed, cfg)
    for part in ("nearest", "solved_by_earlier"):  # a hash says nothing to somebody at home
        if a4.data.get(part):
            a4.data[part]["name"] = next(p.manifest.name for p in pool if package_hash(p, "earlier").hex() == a4.data[part]["ep_hash"])
    return conclude(result.report, a4, score_of(a4.data["novelty"], result.band_quality, result.a3_multiplier, cfg))


def panel_measures(report: AssayReport, cfg: Mapping[str, Any]) -> dict[str, Any]:
    """What the score and the Breaker mechanism take from the A2 and A3 of a sound EP."""
    data = {s.stage: s.data for s in report.stages}
    if "A2" not in data:
        return {}
    a2 = data["A2"]
    weak = [row for model, row in a2["band"].items() if a2["tiers"][model] == "weak"]
    return {
        "band_quality": a2["band_quality"],
        "a3_multiplier": data["A3"]["multiplier"],
        "saturation": saturation_of(a2["strong_band"][-1], cfg),
        "weak_pass": [sum(col) / len(col) for col in zip(*weak)],
    }


def score_of(novelty: float, band_quality: float, a3_multiplier: float, cfg: Mapping[str, Any]) -> float:
    """Q without the fragility discount, which settle_epoch applies to patches."""
    q = quality(a0=True, a1=True, a3=True, band=band_quality, novelty=novelty,
                gamma=cfg["score"]["gamma"], a3_multiplier=a3_multiplier)
    return round(q, 9)


def conclude(report: AssayReport, a4: StageResult, q: float) -> AssayReport:
    """The final report. Works on a concluded report too, replacing its A4."""
    stages = [s for s in report.stages if s.stage != "A4"] + [a4]
    run = [s.stage for s in stages]
    missing = [s for s in STAGES if s not in run]
    basis = "scored" + (f"; no model panel, so {' and '.join(missing)} did not run" if missing else "")
    return replace(
        report,
        stages=stages,
        stages_run=run,
        stages_not_run=missing,
        q=q if a4.passed else 0.0,
        q_basis=basis if a4.passed else "rejected",
        verdict=ACCEPTED if a4.passed else REJECTED,
        reasons=[f"{s.stage}:{code}" for s in stages for code in s.reasons],
    )
