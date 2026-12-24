"""Gymforge validator: discover -> fetch -> hash check -> Assay -> weights.

Every accept/reject decision is a pure function of public data (package bytes,
commit block, drand round, config), so any two honest validators agree and
anybody can recompute a report.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable

from gymforge.assay.config import config_digest, load_config
from gymforge.assay.pipeline import assay
from gymforge.chain import seeds as drand
from gymforge.chain.client import Chain, Submission
from gymforge.ep.loader import canonical_tar, load_tar, package_hash
from gymforge.ep.spec import EPError
from gymforge.neurons.fetch import FetchError, fetch_package
from gymforge.sandbox.base import Runner

log = logging.getLogger("gymforge.validator")

MAX_FETCH_ATTEMPTS = 5


@dataclass
class EPRecord:
    ep_hash: str
    hotkey: str
    commit_block: int
    url: str
    status: str = "pending"  # pending | accepted | rejected
    name: str = ""
    q: float = 0.0
    reasons: list[str] = field(default_factory=list)
    content_id: str = ""  # package identity regardless of who submitted it
    fetch_attempts: int = 0


class Validator:
    def __init__(
        self,
        chain: Chain,
        wallet: Any,
        runner: Runner,
        state_dir: Path,
        cfg: dict[str, Any] | None = None,
        fetch: Callable[[str], bytes] = fetch_package,
        beacon: Callable[[int], bytes] = drand.fetch_signature,
    ):
        self.chain, self.wallet, self.runner = chain, wallet, runner
        self.cfg = cfg or load_config()
        self.fetch, self.beacon = fetch, beacon
        self.dir = Path(state_dir)
        (self.dir / "reports").mkdir(parents=True, exist_ok=True)
        self.records: dict[str, EPRecord] = {}
        self.last_weights: dict[str, Any] = {}
        self._load()

    # -- persistence ---------------------------------------------------------

    @property
    def _state_path(self) -> Path:
        return self.dir / "validator_state.json"

    def _load(self) -> None:
        if self._state_path.exists():
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
            if raw["netuid"] != self.chain.netuid:
                raise RuntimeError(f"{self.dir} belongs to netuid {raw['netuid']}")
            self.records = {r["ep_hash"]: EPRecord(**r) for r in raw["eps"]}

    def _write(self, path: Path, text: str) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)

    def save(self, block: int) -> None:
        state = {
            "netuid": self.chain.netuid,
            "block": block,
            "validator": self.wallet.hotkey.ss58_address,
            "config_version": self.cfg["config_version"],
            "config_digest": config_digest(self.cfg),
            "eps": [asdict(r) for r in self.records.values()],
            "weights": self.last_weights,
        }
        self._write(self._state_path, json.dumps(state, indent=1))

    # -- evaluation ----------------------------------------------------------

    def _reject(self, rec: EPRecord, reason: str) -> None:
        rec.status, rec.reasons, rec.q = "rejected", [reason], 0.0
        log.info("REJECT %s %s", rec.name or rec.ep_hash[:12], reason)

    def evaluate(self, sub: Submission) -> EPRecord:
        """Assay one submission. DrandUnavailable/SandboxError mean "try later"."""
        rec = self.records.setdefault(
            sub.ep_hash, EPRecord(sub.ep_hash, sub.hotkey, sub.commit_block, sub.url)
        )
        rec.url = sub.url
        try:
            package = load_tar(self.fetch(sub.url))
        except FetchError as exc:
            rec.fetch_attempts += 1
            log.info("fetch %s failed (%s/%s): %s", sub.ep_hash[:12], rec.fetch_attempts, MAX_FETCH_ATTEMPTS, exc)
            if rec.fetch_attempts >= MAX_FETCH_ATTEMPTS:
                self._reject(rec, f"fetch:{exc}")
            return rec
        except EPError as exc:
            self._reject(rec, f"package:{exc.code}")
            return rec
        if package_hash(package, sub.hotkey).hex() != sub.ep_hash:
            self._reject(rec, "hash_mismatch")
            return rec
        rec.name = package.manifest.name
        rec.content_id = sha256(canonical_tar(package)).hexdigest()
        for other in self.records.values():
            if (
                other.content_id == rec.content_id
                and other.ep_hash != rec.ep_hash
                and (other.commit_block, other.ep_hash) < (rec.commit_block, rec.ep_hash)
            ):
                self._reject(rec, f"duplicate_of:{other.ep_hash[:16]}")
                return rec
        rnd = drand.evaluation_round(sub.commit_time, self.cfg["seeds"]["delay_s"])
        report = assay(
            package,
            runner=self.runner,
            cfg=self.cfg,
            signature=self.beacon(rnd),
            ep_hash=bytes.fromhex(sub.ep_hash),
            drand_round=rnd,
            hotkey=sub.hotkey,
            commit_block=sub.commit_block,
        )
        self._write(self.dir / "reports" / f"{sub.ep_hash}.json", report.to_json())
        rec.status, rec.reasons, rec.q = report.verdict, list(report.reasons), report.q or 0.0
        log.info("%s %s q=%.3f %s", report.verdict.upper(), rec.name, rec.q, rec.reasons[:4])
        return rec

    # -- weights -------------------------------------------------------------

    async def smith_weights(self) -> dict[int, float]:
        """Mechanism 0 weights. With nothing to reward, emission burns via the owner UID."""
        uids = {n.hotkey: n.uid for n in await self.chain.neurons()}
        weights: dict[int, float] = {}
        for rec in self.records.values():
            if rec.status == "accepted" and rec.q > 0 and rec.hotkey in uids:
                uid = uids[rec.hotkey]
                weights[uid] = weights.get(uid, 0.0) + rec.q
        if not weights:
            owner = await self.chain.owner_uid()
            weights = {owner: 1.0} if owner is not None else {}
        return weights

    async def step(self, set_weights: bool = True) -> dict[int, float]:
        settled = {h for h, r in self.records.items() if r.status != "pending"}
        for sub in await self.chain.submissions(skip=settled):
            try:
                await asyncio.to_thread(self.evaluate, sub)
            except drand.DrandUnavailable as exc:
                log.warning("beacon unavailable, retrying next step: %s", exc)
        weights = await self.smith_weights()
        if set_weights and weights:
            extrinsic = await self.chain.set_weights(self.wallet, 0, weights)
            self.last_weights = {
                "0": {"extrinsic": extrinsic, "raw": {str(u): w for u, w in sorted(weights.items())}}
            }
        self.save(await self.chain.block())
        return weights

    async def run(self, interval_s: float) -> None:
        while True:
            try:
                await self.step()
            except Exception:  # keep validating through RPC hiccups; state is on disk
                log.exception("validator step failed")
            await asyncio.sleep(interval_s)
