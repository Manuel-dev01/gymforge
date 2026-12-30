"""The supervisor with real child processes, and the metrics recorder."""

import asyncio
import json
import os
import sys
import time

import pytest

from gymforge.neurons import supervisor as s
from gymforge.neurons.metrics import load, record

SLEEP = [sys.executable, "-c", "import time; time.sleep(60)"]
CRASH = [sys.executable, "-c", "raise SystemExit(3)"]


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


@pytest.fixture
def fleet(tmp_path):
    made = []

    def make(*processes):
        made.append(s.Supervisor(list(processes), tmp_path / "logs", Clock()))
        return made[-1]

    yield make
    for sup in made:
        sup._stop(sup.fleet)


def test_a_crash_is_restarted_with_growing_pauses(fleet):
    p = s.Process("bad", CRASH)
    sup = fleet(p)
    pauses = []
    for _ in range(4):
        sup.tick()
        p.popen.wait()
        sup.tick()
        assert p.popen is None and p.last_exit == "exit 3"
        pauses.append(p.not_before - sup.clock.now)
        sup.tick()
        assert p.popen is None  # not before the pause is over
        sup.clock.now = p.not_before
    assert pauses == [2, 4, 8, 16]
    # After a long healthy run the count starts again.
    sup.tick()
    sup.clock.now += s.HEALTHY_AFTER_S
    p.popen.wait()
    sup.tick()
    assert p.failures == 1 and p.restarts == 5
    assert (sup.logs / "bad.log").read_text().count("SystemExit(3)") == 5


def test_one_crash_does_not_touch_the_others(fleet):
    good, bad = s.Process("good", SLEEP), s.Process("bad", CRASH)
    sup = fleet(good, bad)
    sup.tick()
    pid = good.popen.pid
    bad.popen.wait()
    sup.tick()
    assert good.popen.pid == pid and good.popen.poll() is None
    status = json.loads((sup.logs / "status.json").read_text())["processes"]
    assert status["good"]["up"] and not status["bad"]["up"] and status["bad"]["last_exit"] == "exit 3"


def test_a_hung_process_is_replaced(fleet, tmp_path):
    beat = tmp_path / "beat"
    p = s.Process("v", SLEEP, heartbeat=beat, max_age_s=100)
    sup = fleet(p)
    sup.tick()
    first = p.popen
    sup.clock.now += 90
    sup.tick()
    assert p.popen is first  # it may take that long to write the first one
    sup.clock.now += 20
    beat.write_text("x")
    os.utime(beat, (sup.clock.now, sup.clock.now))
    sup.tick()
    assert p.popen is first
    sup.clock.now += 101
    sup.tick()
    assert first.poll() is not None and "heartbeat" in p.last_exit


def test_a_missing_program_is_reported(fleet):
    p = s.Process("typo", ["no-such-program-gymforge"])
    fleet(p).tick()
    assert p.popen is None and "cannot start" in p.last_exit


def test_fleet_file(tmp_path):
    path = tmp_path / "fleet.yaml"

    def parse(text):
        path.write_text(text)
        return s.load_fleet(path)

    [p] = parse("netuid: 7\nprocesses:\n  v:\n    run: gymforge validator --netuid {netuid}\n"
                "    heartbeat: {file: 'n{netuid}/x', max_age_s: 9}\n    env: {A: 1}\n")
    assert p.command == [sys.executable, "-m", "gymforge.cli", "validator", "--netuid", "7"]
    assert p.heartbeat.as_posix() == "n7/x" and p.max_age_s == 9 and p.env == {"A": "1"}
    for bad in ("[]", "processes: {}", "processes: {'a b': {run: x}}", "processes: {a: {}}",
                "processes: {a: {run: x, restart: no}}", "processes: {a: {run: 'x {nope}'}}",
                "processes: {a: {run: x, heartbeat: {file: y}}}"):
        with pytest.raises(s.FleetError):
            parse(bad)


def test_metrics_survive_an_outage_and_a_torn_line(tmp_path):
    class Chain:
        n = 0

        async def snapshot(self):
            self.n += 1
            if self.n == 2:
                raise ConnectionError("rpc down")
            return {"block": self.n}

    out = tmp_path / "deep" / "metrics.jsonl"
    asyncio.run(record(Chain(), out, 0, rounds=3))
    with out.open("a") as f:
        f.write('{"block": 4, "ti')
    assert load(out) == [{"block": 1}, {"block": 3}]


@pytest.mark.parametrize("file", ["fleet.example.yaml", "fleet.laptop.yaml", "fleet.server.yaml"])
def test_the_example_fleet_is_valid_and_every_smith_has_work(request, tmp_path, file):
    root = request.config.rootpath
    fleet = s.load_fleet(root / "deploy" / file)
    names = [p.name for p in fleet]
    assert sum(n.startswith("validator") for n in names) == 3
    assert sum(n.startswith("smith-") for n in names) == 10 or "smiths" in names
    sys.path.insert(0, str(root / "scripts"))
    from deal_envs import deal

    dealt = deal(root / "envs", tmp_path, 10)
    assert all(dealt.values()) and sum(map(len, dealt.values())) == 31
    for p in fleet:
        if p.name.startswith("smith-"):
            folder = p.command[4].split("/")[-1]
            assert (tmp_path / folder).is_dir() and p.command[p.command.index("--wallet") + 1] == f"gf_{folder}"


@pytest.mark.parametrize("file", ["fleet.example.yaml", "fleet.laptop.yaml", "fleet.server.yaml"])
def test_every_example_command_parses(request, file):
    """Options in the fleet file must exist, or the fleet dies on testnet at three in the morning."""
    import typer

    from gymforge.cli import app

    cli = typer.main.get_command(app)
    for p in s.load_fleet(request.config.rootpath / "deploy" / file):
        if p.command[1:3] == ["-m", "gymforge.cli"]:
            command = cli.commands[p.command[3]]
            args = ["envs" if a.split("/")[0] == "fleet" else a for a in p.command[4:]]
            command.make_context(p.command[3], args)
