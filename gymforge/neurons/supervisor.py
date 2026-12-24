"""Keep a fleet of neurons running on one machine.

Each process in the fleet file gets its own log, is restarted when it exits, with a
growing pause if it keeps failing, and is also restarted when a file it should be
writing (its "heartbeat") goes stale: a validator that hangs on a dead RPC
connection is alive as far as the operating system can tell.

    netuid: 123                     # any key here can be used as {netuid} below
    processes:
      validator-1:
        run: gymforge validator --netuid {netuid} --wallet gf_val1 --state state/val1
        heartbeat: {file: state/val1/validator_state.json, max_age_s: 3600}
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

log = logging.getLogger("gymforge.supervisor")

MIN_PAUSE_S, MAX_PAUSE_S = 2.0, 300.0
HEALTHY_AFTER_S = 600.0  # after running this long, a crash counts as the first one again
STOP_GRACE_S = 20.0
MAX_LOG_BYTES = 20 * 1024 * 1024


class FleetError(ValueError):
    pass


@dataclass
class Process:
    name: str
    command: list[str]
    heartbeat: Path | None = None
    max_age_s: float = 0.0
    env: dict[str, str] = field(default_factory=dict)
    popen: Any = None
    started: float = 0.0
    not_before: float = 0.0
    failures: int = 0  # in a row
    restarts: int = 0
    last_exit: str = ""


def load_fleet(path: Path) -> list[Process]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("processes"), dict) or not raw["processes"]:
        raise FleetError(f"{path}: 'processes' must be a mapping")
    values = {k: str(v) for k, v in raw.items() if k != "processes"}
    out = []
    for name, spec in raw["processes"].items():
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", str(name)):
            raise FleetError(f"bad process name {name!r}")
        if not isinstance(spec, dict) or not set(spec) <= {"run", "heartbeat", "env"} or "run" not in spec:
            raise FleetError(f"{name}: expected run, and optionally heartbeat and env")
        try:
            command = [part.format(**values) for part in shlex.split(spec["run"])]
            beat = spec.get("heartbeat")
            process = Process(str(name), command, env={k: str(v) for k, v in spec.get("env", {}).items()})
            if beat:
                process.heartbeat = Path(beat["file"].format(**values))
                process.max_age_s = float(beat["max_age_s"])
        except (KeyError, IndexError, ValueError, TypeError) as exc:
            raise FleetError(f"{name}: {exc!r}") from exc
        if command[0] == "gymforge":  # this very installation, whatever PATH says
            process.command = [sys.executable, "-m", "gymforge.cli", *command[1:]]
        out.append(process)
    return out


class Supervisor:
    def __init__(self, fleet: list[Process], logs: Path, clock: Callable[[], float] = time.time):
        self.fleet, self.logs, self.clock = fleet, logs, clock
        self.stopping = False
        logs.mkdir(parents=True, exist_ok=True)

    def _start(self, p: Process) -> None:
        path = self.logs / f"{p.name}.log"
        if path.exists() and path.stat().st_size > MAX_LOG_BYTES:
            os.replace(path, path.with_suffix(".log.1"))
        p.started = self.clock()
        try:
            with path.open("ab") as out:
                out.write(f"--- {time.strftime('%FT%TZ', time.gmtime())} {shlex.join(p.command)}\n".encode())
                out.flush()
                p.popen = subprocess.Popen(p.command, stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                                           env={**os.environ, "PYTHONUNBUFFERED": "1", **p.env})
            log.info("%s started, pid %s", p.name, p.popen.pid)
        except OSError as exc:
            self._failed(p, f"cannot start: {exc}")

    def _failed(self, p: Process, why: str) -> None:
        now = self.clock()
        p.failures = 1 if now - p.started >= HEALTHY_AFTER_S else p.failures + 1
        pause = min(MAX_PAUSE_S, MIN_PAUSE_S * 2 ** (p.failures - 1))
        p.popen, p.last_exit, p.not_before = None, why, now + pause
        p.restarts += 1
        log.warning("%s: %s; restarting in %.0f s", p.name, why, pause)

    def _stale(self, p: Process) -> bool:
        """Never before the process itself has been up for ``max_age_s``."""
        if p.heartbeat is None or self.clock() - p.started <= p.max_age_s:
            return False
        try:
            return self.clock() - p.heartbeat.stat().st_mtime > p.max_age_s
        except OSError:
            return True

    def _stop(self, processes: list[Process]) -> None:
        running = [p for p in processes if p.popen is not None and p.popen.poll() is None]
        for p in running:
            p.popen.terminate()
        deadline = time.monotonic() + STOP_GRACE_S
        for p in running:
            try:
                p.popen.wait(max(0.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                p.popen.kill()
                p.popen.wait()

    def tick(self) -> None:
        for p in self.fleet:
            if p.popen is None:
                if self.clock() >= p.not_before:
                    self._start(p)
            elif (code := p.popen.poll()) is not None:
                self._failed(p, f"exit {code}")
            elif self._stale(p):
                self._stop([p])
                self._failed(p, f"no heartbeat for {p.max_age_s:.0f} s")
        self._write_status()

    def _write_status(self) -> None:
        now = self.clock()
        rows = {
            p.name: {
                "up": p.popen is not None, "pid": p.popen.pid if p.popen else None,
                "up_s": round(now - p.started) if p.popen else 0,
                "restarts": p.restarts, "last_exit": p.last_exit,
            }
            for p in self.fleet
        }
        tmp = self.logs / "status.tmp"
        tmp.write_text(json.dumps({"time": now, "processes": rows}, indent=1), encoding="utf-8")
        os.replace(tmp, self.logs / "status.json")

    def run(self, poll_s: float = 2.0) -> None:
        def stop(*_: Any) -> None:
            self.stopping = True

        signal.signal(signal.SIGINT, stop)
        signal.signal(signal.SIGTERM, stop)
        try:
            while not self.stopping:
                self.tick()
                time.sleep(poll_s)
        finally:
            log.info("stopping %s processes", len(self.fleet))
            self._stop(self.fleet)
