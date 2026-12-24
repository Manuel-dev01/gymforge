"""The taskset for `verifiers`, scored the way its engine does it. Skipped without verifiers 0.5, and on Windows."""

import asyncio
import sys
from pathlib import Path

import pytest

pytest.importorskip("fcntl", reason="verifiers needs a Unix system")
vf = pytest.importorskip("verifiers.v1")
sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import FakeRunner  # noqa: E402

from gymforge.export import verifiers_adapter as a  # noqa: E402

ENVS = Path(__file__).resolve().parents[1] / "envs"


@pytest.fixture(autouse=True)
def runner(monkeypatch):
    monkeypatch.setattr(a, "_runner", FakeRunner)
    a._episodes.cache_clear()


def tasks(**config):
    options = {"packages": ENVS, "envs": ["max-flow", "modular-arithmetic"], "levels": [0, 5], "per_level": 2} | config
    return list(a.GymforgeTaskset(a.GymforgeConfig(**options)))


def test_verifiers_finds_the_taskset_by_name():
    from verifiers.v1.utils.loaders import load_taskset

    taskset = load_taskset(a.GymforgeConfig(id="gymforge-taskset", packages=ENVS, envs=["max-flow"], per_level=1))
    assert isinstance(taskset, a.GymforgeTaskset) and taskset.task_type() is a.GymforgeTask
    assert len(list(taskset)) == 8


def test_tasks_are_reproducible_and_keep_the_answer_out_of_the_prompt():
    first, again = tasks(), tasks()
    assert len(first) == 8 and [t.key for t in first] == [t.key for t in again]
    assert len({t.key for t in first}) == 8 and {t.key for t in tasks(seed=1)}.isdisjoint(t.key for t in first)
    assert {t.data.level for t in first} == {0, 5}
    assert all(isinstance(t.data.prompt, str) and t.data.system_prompt is None for t in first)
    with pytest.raises(ValueError, match="nope"):
        tasks(envs=["nope"])


def test_scoring_and_validation():
    from verifiers.v1.graph import MessageNode
    from verifiers.v1.configs.agent import AgentConfig
    from verifiers.v1.trace import AgentInfo, TraceTask

    async def reward(task, reply):
        trace = vf.Trace(task=TraceTask.from_task(task), agent=AgentInfo(config=AgentConfig()), nodes=[
            MessageNode(parent=None, message=vf.UserMessage(content=task.data.prompt)),
            MessageNode(parent=0, message=vf.AssistantMessage(content=reply), sampled=True),
        ])
        assert trace.last_reply == reply
        await task.score(trace)
        return trace.reward

    for task in tasks():
        episodes, raw = task._task()
        assert asyncio.run(task.validate(None))
        assert asyncio.run(reward(task, "Let me see.\nAnswer: " + episodes.reference(raw))) == 1.0
        assert asyncio.run(reward(task, "Answer: I give up")) == 0.0
