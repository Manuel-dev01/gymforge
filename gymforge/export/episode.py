"""One task, one answer, one score: what every export of an EP needs."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

from gymforge.ep.loader import canonical_tar, load_dir, load_tar
from gymforge.ep.spec import Op, OpResult, Package, generate_op, solve_op, verify_op
from gymforge.sandbox.base import Runner


class EpisodeError(RuntimeError):
    """The package or the sandbox failed; the model is not to blame."""


def load_package(path: str | Path) -> Package:
    """From a directory, or from a tar as Smiths and validators publish it."""
    path = Path(path)
    return load_dir(path) if path.is_dir() else load_tar(path.read_bytes())


def content_id(package: Package) -> str:
    return hashlib.sha256(canonical_tar(package)).hexdigest()


def export_runner() -> Runner:
    """Docker, unless GF_RUNNER=process says that this process is already in a container
    made for the purpose, as in the image that `gymforge export openenv` writes."""
    from gymforge.sandbox.runner import SubprocessRunner, get_runner

    return SubprocessRunner() if os.environ.get("GF_RUNNER") == "process" else get_runner()


class Episodes:
    def __init__(self, package: Package, runner: Runner):
        self.package, self.runner = package, runner

    def run(self, ops: list[Op]) -> list[OpResult]:
        return self.runner.run(self.package, ops)

    def _one(self, op: Op) -> Any:
        result = self.run([op])[0]
        if not result.ok:
            raise EpisodeError(f"{op.kind} failed: {result.error} {result.detail}".strip())
        return result.value

    def task(self, seed: int, level: int) -> dict[str, Any]:
        """{"prompt": str, "meta": dict}. Only the prompt may be shown to a model."""
        if not 0 <= level < self.package.manifest.levels:
            raise ValueError(f"level must be 0..{self.package.manifest.levels - 1}")
        return self._one(generate_op(seed, level))

    def score(self, task: dict[str, Any], response: str) -> float:
        """A verifier that crashes or hangs on an answer gives 0, as it does in the Assay."""
        result = self.run([verify_op(task, response)])[0]
        return float(result.value) if result.ok else 0.0

    def reference(self, task: dict[str, Any]) -> str:
        return self._one(solve_op(task))
