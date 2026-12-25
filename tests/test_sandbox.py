import json
import os
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

from gymforge.ep import spec
from gymforge.ep.loader import load_dir
from gymforge.ep.spec import Manifest, Package, generate_op, solve_op, verify_op
from gymforge.sandbox import harness, runner
from gymforge.sandbox.base import SandboxError
from gymforge.sandbox.runner import DockerRunner, SubprocessRunner, get_runner

MANIFEST = Manifest("test-env", "0.1.0", ("test",), "unique", 2, "MIT", "d")
TASK = {"prompt": "p", "meta": {"x": 1}}
MINIMAL = load_dir(Path(__file__).parent / "fixtures" / "minimal")
STUBS = """
import os, signal, sys, time
def generate(seed, level): return {"prompt": str(seed), "meta": {}}
def verify(task, response): return 0.0
def solve(task): return "s"
"""


def pkg(source):
    """Built directly, bypassing static_check: these tests are about the sandbox."""
    return Package(MANIFEST, {"env.py": (STUBS + source).encode(), "gymforge.toml": b""})


def verify(*responses):
    return [verify_op(TASK, r) for r in responses]


def errors(results):
    return [r.error for r in results]


# -- pieces that need no process --


def test_harness_constants_match_spec():
    assert harness.OP_TIMEOUT_S == spec.OP_TIMEOUT_S
    assert harness.MAX_PROMPT_CHARS == spec.MAX_PROMPT_CHARS
    assert harness.MEMORY_MB == spec.SANDBOX_MEMORY_MB
    assert harness.KIND_ORDER[0] == "verify" and set(harness.KIND_ORDER) == set(spec.OP_TIMEOUT_S)


@pytest.mark.parametrize("value, want", [(1.0, 1.0), (0, 0.0), (1, 1.0), (0.25, 0.25), (-0.0, 0.0)])
def test_check_value_accepts_scores(value, want):
    got = harness.check_value("verify", value)
    assert type(got) is float and repr(got) == repr(want)


@pytest.mark.parametrize(
    "kind, value",
    [("verify", v) for v in (True, "1.0", None, 1.0001, -0.1, float("nan"), float("inf"), 10**400, [1.0])]
    + [("solve", v) for v in (1, None, b"x", "\ud800")]
    + [
        ("generate", v)
        for v in (
            [], {"prompt": "x"}, {"prompt": 1, "meta": {}}, {"prompt": "x", "meta": []},
            {"prompt": "x", "meta": {}, "answer": "leak"}, {"prompt": "x" * 16_001, "meta": {}},
            {"prompt": "x", "meta": {"a": float("inf")}}, {"prompt": "\udfff", "meta": {}},
            {"prompt": "x", "meta": {1: 2}},
        )
    ],
)  # fmt: skip
def test_check_value_rejects(kind, value):
    with pytest.raises((ValueError, OverflowError)):
        harness.check_value(kind, value)


def test_request_interns_payloads_but_keeps_every_op():
    ops = [verify_op(dict(TASK), "r"), verify_op(dict(TASK), "r"), solve_op(TASK), generate_op(2**256, 1)]
    request = json.loads(runner._encode_request(pkg(""), ops, 1.0))
    assert len(request["blobs"]) == 2
    assert request["ops"] == [["verify", 0, 1], ["verify", 0, 1], ["solve", 0], ["generate", 2**256, 1]]


@pytest.mark.parametrize(
    "stdout",
    [b"", b"{}", b"[]", b'{"results":[]}', b'{"results":[1]}', b'{"results":[[true,true,null,"",0]]}',
     b'{"results":[[false,null,"nope","",0]]}', b'{"results":[[1,1.0,null,"",0]]}', b"\xff", b"[" * 100_000],
)  # fmt: skip
def test_malformed_responses_are_value_errors(stdout):
    with pytest.raises(ValueError):
        runner._decode_response(stdout, verify("a"))


def test_docker_command_is_locked_down():
    r = DockerRunner(docker="docker")
    cmd = r._command("n", "tag")
    text = " ".join(cmd)
    for flags in (
        "--rm -i", "--name n", "--network none", "--read-only", "--cap-drop ALL",
        "--security-opt no-new-privileges", "--pids-limit 64", "--memory 512m", "--memory-swap 512m",
        "--cpus 1", "--user 65534:65534", "--tmpfs /tmp:rw,noexec,nosuid,size=16m",
    ):  # fmt: skip
        assert flags in text
    assert cmd[-1] == "tag" and "-v" not in cmd and "--volume" not in text and "--privileged" not in text


def finished(returncode, stdout=b"", stderr=b"", **flags):
    done = runner._Finished()
    done.returncode, done.stdout, done.stderr = returncode, stdout, stderr
    for name, value in flags.items():
        setattr(done, name, value)
    return done


def test_exit_status_is_attributed_to_the_right_party(monkeypatch):
    r, ops = DockerRunner(docker="docker"), verify("a", "b")
    daemon = types.SimpleNamespace(returncode=0)
    monkeypatch.setattr(r, "_cli", lambda *a, **k: daemon)
    assert errors(r._interpret(finished(137), ops)) == ["memory"] * 2
    assert errors(r._interpret(finished(0, b"garbage"), ops)) == ["crash"] * 2
    assert errors(r._interpret(finished(1), ops)) == ["crash"] * 2
    assert errors(r._interpret(finished(137, timed_out=True), ops)) == ["timeout"] * 2
    assert errors(r._interpret(finished(137, overflowed=True), ops)) == ["crash"] * 2
    for code in (125, 126, 127):
        with pytest.raises(SandboxError):
            r._interpret(finished(code, stderr=b"no such image"), ops)
    daemon.returncode = 1
    with pytest.raises(SandboxError, match="went away"):
        r._interpret(finished(1, stderr=b"error during connect"), ops)


def test_docker_exe_is_used_when_docker_is_a_stub(monkeypatch):
    monkeypatch.setattr(runner.shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(
        runner.subprocess, "run",
        lambda cmd, **k: subprocess.CompletedProcess(cmd, 0 if cmd[0].endswith(".exe") else 1, b"", b"stub"),
    )  # fmt: skip
    assert DockerRunner().docker == "/bin/docker.exe"


def test_no_docker_is_a_sandbox_error_and_fallback_is_opt_in(monkeypatch, capsys):
    monkeypatch.setattr(runner.shutil, "which", lambda name: None)
    with pytest.raises(SandboxError):
        get_runner()
    assert "INSECURE" not in capsys.readouterr().err
    fallback = get_runner(allow_insecure=True)
    assert fallback.secure is False
    assert "INSECURE SANDBOX" in capsys.readouterr().err


def test_drive_caps_output_and_time(monkeypatch):
    monkeypatch.setattr(runner, "MAX_STDOUT_BYTES", 100_000)
    spam = "import sys\nwhile True: sys.stdout.write('x' * 65536)"
    done = runner._drive([sys.executable, "-c", spam], b"", 30)
    assert done.overflowed and len(done.stdout) <= 100_000
    done = runner._drive([sys.executable, "-c", "import time; time.sleep(60)"], b"x" * 10_000_000, 1)
    assert done.timed_out


def test_budget_covers_the_batch_up_to_a_cap():
    assert runner._budget([solve_op(TASK)], 600, 15) == 26
    assert runner._budget(verify("a") * 3000, 600, 15) == 600


def test_empty_batch_needs_no_docker():
    assert DockerRunner(docker="/nonexistent").run(pkg(""), []) == []


# -- development fallback (runs trusted snippets only) --


@pytest.fixture(scope="module")
def local():
    return SubprocessRunner()


def test_subprocess_runner_end_to_end(local):
    task = local.run(MINIMAL, [generate_op(7, 1)])[0].value
    ref, right, wrong = local.run(MINIMAL, [solve_op(task), verify_op(task, " %d " % sum(task["meta"].values())), verify_op(task, "x")])
    assert ref.value == str(sum(task["meta"].values()))
    assert (right.value, wrong.value) == (1.0, 0.0)


def test_subprocess_runner_survives_bad_ops(local):
    source = """
seen = []
def verify(task, response):
    print("noise on stdout")
    if response == "loop":
        while True: pass
    if response == "exit": os._exit(3)
    if response == "raise": raise KeyError("k")
    if response == "nan": return float("nan")
    seen.append(response)
    return len(seen) / 10
"""
    results = local.run(pkg(source), [generate_op(1, 0), *verify("a", "raise", "loop", "b", "exit", "c", "nan", "d")])
    assert errors(results) == [None, None, "exception", "timeout", None, "crash", None, "bad_output", None]
    # Restarted after the loop and after the exit; an exception alone keeps the process.
    assert [r.value for r in results[1:] if r.ok] == [0.1, 0.1, 0.1, 0.2]
    assert "KeyError" in results[2].detail and "status 3" in results[5].detail


def test_subprocess_runner_load_error(local):
    assert errors(local.run(pkg("raise RuntimeError('at import')"), [generate_op(1, 0), *verify("a")])) == ["load_error"] * 2


# -- the real container --


@pytest.fixture(scope="module")
def box():
    r = DockerRunner()
    try:
        r.ensure_image()
    except SandboxError as e:
        pytest.skip(str(e))
    return r


docker = pytest.mark.docker


@docker
def test_docker_end_to_end(box):
    assert box.secure is True
    task = box.run(MINIMAL, [generate_op(7, 1)])[0].value
    answer = str(sum(task["meta"].values()))
    results = box.run(MINIMAL, [solve_op(task), verify_op(task, answer), generate_op(7, 1), verify_op(task, "x")])
    assert [r.value for r in results] == [answer, 1.0, task, 0.0]


@docker
def test_network_and_filesystem_are_closed(box):
    source = r'''
import socket
def attempt(f):
    try: f(); return True
    except (OSError, ValueError): return False
def verify(task, response):
    if response == "net":
        def connect(host): return lambda: socket.create_connection((host, 53), timeout=0.3).close()
        hits = [h for h in ("1.1.1.1", "8.8.8.8", "172.17.0.1", "host.docker.internal") if attempt(connect(h))]
        hits += [n for _, n in socket.if_nameindex() if n != "lo" and open(f"/sys/class/net/{n}/operstate").read().strip() == "up"]
    elif response == "write":
        paths = ["/x", "/harness.py", "/etc/passwd", "/usr/local/lib/python3.12/random.py", "/var/tmp/x", "/run/x", "/home/x", "/proc/sys/kernel/hostname"]
        hits = [p for p in paths if attempt(lambda: open(p, "a").write("x"))]
    elif response == "disk":
        hits = ["big file"] if attempt(lambda: open("/tmp/x", "wb").write(bytes(2_000_000))) else []
    elif response == "root":
        hits = [n for n, f in dict(setuid=lambda: os.setuid(0), chroot=lambda: os.chroot("/tmp"), nice=lambda: os.nice(-5),
                mount=lambda: open("/dev/sda"), limit=lambda: __import__("resource").setrlimit(4, (10**10, 10**10))).items() if attempt(f)]
        assert os.getuid() == 65534 and os.getgid() == 65534
    elif response == "stdin":
        hits = [sys.stdin.read()] if sys.stdin and attempt(lambda: 1/len(open("/dev/stdin").read() or "x") and None) and open("/dev/stdin").read() else []
    if hits: raise RuntimeError(repr(hits))
    return 1.0
'''
    results = box.run(pkg(source), verify("net", "write", "disk", "root", "stdin"))
    assert [(r.value, r.error, r.detail) for r in results] == [(1.0, None, "")] * 5


@docker
def test_fork_bombs_and_threads_are_refused(box):
    source = """
import subprocess, threading
def verify(task, response):
    if response == "bomb":
        while True: os.fork()
    if response == "exec": subprocess.run(["/bin/true"])
    if response == "thread": threading.Thread(target=print).start()
    return 1.0
"""
    results = box.run(pkg(source), [*verify("bomb", "exec", "thread", "ok"), generate_op(5, 0)])
    assert errors(results) == ["exception"] * 3 + [None, None]


@docker
def test_memory_hog(box):
    source = """
def verify(task, response):
    if response == "list":
        x = []
        while True: x.append(bytearray(10_000_000))
    if response == "one": bytearray(10**12)
    if response == "swallow":
        x = []
        while True:
            try: x.append(bytearray(1_000_000))
            except MemoryError: pass
    return 1.0
"""
    results = box.run(pkg(source), [*verify("list", "ok", "one", "ok", "swallow", "ok"), generate_op(5, 0)])
    # Touching 480 MB can take longer than verify's 2 s on a slow VM.
    assert results[0].error in ("memory", "timeout")
    assert errors(results[1:]) == [None, "memory", None, "timeout", None, None]


@docker
def test_infinite_loops_time_out_alone(box):
    source = """
def verify(task, response):
    if response == "loop":
        while True:
            try:
                while True: pass
            except BaseException: pass
    if response == "stop": os.kill(os.getpid(), signal.SIGSTOP)
    if response == "sleep":
        for s in range(1, 32):
            try: signal.signal(s, signal.SIG_IGN)
            except OSError: pass
        time.sleep(100)
    return 1.0
def generate(seed, level):
    time.sleep(100)
"""
    results = box.run(pkg(source), [generate_op(1, 1), *verify("loop", "ok", "stop", "ok", "sleep", "ok"), solve_op(TASK)])
    assert errors(results) == ["timeout", "timeout", None, "timeout", None, "timeout", None, None]
    assert 1000 <= results[0].ms < 1500 and 2000 <= results[1].ms < 2500


@docker
def test_death_only_costs_the_op_that_died(box):
    source = """
import ctypes
def verify(task, response):
    if response.isdigit(): os._exit(int(response))
    if response == "segv": ctypes.string_at(0)
    if response == "kill": os.kill(os.getpid(), signal.SIGKILL)
    if response == "exit": sys.exit("bye")
    if response == "close": os.closerange(0, 4096); time.sleep(100)
    return 1.0
"""
    ops = verify("0", "ok", "125", "ok", "137", "ok", "segv", "ok", "kill", "ok", "exit", "ok", "close", "ok")
    results = box.run(pkg(source), ops)
    assert errors(results)[1::2] == [None] * 7
    assert errors(results)[::2] == ["crash", "crash", "crash", "crash", "memory", "exception", "crash"]


@docker
def test_output_floods_do_not_reach_the_host(box):
    source = """
def verify(task, response):
    if response == "print":
        for _ in range(200): sys.stdout.write("x" * 1_000_000); sys.stderr.write("y" * 1_000_000)
        os.write(1, b'{"results":[]}')
        print("done", flush=True)
    if response == "doc": raise ValueError("z" * 10_000_000)
    return 1.0
def solve(task): return "x" * 50_000_000
def generate(seed, level): return {"prompt": "p", "meta": {"x": "y" * 300_000}}
"""
    a, b, c, d = box.run(pkg(source), [*verify("print", "doc"), solve_op(TASK), generate_op(1, 1)])
    assert a.value == 1.0
    assert b.error == "exception" and len(b.detail) <= harness.MAX_DETAIL_CHARS
    assert (c.error, d.error) == ("bad_output", "bad_output")


@docker
def test_return_values_are_type_checked(box):
    source = """
import numpy
class F(float): pass
VALUES = dict(nan=float("nan"), inf=float("inf"), true=True, text="1.0", none=None, high=1.5, low=-0.5, list=[1.0],
              big=10**5000, npbool=numpy.bool_(True), np32=numpy.float32(1), complex=1j,
              one=1, half=0.5, np64=numpy.float64(0.5), sub=F(0.5))
def verify(task, response): return VALUES[response]
def solve(task): return task["meta"]["x"]
def generate(seed, level):
    return [{"prompt": "a", "meta": {"t": (1, 2)}}, {"prompt": "a", "meta": {1: 2}}, {"prompt": None, "meta": {}}, {"prompt": "\\ud800", "meta": {}}, None][seed]
"""
    bad = ["nan", "inf", "true", "text", "none", "high", "low", "list", "big", "npbool", "np32", "complex"]
    good = ["one", "half", "np64", "sub"]
    ops = [*verify(*bad, *good), solve_op(TASK), *(generate_op(i, 0) for i in range(5))]
    results = box.run(pkg(source), ops)
    assert errors(results[:12]) == ["bad_output"] * 12
    assert [r.value for r in results[12:16]] == [1.0, 0.5, 0.5, 0.5]
    assert results[16].error == "bad_output"
    assert results[17].value == {"prompt": "a", "meta": {"t": [1, 2]}}
    assert errors(results[18:]) == ["bad_output"] * 4


@docker
def test_verify_cannot_see_state_left_by_other_kinds(box):
    source = r"""
STATE = []
def leave(what):
    STATE.append(what)
    for d in ("/tmp", "/dev/shm"):
        try:
            os.makedirs(f"{d}/a/b", exist_ok=True)
            open(f"{d}/{what}", "w").write(what); os.symlink("/etc", f"{d}/link-{what}")
        except OSError: pass
def solve(task): leave("solve"); return "42"
def generate(seed, level): leave("generate"); return {"prompt": "p", "meta": {}}
def verify(task, response):
    found = STATE + os.listdir("/tmp") + os.listdir("/dev/shm")
    if found: raise RuntimeError(repr(found))
    if "used" in task["meta"]: raise RuntimeError("task mutated by an earlier op")
    task["meta"]["used"] = True
    return 1.0
"""
    results = box.run(pkg(source), [solve_op(TASK), generate_op(1, 1), *verify("a", "b"), solve_op(TASK), *verify("a")])
    assert [r.detail for r in results] == [""] * 6 and all(r.ok for r in results)


@docker
def test_child_cannot_reach_the_parent(box):
    source = r"""
import ctypes, struct
def verify(task, response):
    if response == "signals":
        for s in range(1, 65):
            try: os.kill(1, s)
            except (OSError, ValueError): pass
        return 1.0
    if response == "proc":
        hits = []
        for path in ("mem", "fd/1", "fd/0", "environ", "maps"):
            for mode in ("rb", "wb"):
                try: open(f"/proc/1/{path}", mode, buffering=0); hits.append((path, mode))
                except OSError: pass
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.ptrace(16, 1, 0, 0) == 0: hits.append("ptrace")
        fds = sorted(int(f) for f in os.listdir("/proc/self/fd"))
        hits += [os.readlink(f"/proc/self/fd/{f}") for f in fds if f not in (0, 1, 2, 10, 11, 12) and os.path.exists(f"/proc/self/fd/{f}")]
        if hits: raise RuntimeError(repr(hits))
        return 1.0
    frames = {"garbage": b"\xff" * 5000, "short": b"\0\0", "huge": struct.pack(">I", 2**32 - 1) + b"x" * 100,
              "notjson": struct.pack(">I", 3) + b"abc", "nan": struct.pack(">I", 10) + b'["ok",NaN]',
              "true": struct.pack(">I", 11) + b'["ok",true]', "nested": struct.pack(">I", 200_000) + b"[" * 200_000,
              "status": struct.pack(">I", 12) + b'["admin",[]]', "two": (struct.pack(">I", 10) + b'["ok",1.0]') * 2}
    if response in frames:
        os.write(11, frames[response]); time.sleep(100)
    return 0.5
"""
    hostile = ["garbage", "short", "huge", "notjson", "nan", "true", "nested", "status", "two"]
    results = box.run(pkg(source), [*verify("signals", "proc", *(x for h in hostile for x in (h, "ok"))), generate_op(3, 0), solve_op(TASK)])
    assert [(r.value, r.detail) for r in results[:2]] == [(1.0, "")] * 2
    # A well-formed forgery costs its author the next op too: the child is still asleep.
    assert errors(results[3:20:2]) == [None] * 5 + ["timeout"] + [None] * 3
    got = dict(zip(hostile, errors(results[2:20:2])))
    assert got == {"garbage": "crash", "short": "timeout", "huge": "crash", "notjson": "crash", "nan": "crash",
                   "true": "bad_output", "nested": "crash", "status": "crash", "two": "crash"}  # fmt: skip
    assert results[20].value["prompt"] == "3" and results[21].value == "s"


@docker
@pytest.mark.parametrize(
    "source",
    ["def f(:", "import nonexistent", "raise SystemExit", "os._exit(0)", "x = bytearray(10**12)", "verify = None; generate = 3; del solve"],
)
def test_load_failures(box, source):
    results = box.run(pkg(source), [generate_op(1, 0), *verify("a", "b"), solve_op(TASK)])
    assert errors(results) == ["load_error"] * 4
    assert all(r.detail for r in results)


@docker
def test_load_has_its_own_budget(box):
    slow = pkg("time.sleep(3)")
    assert box.run(slow, [generate_op(4, 0)])[0].value["prompt"] == "4"
    started = time.time()
    results = box.run(pkg("while True: pass"), verify("a", "b", "c"))
    assert errors(results) == ["load_error"] * 3 and time.time() - started < 40


@docker
def test_hash_seed_and_libraries_are_fixed(box):
    source = """
import networkx, numpy, sympy
def solve(task):
    return repr([hash("gymforge"), list({"a", "b", "c", "d"}), numpy.__version__, sympy.__version__, networkx.__version__])
"""
    first, second = (box.run(pkg(source), [solve_op(TASK)])[0] for _ in range(2))
    assert first.ok and first.value == second.value


@docker
def test_run_budget_returns_partial_results():
    r = DockerRunner(max_run_s=5)
    source = "def verify(task, response):\n    if response == 'loop':\n        while True: pass\n    return 1.0"
    started = time.time()
    results = r.run(pkg(source), verify("ok", *["loop"] * 50))
    assert results[0].value == 1.0 and errors(results[1:]) == ["timeout"] * 50
    assert "budget" in results[-1].detail and time.time() - started < 40


@docker
def test_host_deadline_kills_the_container(box, monkeypatch):
    monkeypatch.setattr(runner, "STARTUP_SLACK_S", -22.0)
    source = "def solve(task):\n    while True: pass"
    assert errors(box.run(pkg(source), [solve_op(TASK)])) == ["timeout"]


@docker
def test_large_batch(box):
    source = """
import re
def verify(task, response):
    m = re.fullmatch(r"\\s*(-?\\d+)\\s*", response)
    return 1.0 if m and int(m[1][:50]) == task["meta"]["answer"] else 0.0
"""
    tasks = [{"prompt": f"task {i} " + "é" * 1500, "meta": {"answer": i}} for i in range(64)]
    probes = [*map(str, range(41)), "x" * 65_536, "9" * 65_536, "\u200b" * 1000, ""]
    ops = [verify_op(t, p) for t in tasks for p in probes]
    started = time.time()
    results = box.run(pkg(source), ops)
    elapsed = time.time() - started
    print(f"\n{len(ops)} verify ops in {elapsed:.1f} s")
    assert len(ops) == 2880 and all(r.ok for r in results)
    assert [r.value for r in results] == [float(p == str(t["meta"]["answer"])) for t in tasks for p in probes]
    assert elapsed < 30


@docker
def test_no_container_is_left_behind(box):
    out = subprocess.run([box.docker, "ps", "-aq", "--filter", f"name=^gymforge-{os.getpid()}-"], capture_output=True, text=True)
    assert out.stdout.strip() == ""


def test_a_budget_covers_all_calls_of_a_job():
    from gymforge.ep.spec import OpResult
    from gymforge.sandbox.metered import Metered, metered

    class Fake:
        secure, max_run_s, seen = True, 600.0, []

        def run(self, package, ops):
            self.seen.append(self.max_run_s)
            return [OpResult(True, 1, ms=50_000)]

    fake = Fake()
    runner = metered(fake, {"limits": {"package_s": 120}}, "package_s")
    for _ in range(4):
        runner.run(None, [None])
    assert fake.seen == [120, 70, 20, 1] and fake.max_run_s == 600
    assert metered(fake, {}, "package_s") is fake
    assert isinstance(runner, Metered) and metered(runner, {"limits": {"claim_s": 1}}, "claim_s") is runner
