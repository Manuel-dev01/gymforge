"""Breaker miner: try attacks on revealed EPs at home, then claim the ones that work.

An attack is a file: ``*.py`` is a program of at most 1 KB defining
``answer(prompt)``, ``*.txt`` a constant response. Trying costs nothing on chain,
and uses the same verifier as validators do, but on random seeds and with the
published 50 ms limit instead of their more lenient one.

As with EPs, the hash of the claim is committed before the claim is revealed, so
the seeds it is judged on cannot be known in advance and nobody can steal it.

Where targets come from: the chain only holds each Smith's LATEST reveal, so a Smith
could hide a weak EP by revealing another one. Give ``pool`` a validator's published
validator_state.json to attack exactly the EPs that are being paid.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from gymforge.assay.a0_conformance import TooSlow
from gymforge.breakers.claim import BreakClaim, ClaimError
from gymforge.breakers.verify_break import BreakVerdict, verify_break
from gymforge.chain.client import Chain
from gymforge.chain.commitments import BREAKER_MECH, SMITH_MECH, Reveal
from gymforge.ep.loader import load_tar, package_hash
from gymforge.ep.spec import EPError, Package
from gymforge.neurons.fetch import FetchError
from gymforge.neurons.smith_miner import DirPublisher, publish
from gymforge.sandbox.base import Runner

log = logging.getLogger("gymforge.breaker")


@dataclass(frozen=True)
class Target:
    ep_hash: str
    hotkey: str
    url: str


def pool_targets(state: Path | str) -> list[Target]:
    """The EPs that a validator currently pays, from a file or an https URL you trust."""
    if str(state).startswith("https://"):
        import httpx

        text = httpx.get(str(state), timeout=20).raise_for_status().text
    else:
        text = Path(state).read_text(encoding="utf-8")
    return [Target(r["ep_hash"], r["hotkey"], r["url"]) for r in json.loads(text)["eps"] if r["status"] == "accepted"]


def load_attacks(directory: Path) -> list[tuple[str, str]]:
    """(claim_type, template) pairs to try, in file name order."""
    out = []
    for path in sorted(directory.iterdir()):
        text = path.read_text(encoding="utf-8") if path.suffix in (".py", ".txt") else ""
        if path.suffix == ".py":
            out += [("cheap_program", text), ("reference", text)]
        elif path.suffix == ".txt":
            out.append(("universal", text))
    return out


def find_break(
    package: Package, ep_hash: str, breaker: str, attacks: Iterable[tuple[str, str]],
    runner: Runner, cfg: Mapping[str, Any],
) -> tuple[BreakClaim, BreakVerdict] | None:
    """The most severe attack that works on ``package``, or None."""
    best = None
    useless: set[str] = set()  # programs that never passed: no other claim type will help
    for kind, template in attacks:
        if template in useless:
            continue
        try:
            claim = BreakClaim.new(ep_hash, breaker, kind, template)
            verdict = verify_break(claim, package, runner=runner, cfg=cfg, signature=secrets.token_bytes(48),
                                   claim_hash=claim.claim_hash(), time_margin=1.0)
        except (ClaimError, TooSlow) as exc:
            log.warning("skipping an attack: %s", exc)
            continue
        if not any(verdict.data.get("screen", {}).get("raw_pass_rate", [1])):
            useless.add(template)
        if verdict.confirmed and (best is None or verdict.severity > best[1].severity):
            best = (claim, verdict)
    return best


async def submit_claim(chain: Chain, wallet: Any, claim: BreakClaim, publisher: DirPublisher) -> Reveal:
    claim_hash = claim.claim_hash().hex()
    block = await chain.commit_hash(wallet, claim_hash, BREAKER_MECH)
    reveal = Reveal(claim_hash, block, publisher(claim_hash, claim.to_bytes(), ".json"))
    await publish(chain, wallet, reveal, BREAKER_MECH)
    log.info("claimed a %s break of %s at block %s", claim.claim_type, claim.ep_hash[:12], block)
    return reveal


async def hunt(
    chain: Chain, wallet: Any, attacks_dir: Path, publisher: DirPublisher, runner: Runner,
    cfg: Mapping[str, Any], fetch: Callable[[str], bytes], interval_s: float, rounds: int | None = None,
    pool: Path | str | None = None,
) -> list[BreakClaim]:
    """Scan the pool forever, or ``rounds`` times. Claims one break per pause, because
    channel 2 holds one reveal and validators read it once per step."""
    tried: set[str] = set()
    claims: list[BreakClaim] = []
    while rounds is None or rounds > 0:
        attacks = load_attacks(attacks_dir)
        try:
            targets: list[Any] = await asyncio.to_thread(pool_targets, pool) if pool else []
        except Exception as exc:
            log.warning("cannot read the pool, using the latest reveals: %r", exc)
            targets = []
        if not targets:
            targets = list(await chain.submissions(skip=tried, mechid=SMITH_MECH))
        for sub in targets:
            if sub.ep_hash in tried:
                continue
            tried.add(sub.ep_hash)
            try:
                package = load_tar(await asyncio.to_thread(fetch, sub.url))
            except (FetchError, EPError) as exc:
                log.info("cannot load %s: %s", sub.ep_hash[:12], exc)
                continue
            if package_hash(package, sub.hotkey).hex() != sub.ep_hash:
                continue
            found = await asyncio.to_thread(
                find_break, package, sub.ep_hash, wallet.hotkey.ss58_address, attacks, runner, cfg
            )
            if found:
                await submit_claim(chain, wallet, found[0], publisher)
                claims.append(found[0])
                break
        rounds = None if rounds is None else rounds - 1
        if rounds != 0:
            await asyncio.sleep(interval_s)
    return claims
