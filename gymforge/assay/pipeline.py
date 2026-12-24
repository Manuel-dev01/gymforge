"""Run the Assay stages in order and assemble the report."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from gymforge import __version__
from gymforge.assay.a0_conformance import run_a0
from gymforge.assay.a1_soundness import a1_seed_count, run_a1
from gymforge.assay.config import config_digest
from gymforge.assay.report import ACCEPTED, REJECTED, AssayReport
from gymforge.assay.types import StageResult
from gymforge.chain.seeds import derive_seeds
from gymforge.ep.spec import Package
from gymforge.sandbox.base import Runner

STAGES = ("A0", "A1", "A2", "A3", "A4")

# Index ranges [start, start + SEED_BLOCK) into derive_seeds, one per stage. They
# are disjoint so that no stage's tasks reveal another's, and wide enough that a
# stage can draw more seeds later without moving its neighbours.
SEED_BLOCK = 10_000
SEED_START = {stage: i * SEED_BLOCK for i, stage in enumerate(STAGES)}


@dataclass
class AssayContext:
    """What a pluggable stage (A2-A4) gets to see."""

    package: Package
    runner: Runner
    cfg: dict[str, Any]
    signature: bytes
    ep_hash: bytes
    results: list[StageResult] = field(default_factory=list)
    seed_ranges: dict[str, list[int]] = field(default_factory=dict)

    def seeds(self, stage: str, n: int) -> list[int]:
        """The first n evaluation seeds of a stage; the range is put on record."""
        if not 0 < n <= SEED_BLOCK:
            raise ValueError(f"a stage may draw 1..{SEED_BLOCK} seeds, not {n}")
        start = SEED_START[stage]
        self.seed_ranges[stage] = [start, max(n, self.seed_ranges.get(stage, [start, 0])[1])]
        return derive_seeds(self.signature, self.ep_hash, n, start)

    def result(self, stage: str) -> StageResult | None:
        return next((r for r in self.results if r.stage == stage), None)


ExtraStage = Callable[[AssayContext], StageResult]


def _a0(ctx: AssayContext) -> StageResult:
    return run_a0(ctx.package, ctx.runner, ctx.cfg, ctx.seeds("A0", ctx.cfg["a0"]["determinism_seeds"]))


def _a1(ctx: AssayContext) -> StageResult:
    return run_a1(ctx.package, ctx.runner, ctx.cfg, ctx.seeds("A1", a1_seed_count(ctx.cfg)))


def assay(
    package: Package,
    *,
    runner: Runner,
    cfg: dict[str, Any],
    signature: bytes,
    ep_hash: bytes,
    drand_round: int,
    hotkey: str,
    commit_block: int | None,
    extra_stages: Sequence[ExtraStage] = (),
    score: Callable[[AssayContext], float] | None = None,
    beacon: str = "drand-quicknet",
) -> AssayReport:
    """Assay one package, stopping at the first failed stage.

    SandboxError propagates: an infrastructure fault is never a verdict on the EP.
    Without ``score`` an accepted package gets the placeholder q = 1.0.
    """
    ctx = AssayContext(package, runner, cfg, signature, ep_hash)
    for stage in (_a0, _a1, *extra_stages):
        ctx.results.append(stage(ctx))
        if not ctx.results[-1].passed:
            break

    accepted = all(r.passed for r in ctx.results)
    if not accepted:
        q, basis = 0.0, "rejected"
    elif score is not None:
        q, basis = float(score(ctx)), "scored"
    else:
        q, basis = 1.0, "placeholder: accepted, but no scorer ran"
    run = [r.stage for r in ctx.results]
    return AssayReport(
        gymforge_version=__version__,
        config_version=cfg["config_version"],
        config_digest=config_digest(cfg),
        ep_name=package.manifest.name,
        ep_version=package.manifest.version,
        package_hash=ep_hash.hex(),
        hotkey=hotkey,
        commit_block=commit_block,
        beacon=beacon,
        drand_round=drand_round,
        drand_signature=signature.hex(),
        seed_ranges=ctx.seed_ranges,
        runner_secure=runner.secure,
        stages=ctx.results,
        stages_run=run,
        stages_not_run=[s for s in STAGES if s not in run],
        q=q,
        q_basis=basis,
        verdict=ACCEPTED if accepted else REJECTED,
        reasons=[f"{r.stage}:{code}" for r in ctx.results for code in r.reasons],
    )
