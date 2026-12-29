"""Smith miner: self-assay an EP, commit its hash, publish it, reveal the URL.

The order is the point. The hash goes on chain first, so nobody can copy the
package before the author holds priority, and the evaluation seeds come from a
drand round published after that commitment.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gymforge.chain.client import Chain
from gymforge.chain.commitments import SMITH_MECH, Reveal
from gymforge.ep.loader import canonical_tar, load_dir, package_hash

log = logging.getLogger("gymforge.smith")

RETRY_S = 24.0  # two blocks
REVEAL_TRIES = 15  # about 8 minutes with the calls themselves; validators ignore a reveal after 10


@dataclass(frozen=True)
class DirPublisher:
    """Writes ``<hash>.tar`` (or ``.json`` for a break claim) into a directory that is served at ``base_url``.

    Works for anything that maps files to URLs: a static host, a synced bucket,
    a Hugging Face repo checkout, or the demo's local HTTP server.
    """

    out_dir: Path
    base_url: str

    def __call__(self, name: str, data: bytes, suffix: str = ".tar") -> str:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / f"{name}{suffix}").write_bytes(data)
        return f"{self.base_url.rstrip('/')}/{name}{suffix}"


async def publish(chain: Chain, wallet: Any, reveal: Reveal, mechid: int) -> None:
    """Validators ignore a reveal that comes late, so one hiccup must not cost the commit."""
    for left in reversed(range(REVEAL_TRIES)):
        try:
            await chain.publish(wallet, reveal, mechid)
            return
        except Exception as exc:
            if not left:
                raise
            log.warning("reveal failed, trying again: %r", exc)
            await asyncio.sleep(RETRY_S)


async def submit(chain: Chain, wallet: Any, ep_dir: Path, publisher: DirPublisher) -> Reveal:
    package = load_dir(ep_dir)
    ep_hash = package_hash(package, wallet.hotkey.ss58_address).hex()
    block = await chain.commit_hash(wallet, ep_hash)
    log.info("%s committed %s at block %s", package.manifest.name, ep_hash[:12], block)
    reveal = Reveal(ep_hash, block, publisher(ep_hash, canonical_tar(package)))
    await publish(chain, wallet, reveal, SMITH_MECH)
    log.info("%s revealed at %s", package.manifest.name, reveal.url)
    return reveal


async def watch_many(
    chain: Chain, miners: dict[Path, Any], publisher: DirPublisher, poll_s: float, journal: str, stagger_s: float = 60.0,
) -> None:
    """Several Smiths in one process, for a small machine. ``miners`` maps folders of packages to wallets.

    They start one after the other: every commit makes the next one dearer for a while.
    """
    async def one(i: int, envs: Path, wallet: Any) -> None:
        await asyncio.sleep(i * stagger_s)
        await watch(chain, wallet, envs, publisher, set(), poll_s, envs / journal.format(name=envs.name))

    await asyncio.gather(*(one(i, *item) for i, item in enumerate(miners.items())))


async def watch(
    chain: Chain, wallet: Any, envs: Path, publisher: DirPublisher, done: set[str], poll_s: float,
    journal: Path | None = None,
) -> None:
    """Submit each new package once. One at a time: channel 2 holds one reveal,

    and validators read it once per tempo, so wait a tempo between submissions.
    ``journal`` remembers across restarts what has been submitted: commits cost TAO.
    """
    if journal is not None and journal.exists():
        done |= set(journal.read_text(encoding="utf-8").split())
        # Restarted: validators may not have read the last reveal yet, and the next one replaces it.
        wait = journal.stat().st_mtime + poll_s - time.time()
        if wait > 0:
            await asyncio.sleep(min(poll_s, wait))
    while True:
        for ep_dir in sorted(p for p in envs.iterdir() if (p / "gymforge.toml").is_file()):
            ep_hash = package_hash(load_dir(ep_dir), wallet.hotkey.ss58_address).hex()
            if ep_hash in done:
                continue
            try:
                await submit(chain, wallet, ep_dir, publisher)
                done.add(ep_hash)
                if journal is not None:
                    with journal.open("a", encoding="utf-8") as f:
                        f.write(ep_hash + "\n")
            except Exception as exc:  # the commit price, or no connection; other Smiths may share this process
                log.warning("%s not submitted, retrying in %.0f s: %r", ep_dir.name, poll_s, exc)
            break
        await asyncio.sleep(poll_s)
