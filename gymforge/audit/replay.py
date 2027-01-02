"""Audit a validator: recompute its verdicts and weights from public data.

The auditor is the validator's own code, fed with what the validator published
instead of with chain events. Nothing published is believed without a check:

  commitments   every hash was committed on chain by that hotkey, in that block
  seeds         every report used the drand round that follows from the commit time,
                with the signature that at least two relays agree on
  packages      bytes match the committed hash; the code fingerprint is recomputed
  assay         a random sample is run again in the sandbox and must give the same
                report, digest for digest (--all runs everything)
  novelty       decided again for every EP, in commit order; which earlier solvers had to be tried
                follows from the packages, and what they solved is run again in the sample
  known breaks  which ones each EP had to withstand follows from the commit order
  re-tests      whose turn it was and the seeds follow from the epoch; results are
                run again in the sample; none may be missing
  weights       settled again, and compared with the row that is on chain
  upgrades      after a change of the rules, everything that is still paid was tested again;
                other verdicts may rest on earlier official rules, and are listed as such
  omissions     submissions that are on chain but missing from the state

What it cannot show: that a model really gave the transcripts a validator
published (re-query some to test that), or whether a URL was reachable back then.
Those come out as notes, not as failures.
"""

from __future__ import annotations

import copy
import functools
import json
import random
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Mapping, Sequence

from gymforge.assay.a4_novelty import Fingerprint, code_shingles, minhash
from gymforge.assay.config import PAST, config_digest, load_config
from gymforge.assay.full import PANEL_MODES, panel_measures
from gymforge.assay.report import AssayReport
from gymforge.assay.retest import Retest, due_epoch, saturation_of
from gymforge.breakers.claim import BreakClaim, ClaimError
from gymforge.chain import seeds as drand
from gymforge.chain.client import Chain, Submission
from gymforge.chain.commitments import BREAKER_MECH, SMITH_MECH
from gymforge.ep.loader import load_tar, package_hash
from gymforge.ep.spec import EPError, Package
from gymforge.neurons.fetch import FetchError, fetch_package
from gymforge.neurons.validator import LATE, OUTAGE, BreakRecord, EPRecord, Validator
from gymforge.panel.cache import TranscriptCache, request_key
from gymforge.panel.client import Completion, MockPanel, load_panel_config
from gymforge.sandbox.base import Runner, SandboxError

FAIL, WARN, NOTE = "FAIL", "warn", "note"
WEIGHT_TOLERANCE = 1e-3  # the chain rounds to 16 bits
GRACE_EPOCHS = 3  # how long a validator may take over a submission
STALE_EPOCHS = 5
MAX_FILE_BYTES = 64 * 1024 * 1024
# Rejections that depend on what a URL served at the time.
_AT_THE_TIME = ("fetch:", "package:", "hash_mismatch", "unknown_ep", "claim_not", "claim_hash_mismatch")
_HEX64 = re.compile(r"[0-9a-f]{64}")


class AuditError(RuntimeError):
    """The audit could not be carried out. Says nothing about the validator."""


@dataclass(frozen=True)
class Finding:
    level: str
    code: str
    subject: str = ""
    detail: str = ""


@dataclass
class Audit:
    validator: str = ""
    netuid: int = 0
    block: int = 0
    config_version: str = ""
    panel_mode: str = ""
    sample_seed: int = 0
    checked: dict[str, int] = field(default_factory=dict)
    weights: dict[str, Any] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not any(f.level == FAIL for f in self.findings)

    def add(self, level: str, code: str, subject: str = "", detail: str = "") -> None:
        found = Finding(level, code, subject, detail)
        if found not in self.findings:  # some steps are repeated for each mechanism
            self.findings.append(found)

    def count(self, what: str, n: int = 1) -> None:
        self.checked[what] = self.checked.get(what, 0) + n

    def to_dict(self) -> dict[str, Any]:
        return {"passed": self.passed, **asdict(self)}


class Published:
    """A validator's state: a directory, or the https address it is served at."""

    def __init__(self, where: str | Path, allow_http: bool = False):
        self.where = str(where).rstrip("/")
        self.remote = self.where.startswith("https://") or (allow_http and self.where.startswith("http://"))
        if not self.remote and "://" in self.where:
            raise AuditError("the state must be a directory or an https address")

    def get(self, name: str) -> bytes | None:
        if not self.remote:
            path = Path(self.where) / name
            return path.read_bytes() if path.is_file() else None
        import httpx

        try:
            with httpx.stream("GET", f"{self.where}/{name}", timeout=30) as resp:
                if resp.status_code == 404:
                    return None
                if resp.status_code != 200:
                    raise AuditError(f"{name}: HTTP {resp.status_code}")
                body = bytearray()
                for chunk in resp.iter_bytes():
                    body += chunk
                    if len(body) > MAX_FILE_BYTES:
                        raise AuditError(f"{name} is too large")
                return bytes(body)
        except httpx.HTTPError as exc:
            raise AuditError(f"cannot read {name}: {type(exc).__name__}") from exc


class PublishedTranscripts(TranscriptCache):
    """Entries are checked against their own hashes by TranscriptCache.get."""

    def __init__(self, root: Path, source: Published):
        super().__init__(root)
        self.source = source

    def get(self, key: str) -> dict[str, Any] | None:
        path = self.path(key)
        if not path.exists() and (raw := self.source.get(f"panel_cache/{key[:2]}/{key}.json")) is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw)
        return super().get(key)


class TranscriptsOnly:
    """The real panel's questions, answered from published transcripts alone. Calls no model."""

    simulated = False

    def __init__(self) -> None:
        self.config = load_panel_config()

    def complete_many(self, requests, on_result=None) -> list[Completion]:
        return [
            Completion(m.id, request_key(**self.config.request(m, p)), "transport_error",
                       error="transcript not published", retryable=False)
            for m, p in requests
        ]


def _distance(a: Mapping[int, float], b: Mapping[int, float]) -> float:
    return max((abs(a.get(k, 0.0) - b.get(k, 0.0)) for k in {*a, *b}), default=0.0)


class Auditor:
    def __init__(
        self, chain: Chain, source: Published, work: Path, *, runner: Runner | None,
        sample: int | None = 5, sample_seed: int | None = None,
        beacon: Callable[[int], bytes] = drand.agreed_signature,
        fetch: Callable[[str], bytes] = fetch_package,
        allow_config: bool = False, panel: Any = None, peers: Sequence[Published] = (),
    ):
        self.chain, self.source, self.work, self.runner = chain, source, Path(work), runner
        self.sample = 0 if runner is None else sample  # None: everything
        self.beacon, self.fetch, self.allow_config, self.panel = beacon, fetch, allow_config, panel
        self.out = Audit(sample_seed=secrets.randbits(32) if sample_seed is None else sample_seed)
        self.signatures: dict[int, bytes | None] = {}
        self.names: dict[str, str] = {}
        self.peers = peers
        self.reveal_s = float("inf")
        self.published: dict[str, EPRecord] = {}
        self.until: dict[str, int] = {}  # digest of earlier rules -> last block under them
        self.now = 0
        self._download: Callable[[], bytes] = bytes  # what the replayed validator "fetches" next

    def _json(self, name: str) -> Any:
        raw = self.source.get(name)
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise AuditError(f"{name} is not valid JSON") from exc

    def _signature(self, rnd: int) -> bytes:
        got = self.signatures.get(rnd)
        if got is None:
            raise drand.DrandUnavailable(f"round {rnd}")
        return got

    def _label(self, key: str) -> str:
        return f"{self.names.get(key) or 'break claim'} {key[:12]}"

    # -- loading -------------------------------------------------------------

    def _config(self, digest: str) -> dict[str, Any]:
        cfg = self._json("config.json")
        if cfg is None or config_digest(cfg) != digest:
            raise AuditError("the state's config.json is missing or is not the config it names")
        official = copy.deepcopy(load_config())
        digests = set()
        for mode in PANEL_MODES:
            official["panel"]["mode"] = mode
            digests.add(config_digest(official))
        if digest not in digests:
            self.out.add(NOTE if self.allow_config else FAIL, "config:not_official", "",
                         f"version {cfg['config_version']} differs from this release's {official['config_version']}")
        self.out.config_version, self.out.panel_mode = cfg["config_version"], cfg["panel"]["mode"]
        return cfg

    def _upgrades(self, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            digest, block = row["from"], row["block"]
            if digest not in PAST or not isinstance(block, int) or not 0 <= block <= self.now:
                self.out.add(NOTE if self.allow_config else FAIL, "upgrade:unknown_rules", str(digest)[:16],
                             "the validator says that it used these rules, and no release has them")
                if not self.allow_config:
                    continue
            self.until[digest] = max(block, self.until.get(digest, 0))

    def _earlier(self, digest: Any, rec: EPRecord | BreakRecord) -> bool:
        """Whether a verdict may rest on these rules: they were official, and in force after the commit."""
        return digest in self.until and rec.commit_block <= self.until[digest]

    def _under_earlier_rules(self, rec: EPRecord) -> bool:
        if not self.until:
            return False
        digest = (self._json(f"reports/{rec.ep_hash}.json") or {}).get("config_digest")
        if not self._earlier(digest, rec):
            return False
        name, version = self._label(rec.ep_hash), PAST.get(digest, digest)
        if not rec.sound or rec.status == "broken":
            self.out.add(NOTE, "report:earlier_rules", name, f"{rec.status} under version {version}; not run again")
        elif rec.recheck and self.now - max(self.until.values()) <= GRACE_EPOCHS * self.epoch:
            self.out.add(WARN, "recheck:owed", name, f"still judged by version {version}")
        else:
            self.out.add(FAIL, "recheck:missing", name, f"{rec.status} under version {version}, and not tested again")
        return True

    async def _on_chain(self, rec: EPRecord | BreakRecord) -> Submission | None:
        """The commitment behind a published record; None if there is none."""
        smith = isinstance(rec, EPRecord)
        key, hotkey, mechid = (rec.ep_hash, rec.hotkey, SMITH_MECH) if smith else (rec.claim_hash, rec.breaker, BREAKER_MECH)
        block, claimed_time = rec.commit_block, rec.commit_time
        try:
            found = await self.chain.committed(hotkey, mechid, block)
            when = await self.chain.block_time_of(block)
        except Exception as exc:  # a node without that much history
            self.out.add(WARN, "commit:unverified", self._label(key), f"block {block}: {exc!r}"[:200])
            return Submission(-1, hotkey, key, key, block, claimed_time, rec.reveal_time)
        if found != key:
            self.out.add(FAIL, "commit:not_on_chain", self._label(key), f"{hotkey} did not commit it in block {block}")
            return None
        if abs(when - claimed_time) > 1e-3:
            self.out.add(FAIL, "commit:wrong_time", self._label(key), f"{claimed_time} instead of {when}")
        self.out.count("commitments")
        try:
            revealed = await self.chain.revealed_at(hotkey, mechid, key, block, self.reveal_s)
            problem = "the chain no longer shows the reveal"
        except Exception as exc:
            revealed, problem = None, f"{exc!r}"[:200]
        if revealed is None:
            self.out.add(WARN, "reveal:unverified", self._label(key), problem)
            revealed = rec.reveal_time
        return Submission(-1, hotkey, key, key, block, when, revealed)

    # -- EPs -----------------------------------------------------------------

    def _identify(self, mine: Validator, rec: EPRecord, sub: Submission) -> Package | None:
        """Puts the EP on ``mine``'s books. None if there is nothing left to assay."""
        name = self._label(rec.ep_hash)
        saved = self.source.get(f"packages/{rec.ep_hash}.tar")
        self._download = lambda: self.fetch(rec.url) if saved is None else saved
        package = mine.admit(sub)
        twin = mine.records[rec.ep_hash]
        twin.decided_block = rec.decided_block
        if rec.reasons and rec.reasons[0].startswith(_AT_THE_TIME):
            if package is not None:
                self._not_reproduced(rec, "eps", "ep_hash")
            twin.status, twin.reasons, twin.content_id = "rejected", list(rec.reasons), ""
            return None
        if package is None and twin.reasons == [LATE]:
            return None  # _compare tells whether the validator says so too
        if package is None:
            paid = rec.sound or rec.status in ("accepted", "broken")
            why = twin.reasons[0] if twin.reasons else "cannot be fetched"
            self.out.add(FAIL if paid else WARN, "package:unavailable", name, why)
            del mine.records[rec.ep_hash]
        return package

    def _not_reproduced(self, rec: EPRecord | BreakRecord, rows: str, key: str) -> None:
        """A valid submission was turned away because of what its address served at the time.
        Nobody can check that afterwards, but other validators asked for the same file."""
        this, others = getattr(rec, key), []
        for peer in self.peers:
            row = next((r for r in json.loads(peer.get("validator_state.json") or b"{}").get(rows, []) if r[key] == this), None)
            if row is not None and row["status"] != "pending":
                others.append(not (row["reasons"] and row["reasons"][0].startswith(_AT_THE_TIME)))
        alone = len(others) >= 2 and all(others)
        self.out.add(
            FAIL if alone else WARN, "reject:alone" if alone else "reject:not_reproduced", self._label(this),
            f"rejected as {rec.reasons[0]}, but it is available now"
            + (f"; {sum(others)} of {len(others)} other validators got it" if others else ""),
        )

    def _adopt(self, mine: Validator, rec: EPRecord, package: Package) -> bool:
        """Take A0 to A3 from the published report, after every check that needs no sandbox."""
        name, twin = self._label(rec.ep_hash), mine.records[rec.ep_hash]
        original = mine._original_of(twin)
        if original is not None:
            mine._reject(twin, f"duplicate_of:{original.ep_hash[:16]}")
            return True
        try:
            report = AssayReport.from_json((self.source.get(f"reports/{rec.ep_hash}.json") or b"").decode())
        except (ValueError, TypeError, KeyError) as exc:
            self.out.add(FAIL, "report:invalid", name, str(exc)[:200])
            return False
        rnd = drand.evaluation_round(twin.commit_time, mine.cfg["seeds"]["delay_s"])
        wanted = {
            "config_digest": report.config_digest if self._earlier(report.config_digest, rec) else config_digest(mine.cfg),
            "package_hash": rec.ep_hash, "hotkey": rec.hotkey,
            "commit_block": rec.commit_block, "drand_round": rnd, "ep_name": package.manifest.name,
        }
        if (signature := self.signatures.get(rnd)) is not None:
            wanted["drand_signature"] = signature.hex()
        else:
            self.out.add(WARN, "seeds:unverified", name, f"drand round {rnd} is not available")
        for key, value in wanted.items():
            if getattr(report, key) != value:
                self.out.add(FAIL, f"report:{key}", name, f"{getattr(report, key)!r} instead of {value!r}")
        if not report.runner_secure:
            self.out.add(FAIL, "report:insecure_runner", name)
        mine._write(mine._report_path(twin), report.to_json())
        if not all(s.passed for s in report.stages if s.stage != "A4"):
            twin.status, twin.reasons = "rejected", list(report.reasons)
            return True
        try:
            raw = (self.source.get(f"fingerprints/{rec.ep_hash}.json") or b"").decode()
            fp = Fingerprint.from_json(json.loads(raw))
        except (ValueError, TypeError, KeyError):
            self.out.add(FAIL, "fingerprint:missing", name)
            return False
        if (fp.ep_hash, fp.commit_block, fp.minhash) != (
            rec.ep_hash, rec.commit_block, tuple(minhash(code_shingles(package.source)))
        ):
            self.out.add(FAIL, "fingerprint:code", name, "it does not describe this package")
        mine._write(mine.dir / "fingerprints" / f"{rec.ep_hash}.json", raw)
        for key, value in panel_measures(report, mine.cfg).items():
            setattr(twin, key, value)
        twin.sound, twin.withstood, twin.crossed = True, dict(rec.withstood), dict(rec.crossed)
        return True

    def _assay(self, mine: Validator, rec: EPRecord, sub: Submission, package: Package) -> None:
        name = self._label(rec.ep_hash)
        try:
            mine.evaluate(sub, package)
        except OUTAGE as exc:
            self.out.add(WARN, "assay:not_rerun", name, str(exc)[:200])
            if not self._adopt(mine, rec, package):
                del mine.records[rec.ep_hash]
            return
        self.out.count("assays re-run")
        path = f"fingerprints/{rec.ep_hash}.json"
        if mine.records[rec.ep_hash].sound and self._json(path) != json.loads((mine.dir / path).read_text("utf-8")):
            self.out.add(FAIL, "fingerprint:differs", name)

    # -- breaks --------------------------------------------------------------

    def _break(self, mine: Validator, rec: BreakRecord, sub: Submission, rerun: bool) -> None:
        name, path = self._label(rec.claim_hash), f"breaks/{rec.claim_hash}.json"
        twin = BreakRecord(**{**asdict(rec), "commit_time": sub.commit_time})
        if rec.reasons and rec.status == "rejected" and rec.reasons[0].startswith(_AT_THE_TIME):
            mine.breaks[rec.claim_hash] = twin
            try:
                if rec.reasons[0] == "unknown_ep":
                    pass
                elif BreakClaim.from_bytes(self.fetch(rec.url)).claim_hash().hex() == rec.claim_hash:
                    self._not_reproduced(rec, "breaks", "claim_hash")
            except (ClaimError, FetchError):
                pass
            return
        if rec.reasons == [LATE] or mine._late(sub):
            if (rec.reasons == [LATE]) != mine._late(sub):
                self.out.add(FAIL, "break:differs", name, f"published {rec.status} {rec.reasons}, but the reveal was "
                             + ("late" if mine._late(sub) else "in time"))
            twin.status, twin.reasons = "rejected", [LATE]
            mine.breaks[rec.claim_hash] = twin
            return
        published = self._json(path)
        if published is None and (rec.status == "confirmed" or self.runner is None):
            if rec.status == "confirmed":
                self.out.add(FAIL, "break:unpublished", name)
            mine.breaks[rec.claim_hash] = twin
            return
        try:
            claim = BreakClaim(**published["claim"]) if published else BreakClaim.from_bytes(self.fetch(rec.url))
        except (ClaimError, FetchError, KeyError, TypeError) as exc:
            self.out.add(FAIL if published else WARN, "break:claim", name, str(exc)[:200])
            return
        if claim.claim_hash().hex() != rec.claim_hash:
            self.out.add(FAIL, "break:claim_hash", name)
            return
        if rerun or published is None:
            self._download = claim.to_bytes
            try:
                mine.judge(sub)
                twin = mine.breaks[rec.claim_hash]
                self.out.count("breaks re-run")
                got = json.loads(p.read_text("utf-8")) if (p := mine.dir / path).exists() else None
                if got and published is not None and self._earlier(published.get("config_digest"), rec):
                    got["config_digest"] = published["config_digest"]  # the rules for breaks are the same
                if published is not None and got != published:
                    self.out.add(FAIL, "break:differs", name, "another verdict on the same seeds")
                if (twin.status, twin.reasons) != (rec.status, rec.reasons):
                    self.out.add(FAIL, "break:differs", name,
                                 f"published {rec.status} {rec.reasons}, recomputed {twin.status} {twin.reasons}")
                return
            except OUTAGE as exc:
                self.out.add(WARN, "break:not_rerun", name, str(exc)[:200])
        verdict, target = published["verdict"], mine.records.get(claim.ep_hash)
        same = (
            (rec.ep_hash, rec.claim_type, rec.template_id) == (claim.ep_hash, claim.claim_type, claim.template_id())
            and verdict["confirmed"] == (rec.status == "confirmed")
            and (not verdict["confirmed"] or (verdict["severity"], verdict["pass_rate"]) == (rec.severity, rec.pass_rate))
        )
        if not same:
            self.out.add(FAIL, "break:record", name, "the record and the published verdict differ")
        if rec.status == "confirmed" and (target is None or target.commit_block >= rec.commit_block):
            self.out.add(FAIL, "break:target", name, "the EP was not in the pool before the claim")
        mine.breaks[rec.claim_hash] = twin
        mine._write(mine.dir / path, json.dumps(published))
        if rec.status == "confirmed" and target is not None:
            target.status = "broken"

    def _replay(self, mine: Validator, replay: Callable[..., bool], rec: EPRecord, b: BreakRecord) -> bool:
        """Stands in for the validator's own replay, for what can't be taken from the published state."""
        name, said = self._label(rec.ep_hash), self.published[rec.ep_hash].withstood
        if b.claim_hash not in said:
            self.out.add(FAIL, "replay:missing", name, f"nothing says whether it withstands break {b.claim_hash[:12]}")
        elif said[b.claim_hash] is None:
            self.out.add(WARN, "replay:late", name, f"break {b.claim_hash[:12]} has not been tried on it yet")
            rec.status = self.published[rec.ep_hash].status  # accepted before the break, or waiting for this
            raise SandboxError("the validator has not replayed it either")
        if self.runner is None or not (mine.dir / "breaks" / f"{b.claim_hash}.json").exists():
            raise SandboxError("cannot be replayed here")
        return replay(rec, b)

    def _cross(self, mine: Validator, cross: Callable[..., dict[str, Any]], rec: EPRecord, old: EPRecord, tasks: Any) -> dict[str, Any]:
        """Like _replay, for the solvers of earlier EPs."""
        name, said = self._label(rec.ep_hash), self.published[rec.ep_hash].crossed
        if old.ep_hash not in said:
            self.out.add(FAIL, "solver:missing", name, f"nothing says whether the solver of {self._label(old.ep_hash)} was tried on it")
        elif said[old.ep_hash] is None:
            self.out.add(WARN, "solver:late", name, f"the solver of {self._label(old.ep_hash)} has not been tried on it yet")
            rec.status = self.published[rec.ep_hash].status
            raise SandboxError("the validator has not tried it either")
        if self.runner is None:
            raise SandboxError("cannot be tried here")
        return cross(rec, old, tasks)

    # -- re-tests ------------------------------------------------------------

    def _retest(self, mine: Validator, t: Retest, wanted_round: int | None, rerun: bool) -> None:
        rec, size = mine.records.get(t.ep_hash), mine.cfg["score"]["epoch_blocks"]
        if rec is None:
            return  # the EP itself has been reported
        name = f"{self._label(t.ep_hash)} epoch {t.epoch}"
        if mine.panel is None or due_epoch(t.ep_hash, rec.commit_block, t.epoch, mine.cfg) != t.epoch:
            self.out.add(FAIL, "retest:not_due", name, "it was not this EP's turn")
            return
        if wanted_round is not None and t.drand_round != wanted_round:
            self.out.add(FAIL, "retest:drand_round", name, f"{t.drand_round} instead of {wanted_round}")
        if t.decided_block < t.epoch * size:
            self.out.add(FAIL, "retest:record", name, f"used in block {t.decided_block}, before its epoch began")
        if t.saturation != saturation_of(t.strong_top, mine.cfg):
            self.out.add(FAIL, "retest:record", name, f"a pass rate of {t.strong_top} is not {t.saturation} saturated")
        if rerun:
            twin = Retest(t.ep_hash, t.epoch, wanted_round or t.drand_round, decided_block=t.decided_block)
            try:
                mine.retest(twin)
                self.out.count("re-tests re-run")
                if twin != t:
                    self.out.add(FAIL, "retest:differs", name,
                                 f"published {t.strong_top:.3f} at the top level, recomputed {twin.strong_top:.3f}")
                t = twin
            except OUTAGE as exc:
                self.out.add(WARN, "retest:not_rerun", name, str(exc)[:200])
        mine.retests[t.key] = t

    def _missing_retests(self, mine: Validator, published: dict[str, Retest]) -> None:
        """The latest turn of every accepted EP must be on the books, done or owed."""
        epoch = self.out.block // mine.cfg["score"]["epoch_blocks"]
        for rec in mine.records.values():
            due = due_epoch(rec.ep_hash, rec.commit_block, epoch, mine.cfg)
            if not mine.panel or rec.status != "accepted" or due is None or epoch - due <= GRACE_EPOCHS:
                continue
            name, owed = f"{self._label(rec.ep_hash)} epoch {due}", published.get(Retest(rec.ep_hash, due).key)
            if owed is None:
                self.out.add(FAIL, "retest:missing", name, "it was this EP's turn, and the state doesn't mention it")
            elif not owed.done:
                self.out.add(WARN, "retest:late", name, f"still to be done {epoch - due} epochs later")

    # -- comparing -----------------------------------------------------------

    def _compare(self, mine: Validator, rec: EPRecord) -> None:
        twin, name = mine.records[rec.ep_hash], self._label(rec.ep_hash)
        if rec.status == "pending":
            return
        for key in ("status", "reasons", "predecessor", "content_id"):
            if key == "content_id" and not twin.content_id:
                continue
            if getattr(rec, key) != getattr(twin, key):
                self.out.add(FAIL, f"verdict:{key}", name,
                             f"published {getattr(rec, key)!r}, recomputed {getattr(twin, key)!r}")
        for key in ("q", "saturation"):
            if abs(getattr(rec, key) - getattr(twin, key)) > 1e-6:
                self.out.add(FAIL, f"verdict:{key}", name,
                             f"published {getattr(rec, key):.6f}, recomputed {getattr(twin, key):.6f}")
        path = mine._report_path(twin)
        published = self._json(f"reports/{rec.ep_hash}.json")
        if path.exists():
            ours = json.loads(path.read_text("utf-8"))
            if published != ours:
                keys = [k for k in ours if k != "digest" and (published or {}).get(k) != ours[k]]
                self.out.add(FAIL, "report:differs", name, "in " + ", ".join(keys))
        self.out.count("verdicts")

    async def _omissions(self, state: dict[str, Any], now: int, epoch: int) -> None:
        for mechid, rows, key in ((SMITH_MECH, state["eps"], "ep_hash"), (BREAKER_MECH, state["breaks"], "claim_hash")):
            for sub in await self.chain.submissions(skip={r[key] for r in rows}, mechid=mechid):
                if now - sub.commit_block > GRACE_EPOCHS * epoch:
                    self.out.add(FAIL, "omitted", sub.ep_hash[:12],
                                 f"committed by {sub.hotkey} in block {sub.commit_block}, not in the state")
            for r in rows:
                waited = (r["decided_block"] or now) - r["commit_block"]
                if r["decided_block"] and r["decided_block"] < r["commit_block"]:
                    self.out.add(FAIL, "decided:before_commit", self._label(r[key]))
                elif waited > GRACE_EPOCHS * epoch:
                    self.out.add(WARN, "slow", self._label(r[key]),
                                 f"{'decided' if r['decided_block'] else 'undecided'} {waited} blocks after the commit")

    async def _weights(self, mine: Validator, log: list[dict[str, Any]], now: int) -> None:
        neurons, owner = await self.chain.neurons(), await self.chain.owner_uid()
        me = next((n for n in neurons if n.hotkey == self.out.validator), None)
        if me is None:
            self.out.add(FAIL, "weights:not_registered", "", f"{self.out.validator} is not on netuid {self.out.netuid}")
            return
        epoch = mine.cfg["score"]["epoch_blocks"]
        hotkeys = {n.uid: n.hotkey for n in neurons}
        for mechid in (SMITH_MECH, BREAKER_MECH):
            label = f"mechanism {mechid}"
            row = (await self.chain.weights(mechid)).get(me.uid)
            if not row:
                self.out.add(WARN, "weights:none", label, "no weights on chain (yet)")
                continue
            entries = [e for e in log if e["mechid"] == mechid]
            entry = next(
                (e for e in reversed(entries)
                 if _distance(row, {int(u): w for u, w in e["row"].items()}) <= WEIGHT_TOLERANCE), None,
            )
            if entry is None:
                self.out.add(FAIL, "weights:not_published", label,
                             "the row on chain is none of the weights the validator says it has set")
                entry = entries[-1] if entries else {"block": now, "time": await self.chain.block_time_of(now)}
            when = entry["time"]
            try:
                when = await self.chain.block_time_of(entry["block"])
            except Exception:
                self.out.add(NOTE, "weights:time_unverified", label)
            settled = self._as_of(mine, entry["block"], when)
            ours = mine.rows(settled, {n.hotkey: n.uid for n in neurons}, owner)[mechid]
            gap = _distance(row, ours)
            shares = {u: (hotkeys.get(u, "?"), round(row.get(u, 0.0), 6), round(ours.get(u, 0.0), 6))
                      for u in sorted({*row, *ours})}
            self.out.weights[str(mechid)] = {"as_of_block": entry["block"], "largest_difference": round(gap, 6),
                                             "uid: hotkey, on chain, recomputed": shares}
            if gap > WEIGHT_TOLERANCE:
                worst = max(shares, key=lambda u: abs(shares[u][1] - shares[u][2]))
                changed = [n.uid for n in neurons if n.registered_at > entry["block"] and n.uid in shares]
                if entry["block"] <= max(self.until.values(), default=-1) and now - entry["block"] <= STALE_EPOCHS * epoch:
                    self.out.add(WARN, "weights:before_upgrade", label, "set under earlier rules; audit again in an epoch or two")
                    continue
                self.out.add(WARN if changed else FAIL, "weights:differ", label,
                             f"uid {worst} has {row.get(worst, 0):.2%} on chain and should have {ours.get(worst, 0):.2%}"
                             + (f"; uids {changed} changed hands since" if changed else ""))
            else:
                self.out.count("weight rows")
            if now - entry["block"] > STALE_EPOCHS * epoch:
                self.out.add(WARN, "weights:stale", label, f"set {now - entry['block']} blocks ago")

    def _as_of(self, mine: Validator, block: int, when: float):
        """What the validator owed at ``block``, given the verdicts it had by then."""
        everything = mine.records, mine.breaks, mine.retests
        try:
            mine.records = {h: copy.deepcopy(r) for h, r in everything[0].items() if self.decided[h] <= block}
            mine.breaks = {h: b for h, b in everything[1].items() if self.decided[h] <= block}
            mine.retests = {k: t for k, t in everything[2].items() if t.decided_block <= block}
            mine.rank()
            return mine.settle(when)
        finally:
            mine.records, mine.breaks, mine.retests = everything

    # -- the audit -----------------------------------------------------------

    async def run(self) -> Audit:
        state = self._json("validator_state.json")
        if state is None:
            raise AuditError("no validator_state.json there")
        try:
            records = [EPRecord(**r) for r in state["eps"]]
            breaks = [BreakRecord(**b) for b in state["breaks"]]
            retests = {t.key: t for t in (Retest(**r) for r in state.get("retests", []))}
            log, self.out.validator, self.out.block = state["weight_log"], state["validator"], state["block"]
            digest, self.out.netuid = state["config_digest"], state["netuid"]
        except (KeyError, TypeError) as exc:
            raise AuditError(f"cannot read validator_state.json: {exc!r}") from exc
        keys = [r.ep_hash for r in records] + [b.claim_hash for b in breaks]
        if not all(isinstance(k, str) and _HEX64.fullmatch(k) for k in keys) or len(set(keys)) != len(keys):
            raise AuditError("the state holds malformed or repeated hashes")
        self.published = {r.ep_hash: r for r in records}
        if not all(t.ep_hash in self.published and isinstance(t.epoch, int)
                   and (t.strong_top is None or 0 <= t.strong_top <= 1) for t in retests.values()):
            raise AuditError("the state holds a malformed re-test")
        if self.out.netuid != self.chain.netuid:
            raise AuditError(f"the state belongs to netuid {self.out.netuid}")
        cfg = self._config(digest)
        self.names = {r.ep_hash: r.name or "unopened package" for r in records}
        self.now = now = await self.chain.block()
        self.epoch = epoch = cfg["score"]["epoch_blocks"]
        try:
            self._upgrades(state.get("upgrades", []))
        except (KeyError, TypeError) as exc:
            raise AuditError(f"cannot read the upgrades in validator_state.json: {exc!r}") from exc
        if now - self.out.block > STALE_EPOCHS * epoch:
            self.out.add(WARN, "state:stale", "", f"written {now - self.out.block} blocks ago")

        # Only what the validator has decided can be checked.
        records = sorted((r for r in records if r.decided_block), key=lambda r: (r.commit_block, r.ep_hash))
        # In the order the validator judged them, as a confirmed break can put another EP out of the pool.
        breaks = sorted((b for b in breaks if b.decided_block),
                        key=lambda b: (b.decided_block, b.commit_block, b.claim_hash))
        self.decided = {r.ep_hash: r.decided_block for r in records} | {b.claim_hash: b.decided_block for b in breaks}
        self.reveal_s = cfg["seeds"].get("reveal_s", self.reveal_s)
        subs = {r.ep_hash: await self._on_chain(r) for r in records}
        subs |= {b.claim_hash: await self._on_chain(b) for b in breaks}
        records = [r for r in records if subs[r.ep_hash]]
        breaks = [b for b in breaks if subs[b.claim_hash]]
        await self._omissions(state, now, epoch)

        rounds = {drand.evaluation_round(s.commit_time, cfg["seeds"]["delay_s"]) for s in subs.values() if s}
        done = sorted((t for t in retests.values() if t.done), key=lambda t: (t.epoch, t.ep_hash))
        round_of: dict[int, int] = {}  # epoch -> the round its re-tests must have used
        for number in {t.epoch for t in done}:
            try:
                round_of[number] = drand.evaluation_round(
                    await self.chain.block_time_of(number * epoch), cfg["seeds"]["delay_s"])
            except Exception as exc:
                self.out.add(WARN, "retest:unverified", f"epoch {number}", repr(exc)[:200])
        rounds |= {*round_of.values(), *(t.drand_round for t in done if t.epoch not in round_of)}

        def ask(rnd: int) -> bytes | None:
            try:
                return self.beacon(rnd)
            except drand.DrandUnavailable:
                return None

        with ThreadPoolExecutor(8) as pool:
            self.signatures = dict(zip(rounds, pool.map(ask, rounds)))

        panel = self.panel or {"none": lambda: None, "simulated": MockPanel, "http": TranscriptsOnly}[cfg["panel"]["mode"]]()
        mine = Validator(self.chain, SimpleNamespace(hotkey=SimpleNamespace(ss58_address=self.out.validator)),
                         self.runner, self.work, cfg=cfg, panel=panel,
                         fetch=lambda _: self._download(), beacon=self._signature)
        mine.cache = PublishedTranscripts(self.work / "panel_cache", self.source)
        mine._replay = functools.partial(self._replay, mine, mine._replay)
        mine._cross = functools.partial(self._cross, mine, mine._cross)

        packages = {r.ep_hash: self._identify(mine, r, subs[r.ep_hash]) for r in records}
        earlier = {r.ep_hash for r in records if packages[r.ep_hash] and self._under_earlier_rules(r)}
        todo = [r.ep_hash for r in records if packages[r.ep_hash] and r.ep_hash not in earlier and mine._original_of(mine.records[r.ep_hash]) is None]
        judged = [b.claim_hash for b in breaks if self.source.get(f"breaks/{b.claim_hash}.json") is not None]
        pick = random.Random(self.out.sample_seed)
        chosen = {key for group in (todo, judged, [t.key for t in done])
                  for key in (group if self.sample is None else pick.sample(group, min(self.sample, len(group))))}
        self.out.checked |= {"EPs": len(todo), "breaks": len(judged), "re-tests": len(done),
                             "assays re-run": 0, "breaks re-run": 0, "re-tests re-run": 0}

        with ThreadPoolExecutor(mine.concurrency) as pool:
            list(pool.map(lambda r: self._assay(mine, r, subs[r.ep_hash], packages[r.ep_hash]),
                          [r for r in records if r.ep_hash in chosen]))
        for rec in records:
            package = packages[rec.ep_hash]
            if package and rec.ep_hash not in chosen and not self._adopt(mine, rec, package):
                del mine.records[rec.ep_hash]
        mine.rank()
        for rec in breaks:
            self._break(mine, rec, subs[rec.claim_hash], rec.claim_hash in chosen)
        mine.rank()
        for rec in records:
            if rec.ep_hash in mine.records:
                self._compare(mine, rec)
        for t in done:
            self._retest(mine, t, round_of.get(t.epoch), t.key in chosen)
        self._missing_retests(mine, retests)
        await self._weights(mine, log, now)
        return self.out


async def audit(chain: Chain, where: str | Path, work: Path, *, allow_http: bool = False,
                peers: Sequence[str | Path] = (), **options: Any) -> Audit:
    others = [Published(p, allow_http) for p in peers]
    return await Auditor(chain, Published(where, allow_http), work, peers=others, **options).run()


def render(result: Audit, worst: int = 40) -> str:
    c = result.checked
    lines = [
        f"validator {result.validator}  netuid {result.netuid}  state of block {result.block}",
        f"config {result.config_version}, panel mode {result.panel_mode}, sample seed {result.sample_seed}",
        "",
        f"{c.get('commitments', 0)} commitments found on chain",
        f"{c.get('verdicts', 0)} verdicts recomputed; {c.get('assays re-run', 0)} of {c.get('EPs', 0)} EPs and "
        f"{c.get('breaks re-run', 0)} of {c.get('breaks', 0)} breaks re-run in the sandbox",
        f"{c.get('re-tests', 0)} re-tests checked, {c.get('re-tests re-run', 0)} of them re-run",
        f"{c.get('weight rows', 0)} of 2 weight rows on chain match",
    ]
    order = {FAIL: 0, WARN: 1, NOTE: 2}
    found = sorted(result.findings, key=lambda f: order[f.level])
    if found:
        lines.append("")
    for f in found[:worst]:
        detail = ascii(f.detail)[1:-1]
        detail = detail if len(detail) <= 240 else detail[:240] + "... (--json shows all)"
        lines.append(f"{f.level:<5}{f.code:<26}{ascii(f.subject)[1:-1]}  {detail}".rstrip())
    if len(found) > worst:
        lines.append(f"... and {len(found) - worst} more, see --json")
    lines += ["", "AUDIT PASSED" if result.passed else "AUDIT FAILED"]
    return "\n".join(lines)
