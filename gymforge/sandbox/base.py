"""The interface between validator logic and whatever executes EP code."""

from __future__ import annotations

from typing import Protocol, Sequence

from gymforge.ep.spec import Op, OpResult, Package


class SandboxError(RuntimeError):
    """The sandbox itself failed (no daemon, missing image). Never the EP's fault."""


class Runner(Protocol):
    #: True only for runners a real validator may use.
    secure: bool

    def run(self, package: Package, ops: Sequence[Op]) -> list[OpResult]:
        """Run ops in order and return one result per op, same order.

        Every call starts from a fresh sandbox, and within a call each op kind
        runs in its own fresh process, so verify() can never observe state left
        behind by solve() or generate(). A failing op never aborts the others.
        Raises SandboxError only for infrastructure faults.
        """
        ...
