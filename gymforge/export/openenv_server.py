"""Serve environments over OpenEnv: reset() gives a prompt, step() scores the answer.

Needs `openenv-core`. One server can hold a whole pool:

    GF_PACKAGES=envs uvicorn gymforge.export.openenv_server:app --port 8000

    with GymforgeEnv(base_url="http://localhost:8000").sync() as env:
        task = env.reset(env="max-flow", level=3, seed=7).observation
        print(task.prompt)
        print(env.step(GymforgeAction(response="Answer: 12")).reward)

Episodes have one step. ``meta``, from which a task can be solved, never leaves the server.
"""

from __future__ import annotations

import os
import random
import secrets
import uuid
from pathlib import Path
from typing import Any, Mapping

from openenv.core.client_types import StepResult
from openenv.core.env_client import EnvClient
from openenv.core.env_server.http_server import create_app
from openenv.core.env_server.interfaces import Environment
from openenv.core.env_server.types import Action, EnvironmentMetadata, Observation, State
from pydantic import Field

from gymforge import __version__
from gymforge.ep.spec import Package
from gymforge.export.episode import Episodes, export_runner, load_package
from gymforge.sandbox.base import Runner

MAX_RESPONSE_CHARS = 100_000


class GymforgeAction(Action):
    response: str = Field(max_length=MAX_RESPONSE_CHARS, description="The model's whole reply to the prompt.")


class GymforgeObservation(Observation):
    prompt: str = Field(default="", description="The task. Empty once it has been answered.")
    env: str = ""
    level: int = 0
    levels: int = 0


class GymforgeEnvironment(Environment[GymforgeAction, GymforgeObservation, State]):
    SUPPORTS_CONCURRENT_SESSIONS = True

    def __init__(self, pool: Mapping[str, Package], runner: Runner):
        super().__init__()
        self._pool = {name: Episodes(package, runner) for name, package in pool.items()}
        self._task: dict[str, Any] | None = None
        self._state = State()

    def reset(self, seed: int | None = None, episode_id: str | None = None, *, level: int | None = None,
              env: str | None = None, **_: Any) -> GymforgeObservation:
        """Whatever is left out is drawn at random; giving a seed fixes all of it."""
        rng = random.Random(secrets.randbits(64) if seed is None else seed)
        name = rng.choice(sorted(self._pool)) if env is None else env
        if name not in self._pool:
            raise ValueError(f"unknown env {name!r}; there are: {', '.join(sorted(self._pool))}")
        episodes = self._pool[name]
        levels = episodes.package.manifest.levels
        level = rng.randrange(levels) if level is None else level
        self._task = None
        task = episodes.task(rng.getrandbits(63) if seed is None else seed, level)
        self._task, self._episodes = task, episodes
        self._state = State(episode_id=episode_id or str(uuid.uuid4()), step_count=0, env=name, level=level)
        return GymforgeObservation(prompt=task["prompt"], env=name, level=level, levels=levels)

    def step(self, action: GymforgeAction, timeout_s: float | None = None, **_: Any) -> GymforgeObservation:
        if self._task is None:
            raise RuntimeError("call reset() first; an episode has a single step")
        task, self._task = self._task, None
        reward = self._episodes.score(task, action.response)
        self._state.step_count += 1
        return GymforgeObservation(env=self._state.env, level=self._state.level,
                                   levels=self._episodes.package.manifest.levels, reward=reward, done=True)

    @property
    def state(self) -> State:
        return self._state

    def get_metadata(self) -> EnvironmentMetadata:
        return EnvironmentMetadata(
            name="gymforge", version=__version__,
            description=f"{len(self._pool)} verifiable reasoning environments: {', '.join(sorted(self._pool))}",
        )


class GymforgeEnv(EnvClient[GymforgeAction, GymforgeObservation, State]):
    def _step_payload(self, action: GymforgeAction) -> dict[str, Any]:
        return {"response": action.response}

    def _parse_result(self, payload: dict[str, Any]) -> StepResult[GymforgeObservation]:
        reward, done = payload.get("reward"), payload.get("done", False)
        fields = {**payload.get("observation", {}), "reward": reward, "done": done}
        return StepResult(observation=GymforgeObservation(**fields), reward=reward, done=done)

    def _parse_state(self, payload: dict[str, Any]) -> State:
        return State(**payload)


def load_pool(source: str | Path) -> dict[str, Package]:
    """Packages by name, from a folder of package folders or of tars. The later of two equal names wins."""
    found = [p for p in sorted(Path(source).iterdir()) if p.suffix == ".tar" or (p / "gymforge.toml").is_file()]
    packages = [load_package(p) for p in found]
    if not packages:
        raise ValueError(f"no packages in {source}")
    return {p.manifest.name: p for p in packages}


def make_app(pool: Mapping[str, Package], runner: Runner, sessions: int = 16):
    return create_app(lambda: GymforgeEnvironment(pool, runner), GymforgeAction, GymforgeObservation,
                      env_name="gymforge", max_concurrent_envs=sessions)


def __getattr__(name: str) -> Any:
    """``app`` is built when uvicorn asks for it, so that importing the client starts nothing."""
    if name != "app":
        raise AttributeError(name)
    globals()["app"] = made = make_app(
        load_pool(os.environ.get("GF_PACKAGES", "packages")), export_runner(),
        int(os.environ.get("MAX_CONCURRENT_ENVS", "16")),
    )
    return made
