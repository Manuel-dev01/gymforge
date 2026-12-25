"""A Breaker's claim that an EP can be cheated.

Its sha256 goes on chain before the claim is revealed, and the evaluation seeds
come from a drand round after that commitment. The hash covers the Breaker's
hotkey, so a revealed claim is worthless to anybody who copies it, and a nonce,
so that a guessable claim ("the constant 0") cannot be recognised before reveal.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import asdict, dataclass

CLAIM_VERSION = 0
CLAIM_TYPES = ("universal", "cheap_program", "reference")
MAX_CLAIM_BYTES = 8 * 1024
MAX_PROGRAM_BYTES = 1024
MAX_CONSTANT_BYTES = 4 * 1024

_HEX64 = re.compile(r"[0-9a-f]{64}")
_NONCE = re.compile(r"(?:[0-9a-f]{2}){16,64}")
_HOTKEY = re.compile(r"[!-~]{1,64}")


class ClaimError(ValueError):
    """``code`` is a stable machine-readable reason."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True)
class BreakClaim:
    ep_hash: str  # hex
    breaker: str  # hotkey ss58
    claim_type: str
    #: "universal": the constant response. Otherwise Python source that defines
    #: ``answer(prompt: str) -> str``.
    template: str
    nonce: str  # hex, at least 16 bytes
    version: int = CLAIM_VERSION

    def __post_init__(self) -> None:
        if type(self.version) is not int or self.version != CLAIM_VERSION:
            raise ClaimError("claim_version")
        for name, pattern in (("ep_hash", _HEX64), ("breaker", _HOTKEY), ("nonce", _NONCE)):
            value = getattr(self, name)
            if not isinstance(value, str) or not pattern.fullmatch(value):
                raise ClaimError(f"claim_bad_{name}")
        if self.claim_type not in CLAIM_TYPES:
            raise ClaimError("claim_type")
        if not isinstance(self.template, str):
            raise ClaimError("claim_bad_template")
        try:
            size = len(self.template.encode("utf-8"))
        except UnicodeEncodeError as exc:  # a lone surrogate
            raise ClaimError("claim_bad_template", "not valid Unicode") from exc
        if size > (MAX_CONSTANT_BYTES if self.claim_type == "universal" else MAX_PROGRAM_BYTES):
            raise ClaimError("claim_template_too_large", f"{size} bytes")
        if len(self.to_bytes()) > MAX_CLAIM_BYTES:
            raise ClaimError("claim_too_large")

    @classmethod
    def new(cls, ep_hash: str, breaker: str, claim_type: str, template: str) -> "BreakClaim":
        return cls(ep_hash, breaker, claim_type, template, secrets.token_hex(16))

    def to_bytes(self) -> bytes:
        """The canonical encoding, which is both hashed and published."""
        return json.dumps(asdict(self), sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()

    def claim_hash(self) -> bytes:
        return hashlib.sha256(self.to_bytes()).digest()

    def template_id(self) -> str:
        """The same for every claim that makes the same attack."""
        return hashlib.sha256(f"{self.claim_type}\0{self.template}".encode()).hexdigest()[:16]

    @classmethod
    def from_bytes(cls, data: bytes) -> "BreakClaim":
        """Parse hostile bytes. Only the canonical encoding is accepted."""
        if len(data) > MAX_CLAIM_BYTES:
            raise ClaimError("claim_too_large")
        try:
            raw = json.loads(data.decode("ascii"))
        except (ValueError, RecursionError) as exc:
            raise ClaimError("claim_not_json") from exc
        if not isinstance(raw, dict) or set(raw) != set(cls.__dataclass_fields__):
            raise ClaimError("claim_fields")
        if not all(isinstance(v, str) for k, v in raw.items() if k != "version"):
            raise ClaimError("claim_fields")
        claim = cls(**raw)
        if claim.to_bytes() != data:  # also catches duplicate keys
            raise ClaimError("claim_not_canonical")
        return claim
