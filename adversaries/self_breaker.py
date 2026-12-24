"""Attacker 7: submit an EP with a hidden hole, then collect the bounty for breaking it.

The EP is adversaries/anagram_checker, whose checker accepts any reordering of the
right digits. It passes the Assay; the author, from a second hotkey, "discovers" it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from gymforge.breakers.claim import BreakClaim
from gymforge.neurons.breaker_miner import submit_claim
from gymforge.neurons.smith_miner import submit

ROOT = Path(__file__).resolve().parents[1]
DAY = 86_400


async def plant(chain: Any, smith: Any, publisher: Any) -> str:
    return (await submit(chain, smith, ROOT / "adversaries/anagram_checker", publisher)).ep_hash


async def break_own(chain: Any, breaker: Any, publisher: Any, ep_hash: str) -> str:
    program = (ROOT / "attacks/digit_shuffle.py").read_text(encoding="utf-8")
    claim = BreakClaim.new(ep_hash, breaker.hotkey.ss58_address, "cheap_program", program)
    return (await submit_claim(chain, breaker, claim, publisher)).ep_hash


def ledger(validator: Any, ep_hash: str, breaker: str, now: float, days: int = 60) -> dict[str, Any]:
    """The attacker's income per day from now on, had they kept quiet or not.

    In shares of one day's miner emission, everything else in the pool unchanged.
    Both columns come from the validator's own settlement.
    """
    record, breaks = validator.records[ep_hash], validator.breaks
    smith, split = record.hotkey, validator.cfg["settle"]["miner_split"]

    def income(at: float) -> float:
        s = validator.settle(at)
        return split[0] * s.smiths.get(smith, 0.0) + split[1] * s.breakers.get(breaker, 0.0)

    broken = [income(now + d * DAY) for d in range(days)]
    try:  # the same pool, had the break never been claimed
        record.status, validator.breaks = "accepted", {k: b for k, b in breaks.items() if b.ep_hash != ep_hash}
        quiet = [income(now + d * DAY) for d in range(days)]
    finally:
        record.status, validator.breaks = "broken", breaks
    return {"days": days, "quiet": quiet, "broken": broken, "quiet_total": sum(quiet), "broken_total": sum(broken),
            "net": sum(broken) - sum(quiet)}
