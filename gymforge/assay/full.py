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
from typing import Any, Mapping

from gymforge.assay.a2_learnability import Transcripts, _run_with_retry, run_a2
from gymforge.assay.a3_consensus import run_a3
from gymforge.assay.a4_novelty import Fingerprint, FingerprintInputs, build_fingerprint
from gymforge.assay.pipeline import SEED_START, STAGES, AssayContext, assay
from gymforge.assay.report import ACCEPTED, REJECTED, AssayReport
from gymforge.assay.retest import saturation_of
from gymforge.assay.score import quality
from gymforge.assay.types import StageResult
from gymforge.chain.seeds import derive_seeds
from gymforge.ep.spec import Package, generate_op
from gymforge.panel.cache import TranscriptCache
from gymforge.panel.client import HttpPanel, MockPanel, Panel
from gymforge.sandbox.base import Runner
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
        drand_round=drand_round, hotkey=hotkey, commit_block=commit_block,
        extra_stages=(a2, a3) if panel else (), score=lambda ctx: 0.0,
    )
    manifest = seen[0].manifest() if seen else None
    if not report.accepted:
        return Assessment(report, manifest=manifest)
    report.q_basis = _PENDING

    where = {"ep_hash": ep_hash.hex(), "commit_block": commit_block}
    if not panel:
        n, start, levels = cfg["a4"]["centroid_prompts"], SEED_START["A4"], package.manifest.levels
        seeds = derive_seeds(signature, ep_hash, n, start)
        report.seed_ranges["A4"] = [start, n]
        made = _run_with_retry(runner, package, [generate_op(s, i % levels) for i, s in enumerate(seeds)])
        prompts = [r.value["prompt"] for r in made if r.ok]
        if len(prompts) < n:
            return Assessment(conclude(report, StageResult("A4", False, ["novelty:generate_failed"]), 0.0))
        return Assessment(report, build_fingerprint(package, FingerprintInputs(prompts=prompts, **where)))

    fingerprint = build_fingerprint(package, FingerprintInputs.from_transcripts(seen[0], cfg, **where))
    return Assessment(report, fingerprint, **panel_measures(report, cfg), manifest=manifest)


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
