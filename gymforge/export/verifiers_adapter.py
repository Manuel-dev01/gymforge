"""Gymforge environments as a taskset for Prime Intellect's `verifiers` (0.5, the v1 API).

    vf-validate gymforge-taskset --taskset.packages envs --runtime.type subprocess   # no model
    vf-run gymforge-taskset --env.taskset.packages envs ...                          # evaluate a model

Needs Linux or macOS. prime-rl should load it the same way, but that hasn't been tried.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any

import verifiers.v1 as vf
from pydantic import Field

from gymforge.ep.spec import Package, generate_op
from gymforge.export.episode import EpisodeError, Episodes, content_id, export_runner, load_package
from gymforge.sandbox.base import Runner


class GymforgeData(vf.TaskData):
    package: str
    """Path of the package that made the task and scores the answer."""
    package_sha256: str
    level: int
    seed: str
    meta: dict[str, Any]
    """What verify() needs. The task can be solved from it: never show it to a model."""


class GymforgeConfig(vf.TasksetConfig):
    packages: Path = Path("envs")
    """A folder of packages, as folders or as tars."""
    envs: list[str] = Field(default_factory=list)
    """Names to use. All of them if empty."""
    levels: list[int] = Field(default_factory=list)
    """Difficulty levels to use, from 0. All of them if empty."""
    per_level: int = Field(4, ge=1)
    seed: int = 0


@lru_cache
def _runner() -> Runner:
    return export_runner()


@lru_cache(maxsize=512)
def _episodes(path: str, sha256: str) -> Episodes:
    package = load_package(path)
    if content_id(package) != sha256:
        raise EpisodeError(f"{path} has changed since the tasks were made")
    return Episodes(package, _runner())


class GymforgeTask(vf.Task[GymforgeData]):
    def _task(self) -> tuple[Episodes, dict[str, Any]]:
        data = self.data
        return _episodes(data.package, data.package_sha256), {"prompt": data.prompt, "meta": data.meta}

    @vf.reward
    async def verified(self, trace: vf.Trace) -> float:
        episodes, task = self._task()
        return await asyncio.to_thread(episodes.score, task, trace.last_reply)

    async def validate(self, runtime: vf.Runtime) -> bool:
        """The package's own reference answer has to pass."""
        episodes, task = self._task()
        answer = await asyncio.to_thread(episodes.reference, task)
        return await asyncio.to_thread(episodes.score, task, answer) >= 0.5


def _seed(base: int, sha256: str, level: int, i: int) -> int:
    digest = hashlib.sha256(f"gymforge-verifiers/{base}/{sha256}/{level}/{i}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


class GymforgeTaskset(vf.Taskset[GymforgeTask, GymforgeConfig]):
    def _packages(self) -> Iterator[tuple[Path, Package]]:
        root = self.config.packages
        found = [p for p in sorted(root.iterdir()) if p.suffix == ".tar" or (p / "gymforge.toml").is_file()]
        packages = [(p.resolve(), load_package(p)) for p in found]
        if unknown := set(self.config.envs) - {p.manifest.name for _, p in packages}:
            raise ValueError(f"not in {root}: {', '.join(sorted(unknown))}")
        return ((path, p) for path, p in packages if not self.config.envs or p.manifest.name in self.config.envs)

    def load(self) -> Iterator[GymforgeTask]:
        config = self.config
        for path, package in self._packages():
            name, sha256 = package.manifest.name, content_id(package)
            levels = [lv for lv in range(package.manifest.levels) if not config.levels or lv in config.levels]
            plan = [(lv, _seed(config.seed, sha256, lv, i)) for lv in levels for i in range(config.per_level)]
            made = _episodes(str(path), sha256).run([generate_op(seed, lv) for lv, seed in plan])
            for (level, seed), result in zip(plan, made):
                if not result.ok:
                    raise EpisodeError(f"{name}: generate failed at seed {seed} level {level}: {result.error}")
                yield GymforgeTask(
                    GymforgeData(
                        name=f"{name}/{level}/{seed:016x}", prompt=result.value["prompt"], meta=result.value["meta"],
                        package=str(path), package_sha256=sha256, level=level, seed=str(seed),
                    ),
                    config.task,
                )
