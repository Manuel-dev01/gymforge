"""A time budget over all sandbox calls of one job.

One call has its own limit, but a job makes many calls, and a package that is just
slow enough to be legal could keep a validator busy for the better part of an hour.
What counts is the time the harness measured for each op, so neither the start of a
container nor other jobs on the machine use up a package's budget.
"""

from __future__ import annotations

import copy
from typing import Any, Mapping, Sequence

from gymforge.ep.spec import Op, OpResult, Package
from gymforge.sandbox.base import Runner


class Metered:
    def __init__(self, runner: Runner, budget_s: float):
        self.runner, self.left = runner, budget_s
        self.secure = runner.secure

    def run(self, package: Package, ops: Sequence[Op]) -> list[OpResult]:
        runner = self.runner
        if (limit := getattr(runner, "max_run_s", None)) is not None:
            runner = copy.copy(runner)  # other jobs share the original
            # Ops that this cuts off come back as timeouts, as when a call's own limit is reached.
            runner.max_run_s = max(1.0, min(limit, self.left))
        results = runner.run(package, ops)
        self.left -= sum(r.ms for r in results) / 1000
        return results


def metered(runner: Runner, cfg: Mapping[str, Any], job: str) -> Runner:
    """``job`` names an entry of the config's ``limits``; without one there is no budget."""
    budget = cfg.get("limits", {}).get(job)
    return runner if budget is None or runner is None or isinstance(runner, Metered) else Metered(runner, budget)
