"""Re-testing accepted EPs: is the top level still hard for today's strong models?

Every accepted EP has a turn once per ``retest.every_epochs`` epochs, in a slot that
follows from its hash, so each epoch re-tests about a tenth of the pool. The seeds
come from the drand round that follows the first block of that epoch. Both can be
recomputed by anybody, and neither depends on what else is in the pool.

Only strong models and the top level are asked, because nothing else decides whether
an EP is saturated. The latest result replaces the one before it, A2's included.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from gymforge.assay.a2_learnability import Transcripts, _run_with_retry, ask_panel
from gymforge.assay.pipeline import SEED_BLOCK, STAGES
from gymforge.assay.score import saturation_from_top_pass
from gymforge.chain.seeds import derive_seeds
from gymforge.ep.spec import Package, generate_op
from gymforge.panel.cache import TranscriptCache
from gymforge.panel.client import Panel
from gymforge.sandbox.base import Runner, SandboxError

SEED_START = len(STAGES) * SEED_BLOCK  # after those of the Assay


@dataclass
class Retest:
    ep_hash: str
    epoch: int
    drand_round: int = 0  # 0: the chain hasn't told us yet when the epoch began
    panel_version: str = ""
    strong_top: float | None = None  # pass rate at the top level; None: still to be done
    saturation: float = 0.0
    transcript_root: str = ""
    decided_block: int = 0  # as for an EP

    @property
    def key(self) -> str:
        return f"{self.ep_hash}-{self.epoch}"

    @property
    def done(self) -> bool:
        return self.strong_top is not None


def due_epoch(ep_hash: str, commit_block: int, epoch: int, cfg: Mapping[str, Any]) -> int | None:
    """The EP's latest turn up to ``epoch``; None if it hasn't had one since its commit."""
    every = cfg.get("retest", {}).get("every_epochs", 0)
    if not every:
        return None
    last = epoch - (epoch - int(ep_hash[:16], 16)) % every
    return last if last > commit_block // cfg["score"]["epoch_blocks"] else None


def saturation_of(strong_top: float, cfg: Mapping[str, Any]) -> float:
    return saturation_from_top_pass(strong_top, cfg["a2"]["max_strong_top"], cfg["score"]["saturation_top_pass"])


def run_retest(
    package: Package,
    runner: Runner,
    cfg: Mapping[str, Any],
    signature: bytes,
    ep_hash: bytes,
    panel: Panel,
    cache: TranscriptCache | None = None,
) -> tuple[float, Transcripts]:
    """The strong tier's pass rate at the top level. PanelUnavailable and SandboxError propagate."""
    seeds = derive_seeds(signature, ep_hash, cfg["retest"]["tasks"], SEED_START)
    cells = [(s, package.manifest.levels - 1) for s in seeds]
    made = _run_with_retry(runner, package, [generate_op(s, lv) for s, lv in cells])
    if lost := [r.error for r in made if not r.ok]:
        # A1 and A2 reject an EP for this, so by now a busy host is the likelier cause.
        raise SandboxError(f"{len(lost)} of {len(made)} tasks could not be generated: {lost[0]}")
    transcripts = ask_panel(
        package, runner, cfg, cells, [r.value for r in made], panel, cache, tiers=("strong",)
    )
    passed = [r.passed for r in transcripts.records]
    return sum(passed) / len(passed), transcripts
