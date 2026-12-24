"""Result types shared by every Assay stage."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class TaskSample:
    """A generated task with its provenance. ``reference`` is solve()'s answer."""

    seed: int
    level: int
    task: dict[str, Any]
    reference: str | None = None


@dataclass
class StageResult:
    """``reasons`` are stable codes such as "probe:empty"; empty when passed.

    ``data`` must be JSON-serialisable and reproducible: no wall-clock times.
    """

    stage: str  # "A0".."A4"
    passed: bool
    reasons: list[str] = field(default_factory=list)
    data: dict[str, Any] = field(default_factory=dict)
