"""The OpenEnv server, over a real connection. Skipped without openenv-core."""

import socket
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("openenv.core")
sys.path.insert(0, str(Path(__file__).parent))
import uvicorn  # noqa: E402
from helpers_assay import FakeRunner  # noqa: E402

from gymforge.export.episode import Episodes  # noqa: E402
from gymforge.export.openenv_image import write_image  # noqa: E402
from gymforge.export.openenv_server import GymforgeAction, GymforgeEnv, load_pool, make_app  # noqa: E402
from gymforge.ep.loader import load_dir  # noqa: E402

ENVS = Path(__file__).resolve().parents[1] / "envs"
NAMES = ("max-flow", "modular-arithmetic")


@pytest.fixture(scope="module")
def url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = make_app({n: load_dir(ENVS / n) for n in NAMES}, FakeRunner())
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    assert server.started
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(10)


def test_a_whole_episode(url):
    ep = Episodes(load_dir(ENVS / "max-flow"), FakeRunner())
    task = ep.task(7, 3)
    with GymforgeEnv(base_url=url).sync() as env:
        for answer, reward in ((ep.reference(task), 1.0), ("Answer: nonsense", 0.0)):
            first = env.reset(env="max-flow", level=3, seed=7)
            assert first.observation.prompt == task["prompt"] and not first.done
            assert (first.observation.env, first.observation.level, first.observation.levels) == ("max-flow", 3, 8)
            assert "meta" not in str(first.observation).replace("metadata", "")
            last = env.step(GymforgeAction(response=answer))
            assert last.done and last.reward == reward
        state = env.state()
        assert state.step_count == 1 and "seed" not in state.model_dump()


def test_a_seed_fixes_the_whole_task_and_sessions_are_separate(url):
    with GymforgeEnv(base_url=url).sync() as a, GymforgeEnv(base_url=url).sync() as b:
        one, two = a.reset(seed=11).observation, b.reset(seed=11).observation
        assert one == two and a.reset(seed=12).observation != one
        assert b.step(GymforgeAction(response="x")).done  # b's episode is untouched by a's reset
        prompts = {a.reset(level=0).observation.prompt for _ in range(6)}
        assert len(prompts) > 3


def test_misuse_is_an_error_not_a_reward(url):
    for misuse in (lambda e: e.step(GymforgeAction(response="x")), lambda e: e.reset(env="nope"),
                   lambda e: e.reset(level=99)):
        with GymforgeEnv(base_url=url).sync() as env, pytest.raises(Exception):  # noqa: B017
            misuse(env)


def test_image_folder(tmp_path):
    packages = [load_dir(ENVS / n) for n in NAMES]
    write_image(packages, tmp_path / "img")
    assert load_pool(tmp_path / "img" / "packages").keys() == set(NAMES)
    dockerfile = (tmp_path / "img" / "Dockerfile").read_text()
    assert "@sha256:" in dockerfile and "sympy==" in dockerfile and "USER 65534" in dockerfile
    with pytest.raises(ValueError, match="not empty"):
        write_image(packages, tmp_path / "img")
    with pytest.raises(ValueError, match="same name"):
        write_image(packages * 2, tmp_path / "other")
