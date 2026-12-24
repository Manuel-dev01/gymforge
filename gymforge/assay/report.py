"""The published result of one assay.

Everything in a report is covered by its digest, and nothing in it depends on
when or where the assay ran: two validators (or an auditor) that evaluate the
same package at the same round must obtain the same digest.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

from gymforge.assay.types import StageResult

SCHEMA_VERSION = 1
ACCEPTED, REJECTED = "accepted", "rejected"


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


@dataclass
class AssayReport:
    gymforge_version: str
    config_version: str
    config_digest: str
    ep_name: str
    ep_version: str
    package_hash: str  # hex
    hotkey: str
    commit_block: int | None
    beacon: str  # "drand-quicknet", or a label saying the seeds are not on-chain ones
    drand_round: int
    drand_signature: str  # hex
    seed_ranges: dict[str, list[int]]  # stage -> [start index, seeds used] for derive_seeds
    runner_secure: bool
    stages: list[StageResult]
    stages_run: list[str]
    stages_not_run: list[str]
    q: float | None
    q_basis: str  # "scored", "rejected", or "placeholder: ..." when no scorer was given
    verdict: str
    reasons: list[str] = field(default_factory=list)  # "A1:probe:empty"
    schema_version: int = SCHEMA_VERSION

    @property
    def accepted(self) -> bool:
        return self.verdict == ACCEPTED

    def to_dict(self) -> dict[str, Any]:
        """The digested content, as plain JSON types."""
        return json.loads(canonical_json(asdict(self)))

    def digest(self) -> str:
        return hashlib.sha256(canonical_json(self.to_dict()).encode()).hexdigest()

    def to_json(self, indent: int | None = None) -> str:
        return json.dumps({**self.to_dict(), "digest": self.digest()}, sort_keys=True, indent=indent)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AssayReport":
        raw = dict(raw)
        claimed = raw.pop("digest", None)
        if raw.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported report schema {raw.get('schema_version')!r}")
        raw["stages"] = [StageResult(**s) for s in raw["stages"]]
        report = cls(**raw)
        if claimed is not None and claimed != report.digest():
            raise ValueError("report digest does not match its content")
        return report

    @classmethod
    def from_json(cls, text: str) -> "AssayReport":
        return cls.from_dict(json.loads(text))
