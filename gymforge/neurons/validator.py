"""Gymforge validator: discover -> fetch -> Assay -> judge breaks -> weights.

Every decision is a pure function of public data (package and claim bytes, commit
blocks, drand rounds, config), so any two honest validators agree and anybody can
recompute a report.

One step:
  1. Smith reveals (mechanism 0) are fetched and assessed in parallel, A0 to A3.
  2. Break claims (mechanism 1) are judged in commit order.
  3. Novelty (A4) is decided for all sound EPs in commit order. The solvers of earlier
     EPs are tried on each one's tasks: what they can solve is not new. An EP by the
     same Smith that matches one of their own BROKEN EPs is a patch: it must withstand
     the breaks of its predecessor, and earns at the fragility discount. Every EP
     must withstand the breaks of others that were claimed before it was committed.
  4. Accepted EPs whose turn it is are re-tested on the current model panel.
  5. settle_epoch turns the result into weights for both mechanisms.
An outage (sandbox, beacon, panel) leaves the item pending for the next step.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Any, Callable, Iterable

from gymforge.assay.a0_conformance import TooSlow
from gymforge.assay.a4_novelty import Fingerprint, NoveltyIndex, compare, run_a4
from gymforge.assay.config import config_digest, load_config
from gymforge.assay.cross_solve import add_to_novelty, cross_solve, fits, layouts_of, share_kept
from gymforge.assay.full import NoveltyTasks, assess, conclude, make_panel, novelty_tasks, score_of
from gymforge.assay.report import AssayReport
from gymforge.assay.retest import Retest, due_epoch, run_retest, saturation_of
from gymforge.assay.score import BURN, Break, EPEntry, Settlement, settle_epoch
from gymforge.breakers.claim import BreakClaim, ClaimError
from gymforge.breakers.verify_break import verify_break
from gymforge.chain import seeds as drand
from gymforge.chain.client import REVEAL_S, Chain, Submission
from gymforge.chain.commitments import BREAKER_MECH, SMITH_MECH
from gymforge.ep.loader import canonical_tar, load_tar, package_hash
from gymforge.ep.spec import EPError, Package
from gymforge.neurons.fetch import FetchError, fetch_package
from gymforge.panel.cache import TranscriptCache
from gymforge.panel.client import PanelUnavailable
from gymforge.sandbox.base import Runner, SandboxError
from gymforge.sandbox.metered import metered

log = logging.getLogger("gymforge.validator")

MAX_FETCH_ATTEMPTS = 5
LATE = "late_reveal"
STEP_S = 600.0  # start nothing new after this long, so that weights are never far off
MAX_HISTORY = 5_000  # points kept for the dashboard, about 70 days at one per epoch
SHORT_EPOCH = 60  # blocks; local chains use epochs too short to aim for a part of one
COMMIT_MARGIN = 10  # blocks a weight call may need to land in the epoch it was meant for
MAX_WEIGHT_LOG = 64  # weight calls kept for auditors; far more than commit-reveal can hold back
RETEST_EPOCHS = 64  # how long re-tests are kept for auditors
OUTAGE = (drand.DrandUnavailable, SandboxError, PanelUnavailable)


@dataclass
class EPRecord:
    ep_hash: str
    hotkey: str
    commit_block: int
    url: str
    status: str = "pending"  # pending | accepted | rejected | broken
    name: str = ""
    q: float = 0.0
    reasons: list[str] = field(default_factory=list)
    content_id: str = ""  # package identity regardless of who submitted it
    fetch_attempts: int = 0
    commit_time: float = 0.0
    reveal_time: float = 0.0
    sound: bool = False  # passed A0 to A3; everything below is set then
    band_quality: float = 1.0
    a3_multiplier: float = 1.0
    saturation: float = 0.0  # as of A2; re-tests are kept apart
    weak_pass: list[float] | None = None
    novelty: float | None = None
    predecessor: str | None = None  # the broken EP that this one patches
    withstood: dict[str, bool | None] = field(default_factory=dict)  # breaks replayed on it; None: owed
    # Earlier EPs whose solver was tried on its tasks: how many it solved, and how they were
    # handed over (see cross_solve.py); None: owed.
    crossed: dict[str, dict[str, Any] | None] = field(default_factory=dict)
    decided_block: int = 0  # basis block of the first weights that took the verdict into account
    recheck: bool = False  # judged under earlier rules; that verdict counts until the new one is in


@dataclass
class BreakRecord:
    claim_hash: str
    breaker: str
    commit_block: int
    commit_time: float
    url: str
    status: str = "pending"  # pending | confirmed | rejected
    ep_hash: str = ""
    claim_type: str = ""
    template_id: str = ""
    severity: float = 0.0
    pass_rate: float = 0.0
    reasons: list[str] = field(default_factory=list)
    attempts: int = 0
    reveal_time: float = 0.0
    decided_block: int = 0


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
        concurrency: int = 3,
        panel: Any = None,
        step_s: float = STEP_S,
        weights_every: int = 0,
    ):
        self.chain, self.wallet, self.runner = chain, wallet, runner
        self.cfg = cfg or load_config()
        self.fetch, self.beacon, self.concurrency = fetch, beacon, concurrency
        self.step_s, self.weights_every = step_s, weights_every  # seconds; blocks between weight calls
        self._deadline = float("inf")
        self.backlog = 0  # items that the last step had no time for
        self.dir = Path(state_dir)
        for name in ("reports", "breaks", "packages", "fingerprints", "transcripts"):
            (self.dir / name).mkdir(parents=True, exist_ok=True)
        self.panel = panel or make_panel(self.cfg)
        self.cache = TranscriptCache(self.dir / "panel_cache")
        self.records: dict[str, EPRecord] = {}
        self.breaks: dict[str, BreakRecord] = {}
        self.retests: dict[str, Retest] = {}
        self._prints: dict[str, Fingerprint] = {}
        self._layouts: dict[str, Any] = {}  # of EPs whose fingerprint is older than cross-solving
        self._rounds: dict[int, bytes] = {}  # drand signatures
        self._fits: dict[tuple[str, str], bool] = {}  # earlier EP, later EP: does the data fit?
        self._dirty = True  # novelty has to be decided again
        self.weight_log: list[dict[str, Any]] = []
        self._saved_at = 0  # block of the last finished step
        self._basis = (0, 0.0)  # block and chain time that the current weights are as of
        self.history: list[dict[str, Any]] = []
        self.upgrades: list[dict[str, Any]] = []  # which rules were left behind, and the last block under them
        self._load()
        # Auditors replay with exactly these settings.
        self._write(self.dir / "config.json", json.dumps(self.cfg, sort_keys=True, indent=1))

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
            self.breaks = {b["claim_hash"]: BreakRecord(**b) for b in raw.get("breaks", [])}
            self.retests = {t.key: t for t in (Retest(**r) for r in raw.get("retests", []))}
            self._saved_at = raw["block"]
            self.history = raw.get("history", [])
            self.weight_log = raw.get("weight_log", [])
            self.upgrades = raw.get("upgrades", [])
            if raw["config_digest"] != config_digest(self.cfg):
                self._upgrade(raw["config_digest"], raw["block"])

    def _upgrade(self, old: str, block: int) -> None:
        """New rules: every EP that could still be paid has to pass them as well. The verdicts on
        broken and unsound ones stand, so a Breaker keeps the pay for a break made under the old rules."""
        self.upgrades = [*self.upgrades, {"from": old, "block": block}]
        for rec in self.records.values():
            rec.recheck = rec.sound and rec.status != "broken"
        log.info("rules %s replace %s: %s packages to test again", self.cfg["config_version"], old,
                 sum(r.recheck for r in self.records.values()))

    def _write(self, path: Path, text: str) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)

    def save(self, block: int | None = None) -> None:
        self._saved_at = self._saved_at if block is None else block
        state = {
            "netuid": self.chain.netuid,
            "block": self._saved_at,
            "validator": self.wallet.hotkey.ss58_address,
            "config_version": self.cfg["config_version"],
            "config_digest": config_digest(self.cfg),
            "eps": [asdict(r) for r in self.records.values()],
            "breaks": [asdict(b) for b in self.breaks.values()],
            "retests": [asdict(t) for t in self.retests.values()],
            "weight_log": self.weight_log,
            "history": self.history,
            "upgrades": self.upgrades,
        }
        self._write(self._state_path, json.dumps(state, indent=1))

    # -- evaluation ----------------------------------------------------------

    def _reject(self, rec: EPRecord, reason: str) -> None:
        rec.status, rec.reasons, rec.q = "rejected", [reason], 0.0
        log.info("REJECT %s %s", rec.name or rec.ep_hash[:12], reason)

    def admit(self, sub: Submission) -> Package | None:
        """Fetch and identify a package; None if it was rejected or is unreachable."""
        rec = self.records.setdefault(
            sub.ep_hash, EPRecord(sub.ep_hash, sub.hotkey, sub.commit_block, sub.url)
        )
        rec.url, rec.commit_time, rec.reveal_time = sub.url, sub.commit_time, sub.reveal_time
        if self._late(sub):
            self._reject(rec, LATE)
            return None
        if rec.content_id:  # fetched in an earlier step, but not decided then
            return self._package(sub.ep_hash)
        try:
            package = load_tar(self.fetch(sub.url))
            if package_hash(package, sub.hotkey).hex() != sub.ep_hash:
                raise EPError("hash_mismatch")
        except (FetchError, EPError) as exc:
            # A wrong file may be a hiccup of the host as well as an unreachable one.
            code = f"fetch:{exc}" if isinstance(exc, FetchError) else exc.code
            why = code if code.startswith(("fetch:", "hash_mismatch")) else f"package:{code}"
            rec.fetch_attempts += 1
            log.info("fetch %s failed (%s/%s): %s", sub.ep_hash[:12], rec.fetch_attempts, MAX_FETCH_ATTEMPTS, why)
            if rec.fetch_attempts >= MAX_FETCH_ATTEMPTS:
                self._reject(rec, why)
            return None
        rec.name = package.manifest.name
        tar = canonical_tar(package)
        rec.content_id = sha256(tar).hexdigest()
        # Rejected ones too: a verdict that nobody can check again is worth little.
        (self.dir / "packages" / f"{sub.ep_hash}.tar").write_bytes(tar)
        return package

    def _late(self, sub: Submission) -> bool:
        """The seeds become public ``delay_s`` after the commit. Whoever reveals later than
        ``reveal_s`` could have looked at them, or have waited for somebody else's break."""
        return sub.reveal_time - sub.commit_time > self.cfg["seeds"].get("reveal_s", float("inf"))

    def _original_of(self, rec: EPRecord) -> EPRecord | None:
        """The earliest-committed identical package, if it is not ``rec`` itself."""
        same = [r for r in self.records.values() if r.content_id == rec.content_id]
        first = min(same, key=lambda r: (r.commit_block, r.ep_hash))
        return None if first is rec else first

    def _signature(self, commit_time: float) -> tuple[int, bytes]:
        rnd = drand.evaluation_round(commit_time, self.cfg["seeds"]["delay_s"])
        if rnd not in self._rounds:
            self._rounds[rnd] = self.beacon(rnd)
        return rnd, self._rounds[rnd]

    def evaluate(self, sub: Submission, package: Package) -> None:
        """A0 to A3 for one admitted package. Raises one of OUTAGE to be tried again later."""
        rec = self.records[sub.ep_hash]
        original = self._original_of(rec)
        if original is not None:
            self._reject(rec, f"duplicate_of:{original.ep_hash[:16]}")
            return
        rnd, signature = self._signature(sub.commit_time)
        result = assess(
            package,
            runner=self.runner,
            cfg=self.cfg,
            signature=signature,
            ep_hash=bytes.fromhex(sub.ep_hash),
            drand_round=rnd,
            hotkey=sub.hotkey,
            commit_block=sub.commit_block,
            panel=self.panel,
            cache=self.cache,
        )
        if result.manifest:
            self._write(self.dir / "transcripts" / f"{sub.ep_hash}.json", json.dumps(result.manifest))
        self._write(self._report_path(rec), result.report.to_json())
        if result.fingerprint is None:
            rec.status, rec.reasons = "rejected", list(result.report.reasons)
            rec.sound, rec.q, self._dirty = False, 0.0, True  # it may have been in the pool so far
            log.info("REJECTED %s %s", rec.name, rec.reasons[:4])
            return
        self._write(self.dir / "fingerprints" / f"{sub.ep_hash}.json", json.dumps(result.fingerprint.to_json()))
        rec.band_quality, rec.a3_multiplier = result.band_quality, result.a3_multiplier
        rec.saturation, rec.weak_pass = result.saturation, result.weak_pass
        rec.sound = self._dirty = True
        log.info("SOUND %s (%s passed)", rec.name, ", ".join(result.report.stages_run))

    def recheck(self, rec: EPRecord) -> None:
        """Test an EP again after an upgrade, on the same seeds. Raises one of OUTAGE to be tried again later."""
        if rec.status != "broken":  # meanwhile, by a claim
            self.evaluate(
                Submission(-1, rec.hotkey, rec.ep_hash, rec.url, rec.commit_block, rec.commit_time, rec.reveal_time),
                self._package(rec.ep_hash),
            )
            self._prints.pop(rec.ep_hash, None)
            self._fits = {pair: fit for pair, fit in self._fits.items() if rec.ep_hash not in pair}
            rec.withstood, rec.crossed = {}, {}
        rec.recheck = False

    def _report_path(self, rec: EPRecord) -> Path:
        return self.dir / "reports" / f"{rec.ep_hash}.json"

    def _package(self, ep_hash: str) -> Package:
        return load_tar((self.dir / "packages" / f"{ep_hash}.tar").read_bytes())

    def _fingerprint(self, ep_hash: str) -> Fingerprint:
        if ep_hash not in self._prints:
            path = self.dir / "fingerprints" / f"{ep_hash}.json"
            self._prints[ep_hash] = Fingerprint.from_json(json.loads(path.read_text(encoding="utf-8")))
        return self._prints[ep_hash]

    # -- breaks --------------------------------------------------------------

    def judge(self, sub: Submission) -> None:
        """Judge one break claim. Stays pending while its target or a service is not ready."""
        rec = self.breaks.setdefault(
            sub.ep_hash, BreakRecord(sub.ep_hash, sub.hotkey, sub.commit_block, sub.commit_time, sub.url)
        )
        rec.url, rec.reveal_time = sub.url, sub.reveal_time

        def reject(*reasons: str) -> None:
            rec.status, rec.reasons = "rejected", list(reasons)
            log.info("BREAK REJECTED %s %s", rec.claim_hash[:12], rec.reasons)

        def later(reason: str) -> None:
            rec.attempts += 1
            if rec.attempts >= MAX_FETCH_ATTEMPTS:
                reject(reason)

        if self._late(sub):
            return reject(LATE)
        try:
            claim = BreakClaim.from_bytes(self.fetch(sub.url))
        except FetchError as exc:
            return later(f"fetch:{exc}")
        except ClaimError as exc:
            return later(exc.code)
        rec.ep_hash, rec.claim_type, rec.template_id = claim.ep_hash, claim.claim_type, claim.template_id()
        if claim.claim_hash().hex() != sub.ep_hash:
            return later("claim_hash_mismatch")
        target = self.records.get(claim.ep_hash)
        if target is None:
            return later("unknown_ep")
        if target.status == "pending":
            return None  # judged once the EP itself has been
        if target.status == "rejected":
            return reject("ep_not_in_pool")
        if target.commit_block >= sub.commit_block:
            return reject("claim_before_ep")
        if any((b.commit_block, b.claim_hash) < (sub.commit_block, sub.ep_hash) for b in self._breaks_of(target.ep_hash)):
            return reject("already_broken")  # only the first claim is paid
        if not self._breaks_of(target.ep_hash):
            # An earlier claim in this very step may have shown that the EP should not be in the pool.
            known = self._replay_all(target, self._known_breaks(target), if_slow=True).values()
            if None in known:
                return None
            if False in known:
                return reject("ep_not_in_pool")

        rnd, signature = self._signature(sub.commit_time)
        try:
            verdict = verify_break(
                claim,
                self._package(claim.ep_hash),
                runner=self.runner,
                cfg=self.cfg,
                signature=signature,
                claim_hash=bytes.fromhex(sub.ep_hash),
                submitter=sub.hotkey,
                smith=target.hotkey,
                weak_pass_by_level=target.weak_pass,
            )
        except TooSlow as exc:
            return reject(f"too_slow:{exc}")
        published = {"claim": json.loads(claim.to_bytes()), "commit_block": sub.commit_block,
                     "drand_round": rnd, "config_digest": config_digest(self.cfg), "verdict": asdict(verdict)}
        self._write(self.dir / "breaks" / f"{sub.ep_hash}.json", json.dumps(published, sort_keys=True))
        if not verdict.confirmed:
            return reject(*verdict.reasons)
        rec.status, rec.reasons = "confirmed", list(verdict.reasons)
        rec.severity, rec.pass_rate = verdict.severity, verdict.pass_rate
        target.status, self._dirty = "broken", True
        log.info("BROKEN %s by %s: %s", target.name, rec.breaker[:12], rec.reasons)
        return None

    def _confirmed(self) -> list[BreakRecord]:
        found = [b for b in self.breaks.values() if b.status == "confirmed"]
        return sorted(found, key=lambda b: (b.commit_block, b.claim_hash))

    def _breaks_of(self, ep_hash: str) -> list[BreakRecord]:
        return [b for b in self._confirmed() if b.ep_hash == ep_hash]

    def _known_breaks(self, rec: EPRecord) -> list[BreakRecord]:
        """The latest different attacks that worked on any EP and were claimed before ``rec``
        was committed. The order is the chain's, so it doesn't matter when each was judged."""
        attacks: dict[str, BreakRecord] = {}
        for b in self._confirmed():
            if b.commit_block < rec.commit_block:
                attacks.setdefault(b.template_id or b.claim_hash, b)
        limit = self.cfg.get("breaks", {}).get("replay_known", 0)
        return list(attacks.values())[-limit:] if limit else []

    def _replay(self, rec: EPRecord, b: BreakRecord) -> bool:
        """Whether ``rec`` withstands the break, on its own seeds. The verdict is that of a claim
        against ``rec``: a program that solves the task, or that never fits it, does no harm."""
        saved = json.loads((self.dir / "breaks" / f"{b.claim_hash}.json").read_text(encoding="utf-8"))
        claim = BreakClaim(**saved["claim"])
        return not verify_break(
            claim, self._package(rec.ep_hash), runner=self.runner, cfg=self.cfg,
            signature=self._signature(rec.commit_time)[1], claim_hash=claim.claim_hash(),
            weak_pass_by_level=rec.weak_pass,
        ).confirmed

    def _replay_all(self, rec: EPRecord, breaks: Iterable[BreakRecord], if_slow: bool) -> dict[str, bool | None]:
        """Up to the first one that ``rec`` doesn't withstand, or that an outage prevents (None)."""
        out: dict[str, bool | None] = {}
        for b in breaks:
            if rec.withstood.get(b.claim_hash) is None:
                try:
                    if time.monotonic() > self._deadline:
                        raise SandboxError("this step's time is up")
                    rec.withstood[b.claim_hash] = self._replay(rec, b)
                except TooSlow:
                    rec.withstood[b.claim_hash] = if_slow
                except OUTAGE as exc:
                    log.warning("cannot replay break %s on %s yet: %s", b.claim_hash[:12], rec.ep_hash[:12], exc)
                    rec.withstood[b.claim_hash] = None
            out[b.claim_hash] = rec.withstood[b.claim_hash]
            if not out[b.claim_hash]:
                break
        return out

    # -- novelty -------------------------------------------------------------

    def _tasks_of(self, rec: EPRecord) -> NoveltyTasks:
        package = self._package(rec.ep_hash)
        runner = metered(self.runner, self.cfg, "package_s")
        tasks = novelty_tasks(package, runner, self.cfg, self._signature(rec.commit_time)[1], bytes.fromhex(rec.ep_hash))
        if isinstance(tasks, str):  # A0, A1 and A4 had no such trouble, so a busy host is the likelier cause
            raise SandboxError(f"{rec.ep_hash[:12]}: {tasks}")
        return tasks

    def _layout(self, rec: EPRecord) -> Any:
        """None if it can't be told right now. EPs that broke under earlier rules are not tested
        again, but a copy of one is still a copy."""
        layout = self._fingerprint(rec.ep_hash).layout or self._layouts.get(rec.ep_hash)
        if layout is None:
            try:
                layout = self._layouts[rec.ep_hash] = layouts_of(self._tasks_of(rec).metas)
            except OUTAGE as exc:
                log.warning("no task layout of %s yet: %s", rec.ep_hash[:12], exc)
        return layout

    def _cross(self, rec: EPRecord, old: EPRecord, tasks: Callable[[], NoveltyTasks]) -> dict[str, Any]:
        """How many of ``rec``'s tasks the solver of ``old`` gets right."""
        layout = self._layout(old)
        if layout is None:
            raise SandboxError("the earlier EP's tasks are not available")
        mine = tasks()
        got = cross_solve(self._package(old.ep_hash), layout, mine.metas, mine.answers,
                          self._package(rec.ep_hash).manifest.levels, metered(self.runner, self.cfg, "cross_s"))
        solved = got["solved"] if got else 0
        return {"solved": solved, "recipe": got["recipe"] if solved else None}

    def _cross_all(self, rec: EPRecord, earlier: Iterable[EPRecord]) -> dict[str, dict[str, Any] | None]:
        """``rec`` against every earlier EP whose tasks are laid out in a way that fits."""
        layout = self._fingerprint(rec.ep_hash).layout
        if layout is None or "cross_solve" not in self.cfg["a4"]:
            return {}
        out: dict[str, dict[str, Any] | None] = {}
        todo = []
        for old in earlier:
            known = self._fingerprint(old.ep_hash).layout
            if known is not None:
                pair = old.ep_hash, rec.ep_hash
                if pair not in self._fits:
                    self._fits[pair] = bool(fits(known, layout, 1))
                if not self._fits[pair]:
                    continue
            out[old.ep_hash] = rec.crossed.get(old.ep_hash)
            if out[old.ep_hash] is None:
                todo.append(old)
        lock, made = threading.Lock(), []

        def tasks() -> NoveltyTasks:
            with lock:  # once for all, whether it works or not, and only if they are needed
                if not made:
                    try:
                        made.append(self._tasks_of(rec))
                    except OUTAGE as exc:
                        made.append(exc)
                if isinstance(made[0], Exception):
                    raise made[0]
                return made[0]

        def one(old: EPRecord) -> None:
            try:
                if time.monotonic() > self._deadline:
                    raise SandboxError("this step's time is up")
                out[old.ep_hash] = self._cross(rec, old, tasks)
            except OUTAGE as exc:
                log.warning("cannot try the solver of %s on %s yet: %s", old.ep_hash[:12], rec.ep_hash[:12], exc)
            except Exception:  # two strangers' packages: nothing in them may stop the weights
                log.exception("the solver of %s cannot be tried on %s", old.ep_hash[:12], rec.ep_hash[:12])
                out[old.ep_hash] = {"solved": 0, "recipe": None}

        if todo:
            with ThreadPoolExecutor(self.concurrency) as pool:
                list(pool.map(one, todo))
            rec.crossed |= {old.ep_hash: out[old.ep_hash] for old in todo}
        return out

    def rank(self) -> None:
        """Decide A4 for every sound EP, in commit order.

        Always starts over: an earlier commit that arrives late takes priority over
        copies already accepted, and a break turns a Smith's near-copy into a patch.
        """
        pool, zero = NoveltyIndex(), self.cfg["a4"]["code_sim_zero"]
        earlier: list[EPRecord] = []
        complete = True
        for rec in sorted((r for r in self.records.values() if r.sound), key=lambda r: (r.commit_block, r.ep_hash)):
            fp = self._fingerprint(rec.ep_hash)
            crossed = self._cross_all(rec, earlier)
            tasks = self.cfg["a4"]["centroid_prompts"]
            same = {h for h, c in crossed.items() if c and share_kept(c["solved"], tasks, self.cfg) == 0}
            ancestors = [
                old for old in earlier
                if old.hotkey == rec.hotkey and self._breaks_of(old.ep_hash)
                and (old.ep_hash in same or compare(fp, self._fingerprint(old.ep_hash), zero)["n_calibrated"] == 0)
            ]
            own = {a.ep_hash for a in ancestors}
            a4 = run_a4(None, fp, pool, self.cfg, exclude=sorted(own))
            add_to_novelty(a4, {h: c for h, c in crossed.items() if h not in own}, self.cfg)
            if a4.passed and None in crossed.values():
                complete = False
                if not (rec.decided_block and rec.status in ("accepted", "broken")):  # not paid so far
                    rec.status = "pending"
                    continue
            if a4.passed:
                inherited = [b for a in ancestors for b in self._breaks_of(a.ep_hash)]
                replayed = self._replay_all(rec, inherited, if_slow=False)
                if False in replayed.values():
                    a4.passed, a4.reasons = False, ["patch:still_broken"]
                elif None not in replayed.values():
                    known = self._replay_all(
                        rec, [b for b in self._known_breaks(rec) if b.claim_hash not in replayed], if_slow=True
                    )
                    replayed |= known
                    # An EP with a break of its own stays broken, or its Breaker would lose their pay.
                    if False in known.values() and not self._breaks_of(rec.ep_hash):
                        a4.passed = False
                        a4.reasons = [f"known_break:{h[:16]}" for h, ok in known.items() if ok is False]
                a4.data["replayed_breaks"] = replayed
                if None in replayed.values():
                    complete = False
                    if not (rec.decided_block and rec.status in ("accepted", "broken")):  # not paid so far
                        rec.status = "pending"
                        continue
            rec.predecessor = ancestors[-1].ep_hash if ancestors else None
            rec.novelty = a4.data["novelty"]
            q = score_of(rec.novelty, rec.band_quality, rec.a3_multiplier, self.cfg)
            a4.data["predecessor"] = rec.predecessor
            path = self._report_path(rec)
            report = conclude(AssayReport.from_json(path.read_text(encoding="utf-8")), a4, q)
            self._write(path, report.to_json())
            before = rec.status
            rec.q, rec.reasons = report.q or 0.0, list(report.reasons)
            rec.status = "broken" if a4.passed and self._breaks_of(rec.ep_hash) else report.verdict
            if a4.passed:
                pool.add(fp)
                earlier.append(rec)
            if rec.status != before:
                log.info("%s %s q=%.3f %s", rec.status.upper(), rec.name, rec.q, rec.reasons[:4])
        self._dirty = not complete

    # -- re-tests ------------------------------------------------------------

    def _owe_retests(self, epoch: int) -> None:
        """Put the re-tests that are due on the books, and take off those nobody needs any more."""
        for rec in self.records.values():
            if self.panel and rec.status == "accepted":
                due = due_epoch(rec.ep_hash, rec.commit_block, epoch, self.cfg)
                if due is not None:
                    owed = Retest(rec.ep_hash, due)
                    self.retests.setdefault(owed.key, owed)
        newest: dict[tuple[str, bool], int] = {}
        for t in self.retests.values():
            newest[t.ep_hash, t.done] = max(t.epoch, newest.get((t.ep_hash, t.done), 0))

        def keep(t: Retest) -> bool:
            if not t.done and self.records[t.ep_hash].status != "accepted":
                return False
            return t.epoch == newest[t.ep_hash, t.done] or (t.done and t.epoch > epoch - RETEST_EPOCHS)

        self.retests = {k: t for k, t in self.retests.items() if keep(t)}

    def retest(self, t: Retest) -> None:
        """Raises one of OUTAGE to be tried again later; until then the previous result counts."""
        top, transcripts = run_retest(
            self._package(t.ep_hash), self.runner, self.cfg, self.beacon(t.drand_round),
            bytes.fromhex(t.ep_hash), self.panel, self.cache,
        )
        manifest = transcripts.manifest()
        self._write(self.dir / "transcripts" / f"{t.key}.json", json.dumps(manifest))
        t.panel_version, t.transcript_root = transcripts.panel_version, manifest["root"]
        t.strong_top, t.saturation = top, saturation_of(top, self.cfg)
        log.info("RE-TEST %s: strong models pass %.0f%% at the top level", self.records[t.ep_hash].name, 100 * top)

    # -- weights -------------------------------------------------------------

    def _remember(self, block: int, now: float, settled: Settlement) -> None:
        """One point for the dashboard per epoch, and whenever something changed."""
        counts = dict(Counter(r.status for r in self.records.values()))
        shares = {"smiths": settled.smiths, "breakers": settled.breakers}
        point = {"block": block, "time": now, "eps": counts,
                 **{k: {h: round(x, 4) for h, x in sorted(v.items())} for k, v in shares.items()}}
        if self.history:
            last = self.history[-1]
            same = all(last[k] == point[k] for k in ("eps", "smiths", "breakers"))
            if same and block - last["block"] < self.cfg["score"]["epoch_blocks"]:
                return
        self.history = [*self.history, point][-MAX_HISTORY:]

    def settle(self, now: float) -> Settlement:
        """This epoch's shares of both mechanisms, by hotkey, as of chain time ``now``."""
        day, settings, score = 86_400, self.cfg["settle"], self.cfg["score"]
        done = sorted((t for t in self.retests.values() if t.done), key=lambda t: t.epoch)
        retested = {t.ep_hash: t.saturation for t in done}  # the latest one counts
        eps = [
            EPEntry(
                r.ep_hash, r.hotkey, r.q, max(0.0, now - r.commit_time) / day,
                r.commit_block // score["epoch_blocks"], (r.commit_block, 0, r.ep_hash),
                retested.get(r.ep_hash, r.saturation), r.predecessor,
            )
            for r in self.records.values()
            if r.status in ("accepted", "broken")
        ]
        breaks = [
            Break(b.ep_hash, b.breaker, b.severity, max(0.0, now - b.commit_time) / day,
                  (b.commit_block, 0, b.claim_hash))
            for b in self.breaks.values()
            if b.status == "confirmed"
        ]
        return settle_epoch(
            eps,
            breaks,
            max_new_per_epoch=score["max_new_eps_per_epoch"],
            half_life_days=score["half_life_days"],
            cap_fraction=settings["cap_fraction"],
            fragility=settings["fragility"],
            horizon_days=settings["horizon_days"],
            miner_split=tuple(settings["miner_split"]),
        )

    async def weights(self) -> dict[int, dict[int, float]]:
        """uid -> share, per mechanism. BURN, and what a deregistered hotkey would have
        earned, go to the owner UID: spreading it would inflate everybody else."""
        neurons, owner = await self.chain.neurons(), await self.chain.owner_uid()
        block = await self.chain.block()
        now = await self.chain.block_time_of(block)
        decided = [r for r in [*self.records.values(), *self.breaks.values()] if r.status != "pending"]
        for item in [*decided, *(t for t in self.retests.values() if t.done)]:
            item.decided_block = item.decided_block or block
        settled = self.settle(now)
        self._basis = (block, now)
        self._remember(block, now, settled)
        return self.rows(settled, {n.hotkey: n.uid for n in neurons}, owner)

    @staticmethod
    def rows(settled: Settlement, uids: dict[str, int], owner: int | None) -> dict[int, dict[int, float]]:
        out: dict[int, dict[int, float]] = {}
        for mechid, shares in ((SMITH_MECH, settled.smiths), (BREAKER_MECH, settled.breakers)):
            row = out[mechid] = {}
            for hotkey, share in shares.items():
                uid = owner if hotkey == BURN else uids.get(hotkey, owner)
                if uid is not None and share > 0:
                    row[uid] = row.get(uid, 0.0) + share
        return out

    @property
    def _reveal_s(self) -> float:
        return self.cfg["seeds"].get("reveal_s", REVEAL_S)

    async def _assess_new(self) -> None:
        done = {h for h, r in self.records.items() if r.sound or r.status != "pending"}
        subs = await self.chain.submissions(skip=done, mechid=SMITH_MECH, reveal_s=self._reveal_s)
        # Identify everything first, so a copy is recognised whatever order it is seen in.
        packages = [await asyncio.to_thread(self._guarded, self.admit, sub) for sub in subs]
        await self._parallel(self.evaluate, [(s, p) for s, p in zip(subs, packages) if p is not None])
        await self._parallel(self.recheck, [(r,) for r in self.records.values() if r.recheck])

    @staticmethod
    def _guarded(work: Callable[..., Any], item: Any) -> Any:
        """One submission that trips an error nobody foresaw stays pending. It must never stop
        the others, or the weights: anybody can put a submission on the chain."""
        try:
            return work(item)
        except OUTAGE as exc:  # our fault, not the miner's
            log.warning("no verdict on %s, retrying next step: %s", item.ep_hash[:12], exc)
        except Exception:
            log.exception("unexpected error on %s, retrying next step", item.ep_hash[:12])
        return None

    async def _parallel(self, work: Callable[..., None], jobs: list[tuple[Any, ...]]) -> None:
        slots = asyncio.Semaphore(self.concurrency)

        async def one(job: tuple[Any, ...]) -> None:
            async with slots:
                if time.monotonic() > self._deadline:
                    self.backlog += 1
                    return
                try:
                    await asyncio.to_thread(work, *job)
                    self.save()  # a restart must not cost the whole step
                except OUTAGE as exc:
                    # Our fault, not the Smith's: stay pending, and don't hold up the others.
                    log.warning("no verdict on %s, retrying next step: %s", job[0].ep_hash[:12], exc)
                except Exception:
                    log.exception("unexpected error on %s, retrying next step", job[0].ep_hash[:12])

        await asyncio.gather(*map(one, jobs))

    async def _judge_new(self) -> None:
        done = {h for h, b in self.breaks.items() if b.status != "pending"}
        for sub in await self.chain.submissions(skip=done, mechid=BREAKER_MECH, reveal_s=self._reveal_s):
            if time.monotonic() > self._deadline:
                self.backlog += 1
                continue
            await asyncio.to_thread(self._guarded, self.judge, sub)

    async def _retest_due(self) -> None:
        blocks = self.cfg["score"]["epoch_blocks"]
        self._owe_retests(await self.chain.block() // blocks)
        todo = [t for t in self.retests.values() if not t.done]
        for t in todo:
            if not t.drand_round:
                try:
                    began = await self.chain.block_time_of(t.epoch * blocks)
                except Exception as exc:  # a node that has forgotten the block must not stop the weights
                    log.warning("no time of epoch %s yet: %r", t.epoch, exc)
                    continue
                t.drand_round = drand.evaluation_round(began, self.cfg["seeds"]["delay_s"])
        await self._parallel(self.retest, [(t,) for t in todo if t.drand_round])

    async def _weights_due(self, mechid: int) -> bool:
        """Once per epoch, in its last third. Commits are encrypted until the next epoch, and the chain may
        open two of the same epoch in the wrong order: on 29 December 2026, testnet block 8769063 put
        weights from before a break over the ones that paid the Breaker."""
        last = self._last_set(mechid)
        epoch = await self.chain.epoch() if self.weights_every else None
        if epoch is None or epoch[1] - epoch[0] < SHORT_EPOCH:
            return self._basis[0] >= last + self.weights_every
        left = epoch[1] - await self.chain.block()
        return last < epoch[0] and COMMIT_MARGIN <= left <= (epoch[1] - epoch[0]) // 3

    def _last_set(self, mechid: int) -> int:
        return max((e["block"] for e in self.weight_log if e["mechid"] == mechid), default=-self.weights_every)

    async def step(self, set_weights: bool = True) -> dict[int, dict[int, float]]:
        self._deadline, self.backlog = time.monotonic() + self.step_s, 0
        await self._assess_new()
        # Novelty first, so that a claim against a copy is not paid; again afterwards,
        # because a break changes who counts as a patch.
        for judge in (True, False):
            if self._dirty:
                await asyncio.to_thread(self.rank)
            if judge:
                await self._judge_new()
        await self._retest_due()
        weights = await self.weights()
        self.save(await self.chain.block())  # the results must survive a failed weight call
        if set_weights:
            for mechid, row in weights.items():
                if row and await self._weights_due(mechid):
                    extrinsic = await self.chain.set_weights(self.wallet, mechid, row)
                    block, now = self._basis
                    self.weight_log = [*self.weight_log, {
                        "mechid": mechid, "block": block, "time": now, "extrinsic": extrinsic,
                        "row": {str(u): w for u, w in sorted(row.items())},
                    }][-MAX_WEIGHT_LOG:]
                    self.save()
        return weights

    async def run(self, interval_s: float) -> None:
        while True:
            try:
                await self.step()
            except Exception:  # keep validating through RPC hiccups; state is on disk
                log.exception("validator step failed")
            if self.backlog:
                log.info("%s items left for the next step", self.backlog)
            await asyncio.sleep(1 if self.backlog else interval_s)
