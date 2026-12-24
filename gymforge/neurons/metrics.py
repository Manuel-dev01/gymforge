"""Append what the chain says to a JSONL file, once per interval.

A validator's ``history`` holds what it decided. This holds what the network did with
it: incentive and emission per hotkey, every validator's weight rows, and prices. All
of it could be read from an archive node later, but testnet's nodes prune.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("gymforge.metrics")


async def record(chain: Any, out: Path, interval_s: float, rounds: int | None = None) -> None:
    """Forever, or ``rounds`` times. ``chain`` needs a ``snapshot()``, see SubtensorChain."""
    out.parent.mkdir(parents=True, exist_ok=True)
    while rounds is None or rounds > 0:
        try:
            line = json.dumps(await chain.snapshot(), separators=(",", ":"))
            with out.open("a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        except Exception:  # the next point matters more than this one
            log.exception("no metrics this time")
        rounds = None if rounds is None else rounds - 1
        if rounds != 0:
            await asyncio.sleep(interval_s)


def load(path: Path) -> list[dict[str, Any]]:
    """Every complete line; a crash can cut the last one short."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out
