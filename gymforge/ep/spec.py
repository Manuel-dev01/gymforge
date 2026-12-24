"""Environment Package (EP) v0: the types every other module shares.

An EP is a directory holding exactly ``gymforge.toml`` and ``env.py``.
``env.py`` defines generate(seed, level), verify(task, response), solve(task).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

EP_VERSION = 0
PACKAGE_FILES = ("env.py", "gymforge.toml")
ANSWER_MODES = ("unique", "verifier")

MAX_PACKAGE_BYTES = 200 * 1024
MAX_PROMPT_CHARS = 16_000
MIN_LEVELS, MAX_LEVELS = 2, 12

GENERATE_TIMEOUT_S = 1.0
VERIFY_TIMEOUT_S = 2.0
SOLVE_TIMEOUT_S = 10.0
SANDBOX_MEMORY_MB = 512

OP_TIMEOUT_S = {
    "generate": GENERATE_TIMEOUT_S,
    "verify": VERIFY_TIMEOUT_S,
    "solve": SOLVE_TIMEOUT_S,
}

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_TAG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


class EPError(ValueError):
    """The package is malformed. ``code`` is a stable machine-readable reason."""

    def __init__(self, code: str, detail: str = ""):
        self.code, self.detail = code, detail
        super().__init__(f"{code}: {detail}" if detail else code)


@dataclass(frozen=True)
class Manifest:
    name: str
    version: str
    skill_tags: tuple[str, ...]
    answer_mode: str
    levels: int
    license: str
    description: str

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Manifest":
        known = set(cls.__dataclass_fields__)
        missing, extra = known - set(raw), set(raw) - known
        if missing:
            raise EPError("manifest_missing_field", ", ".join(sorted(missing)))
        if extra:
            raise EPError("manifest_unknown_field", ", ".join(sorted(extra)))
        for key in ("name", "version", "answer_mode", "license", "description"):
            if not isinstance(raw[key], str) or not raw[key].strip():
                raise EPError("manifest_bad_field", f"{key} must be a non-empty string")
        tags = raw["skill_tags"]
        if (
            not isinstance(tags, (list, tuple))
            or not 1 <= len(tags) <= 8
            or not all(isinstance(t, str) and _TAG_RE.match(t) for t in tags)
        ):
            raise EPError("manifest_bad_field", "skill_tags must be 1-8 lowercase slugs")
        levels = raw["levels"]
        if type(levels) is not int or not MIN_LEVELS <= levels <= MAX_LEVELS:
            raise EPError("manifest_bad_field", f"levels must be {MIN_LEVELS}..{MAX_LEVELS}")
        if not _NAME_RE.match(raw["name"]):
            raise EPError("manifest_bad_field", "name must be a lowercase slug")
        if not _VERSION_RE.match(raw["version"]):
            raise EPError("manifest_bad_field", "version must be MAJOR.MINOR.PATCH")
        if raw["answer_mode"] not in ANSWER_MODES:
            raise EPError("manifest_bad_field", f"answer_mode must be one of {ANSWER_MODES}")
        return cls(**{**raw, "skill_tags": tuple(tags)})


@dataclass(frozen=True)
class Package:
    """A loaded, not-yet-trusted package. ``files`` maps name -> exact bytes."""

    manifest: Manifest
    files: Mapping[str, bytes] = field(repr=False)

    @property
    def source(self) -> str:
        return self.files["env.py"].decode("utf-8")


@dataclass(frozen=True)
class Op:
    """One sandboxed call. Build with the helpers below."""

    kind: str  # "generate" | "verify" | "solve"
    args: Mapping[str, Any]


def generate_op(seed: int, level: int) -> Op:
    return Op("generate", {"seed": seed, "level": level})


def verify_op(task: Mapping[str, Any], response: str) -> Op:
    return Op("verify", {"task": task, "response": response})


def solve_op(task: Mapping[str, Any]) -> Op:
    return Op("solve", {"task": task})


@dataclass(frozen=True)
class OpResult:
    """Outcome of one Op.

    ``value`` is a schema-checked JSON value when ok: a dict with str "prompt"
    and dict "meta" for generate, a finite float in [0, 1] for verify, a str for
    solve. Otherwise ``error`` is one of: "timeout", "exception", "bad_output",
    "memory", "crash", "load_error"; ``detail`` is a short human string.
    """

    ok: bool
    value: Any = None
    error: str | None = None
    detail: str = ""
    ms: float = 0.0
