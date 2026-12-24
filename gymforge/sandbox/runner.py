"""Host side of the sandbox: run package ops in Docker, or insecurely for development."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import uuid
from pathlib import Path
from typing import Any, Sequence

from gymforge.ep.spec import OP_TIMEOUT_S, SANDBOX_MEMORY_MB, Op, OpResult, Package
from gymforge.sandbox import harness
from gymforge.sandbox.base import Runner, SandboxError

_HERE = Path(__file__).parent
_CONTEXT_FILES = ("Dockerfile", "harness.py")

MAX_RUN_S = 600.0
# Container start, library preload and cleanup, on top of the harness's own budget.
STARTUP_SLACK_S = 60.0
MAX_STDOUT_BYTES = harness.MAX_TOTAL_BYTES + 16 * 1024 * 1024
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _budget(ops: Sequence[Op], max_run_s: float, load_timeout_s: float) -> float:
    need = sum(OP_TIMEOUT_S[op.kind] for op in ops)
    # Each op may also cost a restart, but only up to the global cap.
    need += load_timeout_s * len({op.kind for op in ops}) + len(ops)
    return min(need, max_run_s)


def _encode_request(
    package: Package, ops: Sequence[Op], budget_s: float, load_timeout_s: float = harness.LOAD_TIMEOUT_S
) -> bytes:
    """Equal tasks and responses travel once; every op is still executed separately."""
    blobs: dict[str, int] = {}

    def blob(value: Any) -> int:
        return blobs.setdefault(json.dumps(value, allow_nan=False), len(blobs))

    wire: list[list[Any]] = []
    for op in ops:
        a = op.args
        if op.kind == "generate":
            wire.append(["generate", int(a["seed"]), int(a["level"])])
        elif op.kind == "verify":
            wire.append(["verify", blob(a["task"]), blob(a["response"])])
        elif op.kind == "solve":
            wire.append(["solve", blob(a["task"])])
        else:
            raise ValueError(f"unknown op kind {op.kind!r}")
    request = {
        "files": {name: data.decode("utf-8") for name, data in package.files.items()},
        "blobs": list(blobs),
        "ops": wire,
        "budget_s": budget_s,
        "load_timeout_s": load_timeout_s,
    }
    return json.dumps(request).encode()


def _decode_response(stdout: bytes, ops: Sequence[Op]) -> list[OpResult]:
    """Raise ValueError unless this is a complete, well-formed response."""
    try:
        rows = json.loads(stdout)["results"]
        if len(rows) != len(ops):
            raise ValueError("wrong number of results")
        out = []
        for op, (ok, value, error, detail, ms) in zip(ops, rows):
            if ok is True:
                out.append(OpResult(True, harness.check_value(op.kind, value), ms=float(ms)))
            elif error in harness.ERRORS:
                out.append(OpResult(False, None, error, harness.clean_detail(detail), float(ms)))
            else:
                raise ValueError("bad result row")
        return out
    except (TypeError, KeyError, RecursionError, OverflowError) as e:
        raise ValueError(f"malformed response: {type(e).__name__}") from e


def _fail_all(ops: Sequence[Op], error: str, detail: str) -> list[OpResult]:
    return [OpResult(False, None, error, detail) for _ in ops]


class _Finished:
    """Outcome of one process: capped output plus how it ended."""

    def __init__(self) -> None:
        self.stdout, self.stderr = bytearray(), bytearray()
        self.returncode: int | None = None
        self.timed_out = self.overflowed = False


def _drive(cmd: list[str], stdin: bytes, timeout_s: float, kill=None, env=None) -> _Finished:
    """Like subprocess.run(input=...), but with bounded output. ``kill`` runs before proc.kill()."""
    out = _Finished()
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        creationflags=_NO_WINDOW,
    )

    def stop() -> None:
        if kill is not None:
            kill()
        proc.kill()

    def feed() -> None:
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except OSError:
            pass  # it exited early; the exit code tells why

    def drain(pipe, sink: bytearray, cap: int, fatal: bool) -> None:
        while chunk := pipe.read1(1 << 16):
            if len(sink) + len(chunk) <= cap:
                sink += chunk
            elif fatal and not out.overflowed:
                out.overflowed = True
                stop()

    threads = [
        threading.Thread(target=feed, daemon=True),
        threading.Thread(target=drain, args=(proc.stdout, out.stdout, MAX_STDOUT_BYTES, True), daemon=True),
        threading.Thread(target=drain, args=(proc.stderr, out.stderr, 64 * 1024, False), daemon=True),
    ]
    for t in threads:
        t.start()
    try:
        out.returncode = proc.wait(timeout_s)
    except subprocess.TimeoutExpired:
        out.timed_out = True
        stop()
        out.returncode = proc.wait()
    except BaseException:
        stop()
        raise
    for t in threads:
        t.join(10)
    return out


class DockerRunner:
    """Runs every call in a fresh, locked-down container. The only runner validators may use."""

    secure = True

    def __init__(
        self,
        image: str = "gymforge-sandbox:0.1",
        *,
        docker: str | None = None,
        max_run_s: float = MAX_RUN_S,
    ):
        self.image = image
        self.max_run_s = max_run_s
        self._docker = docker
        self._tag: str | None = None
        self._lock = threading.Lock()

    # -- docker plumbing --

    def _cli(self, *args: str, timeout: float = 30, stdin: bytes = b"") -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                [self.docker, *args],
                input=stdin,
                capture_output=True,
                timeout=timeout,
                creationflags=_NO_WINDOW,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise SandboxError(f"docker {args[0]} failed: {e}") from e

    @property
    def docker(self) -> str:
        """The first docker CLI that reaches a daemon.

        Under WSL a bare ``docker`` may be Docker Desktop's stub, which only prints
        an error, while ``docker.exe`` works through interop.
        """
        if self._docker is None:
            tried = []
            for name in ("docker", "docker.exe"):
                path = shutil.which(name)
                if path is None:
                    continue
                try:
                    r = subprocess.run(
                        [path, "version", "--format", "{{.Server.Version}}"],
                        capture_output=True,
                        timeout=30,
                        creationflags=_NO_WINDOW,
                    )
                except (OSError, subprocess.TimeoutExpired) as e:
                    tried.append(f"{name}: {e}")
                    continue
                if r.returncode == 0:
                    self._docker = path
                    break
                tried.append(f"{name}: {_tail(r.stderr or r.stdout)}")
            else:
                raise SandboxError("no working docker CLI: " + ("; ".join(tried) or "not installed"))
        return self._docker

    def ensure_image(self) -> str:
        """Build the image unless this exact Dockerfile and harness are built; return its tag."""
        with self._lock:
            if self._tag is None:
                context = {n: (_HERE / n).read_bytes().replace(b"\r\n", b"\n") for n in _CONTEXT_FILES}
                digest = hashlib.sha256(
                    b"".join(hashlib.sha256(context[n]).digest() for n in _CONTEXT_FILES)
                ).hexdigest()
                tag = f"{self.image}-{digest[:12]}"
                if self._cli("image", "inspect", "--format", "{{.Id}}", tag).returncode != 0:
                    self._build(context, tag)
                self._tag = tag
            return self._tag

    def _build(self, context: dict[str, bytes], tag: str) -> None:
        # A context on stdin needs no path that both WSL and docker.exe understand.
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            for name, data in context.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        r = self._cli("build", "-t", tag, "-t", self.image, "-", timeout=900, stdin=buf.getvalue())
        if r.returncode != 0:
            raise SandboxError(f"building {tag} failed: {_tail(r.stderr)}")

    def _command(self, name: str, tag: str) -> list[str]:
        memory = f"{SANDBOX_MEMORY_MB}m"
        return [
            self.docker, "run", "--rm", "-i", "--name", name, "--pull", "never",
            "--network", "none",
            "--read-only",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--pids-limit", "64",
            "--memory", memory, "--memory-swap", memory,
            "--cpus", "1",
            "--user", "65534:65534",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=16m",
            tag,
        ]  # fmt: skip

    # -- Runner --

    def run(self, package: Package, ops: Sequence[Op]) -> list[OpResult]:
        ops = list(ops)
        if not ops:
            return []
        budget = _budget(ops, self.max_run_s, harness.LOAD_TIMEOUT_S)
        request = _encode_request(package, ops, budget)
        tag = self.ensure_image()
        name = f"gymforge-{os.getpid()}-{uuid.uuid4().hex[:12]}"

        def kill() -> None:
            try:
                self._cli("kill", name)
            except SandboxError:
                pass  # reported through the daemon check below

        try:
            done = _drive(self._command(name, tag), request, budget + STARTUP_SLACK_S, kill)
        except OSError as e:
            raise SandboxError(f"cannot start docker: {e}") from e
        return self._interpret(done, ops)

    def _interpret(self, done: _Finished, ops: Sequence[Op]) -> list[OpResult]:
        if done.returncode == 0 and not done.overflowed:
            try:
                return _decode_response(bytes(done.stdout), ops)
            except ValueError as e:
                return _fail_all(ops, "crash", str(e)[:200])
        # 125: the daemon refused; 126/127/2: the image has no runnable entrypoint or
        # harness. Package code cannot choose the exit status or write to stderr.
        if done.returncode in (2, 125, 126, 127):
            raise SandboxError(f"docker run failed: {_tail(done.stderr)}")
        if self._cli("version", "--format", "{{.Server.Version}}").returncode != 0:
            raise SandboxError(f"docker daemon went away: {_tail(done.stderr)}")
        if done.timed_out:
            return _fail_all(ops, "timeout", "the sandbox exceeded its deadline")
        if done.overflowed:
            return _fail_all(ops, "crash", "the sandbox wrote too much output")
        if done.returncode == 137:
            return _fail_all(ops, "memory", "the sandbox was killed, most likely out of memory")
        return _fail_all(ops, "crash", f"the sandbox exited with status {done.returncode}: {_tail(done.stderr)[-150:]}")


class SubprocessRunner:
    """Development fallback: the same harness as a plain local process. NOT a sandbox."""

    secure = False
    # No preloading here, and a cold sympy import on Windows takes tens of seconds.
    LOAD_TIMEOUT_S = 60.0

    def __init__(self, *, max_run_s: float = MAX_RUN_S):
        self.max_run_s = max_run_s
        bar = "!" * 78
        print(
            f"{bar}\n!! INSECURE SANDBOX: package code runs directly on this machine, with your\n"
            f"!! files and your network. Use it only on packages you wrote. Never validate\n"
            f"!! with it: start Docker and use DockerRunner.\n{bar}",
            file=sys.stderr,
            flush=True,
        )

    def run(self, package: Package, ops: Sequence[Op]) -> list[OpResult]:
        ops = list(ops)
        if not ops:
            return []
        budget = _budget(ops, self.max_run_s, self.LOAD_TIMEOUT_S)
        env = {**os.environ, "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1", "OPENBLAS_NUM_THREADS": "1"}
        try:
            done = _drive(
                [sys.executable, "-sP", str(_HERE / "harness.py")],
                _encode_request(package, ops, budget, self.LOAD_TIMEOUT_S),
                budget + STARTUP_SLACK_S,
                env=env,
            )
        except OSError as e:
            raise SandboxError(f"cannot start python: {e}") from e
        if done.timed_out:
            return _fail_all(ops, "timeout", "the sandbox exceeded its deadline")
        if done.returncode != 0:
            raise SandboxError(f"harness failed: {_tail(done.stderr)}")
        try:
            return _decode_response(bytes(done.stdout), ops)
        except ValueError as e:
            return _fail_all(ops, "crash", str(e)[:200])


def _tail(raw: bytes | bytearray) -> str:
    return bytes(raw).decode("utf-8", "replace").strip()[-500:]


def get_runner(allow_insecure: bool = False) -> Runner:
    """A DockerRunner with its image ready; the insecure fallback only when asked for."""
    runner = DockerRunner()
    try:
        runner.ensure_image()
        return runner
    except SandboxError:
        if not allow_insecure:
            raise
    return SubprocessRunner()
