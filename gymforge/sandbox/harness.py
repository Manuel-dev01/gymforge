"""In-sandbox entrypoint: one JSON request on stdin, one JSON response on stdout.

Standalone (stdlib only) because it is copied into the image. The parent never
executes package code. Each op kind runs in its own child, reached over a pair
of pipes; whatever a child sends back is treated as hostile input.

Request:  {"files": {name: text}, "blobs": [json text, ...], "budget_s": float,
           "load_timeout_s": float,
           "ops": [["generate", seed, level] | ["verify", task, response] | ["solve", task]]}
          where task and response are indices into blobs.
Response: {"results": [[ok, value, error, detail, ms], ...]} in op order.

Two ways to start children: fork (``--container``, Linux, harness is PID 1) and
spawning a new interpreter (anywhere, development only, no isolation).
"""

import json
import math
import os
import re
import signal
import struct
import subprocess
import sys
import threading
import time

# Mirrors gymforge/ep/spec.py; tests assert they agree.
OP_TIMEOUT_S = {"generate": 1.0, "verify": 2.0, "solve": 10.0}
MAX_PROMPT_CHARS = 16_000
MEMORY_MB = 512

LOAD_TIMEOUT_S = 15.0
MAX_VALUE_BYTES = 256 * 1024  # one op's serialized return value
MAX_TOTAL_BYTES = 64 * 1024 * 1024  # all return values of one run
MAX_DETAIL_CHARS = 200
MAX_DEPTH = 64  # of a returned value
# Below the cgroup limit, so hogs see MemoryError instead of the OOM killer.
ADDRESS_SPACE_BYTES = (MEMORY_MB - 32) * 1024 * 1024

# verify goes first, so that even a child that finds some way to leave state
# behind (tmpfs, SysV shm) has nothing from solve() to leave for it.
KIND_ORDER = ("verify", "generate", "solve")
ERRORS = ("timeout", "exception", "bad_output", "memory", "crash", "load_error")

_LEN = struct.Struct(">I")


# --- output validation (parent, and again on the host) ----------------------


def _no_constant(name):
    raise ValueError(f"{name} is not allowed")


def check_value(kind, value):
    """Return the value in OpResult's documented form, or raise ValueError."""
    if kind == "verify":
        # An int is an acceptable float; True is not.
        if type(value) not in (int, float):
            raise ValueError(f"verify returned {type(value).__name__}, not float")
        if not (math.isfinite(value) and 0 <= value <= 1):
            raise ValueError("verify returned a score outside [0, 1]")
        return float(value) + 0.0  # also turns -0.0 into 0.0
    if kind == "solve":
        if type(value) is not str:
            raise ValueError(f"solve returned {type(value).__name__}, not str")
    else:
        if type(value) is not dict or set(value) != {"prompt", "meta"}:
            raise ValueError('generate must return {"prompt": str, "meta": dict}')
        if type(value["prompt"]) is not str or type(value["meta"]) is not dict:
            raise ValueError('generate must return {"prompt": str, "meta": dict}')
        if len(value["prompt"]) > MAX_PROMPT_CHARS:
            raise ValueError(f"prompt exceeds {MAX_PROMPT_CHARS} characters")
    _check_shape(value)
    # Rejects lone surrogates and floats such as 1e999 that parsed as inf.
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value


def _check_shape(value, depth=MAX_DEPTH):
    """Bound nesting, and refuse keys json.dumps would silently turn into strings."""
    if isinstance(value, dict):
        if not all(isinstance(key, str) for key in value):
            raise ValueError("dict keys must be strings")
        value = value.values()
    elif not isinstance(value, (list, tuple)):
        return
    if not depth:
        raise ValueError(f"nested deeper than {MAX_DEPTH}")
    for item in value:
        _check_shape(item, depth - 1)


def clean_detail(text):
    text = text if type(text) is str else ""
    return "".join(c if " " <= c <= "~" else "?" for c in text[:MAX_DETAIL_CHARS])


# --- child: the only code that touches env.py --------------------------------


def _read_exact(fd, n):
    parts = []
    while n:
        part = os.read(fd, min(n, 1 << 20))
        if not part:
            os._exit(0)
        parts.append(part)
        n -= len(part)
    return b"".join(parts)


def _read_frame(fd):
    return _read_exact(fd, _LEN.unpack(_read_exact(fd, 4))[0])


def _write_all(fd, data):
    view = memoryview(data)
    while view:
        view = view[os.write(fd, view) :]


def _pack(status, body):
    return json.dumps([status, body], allow_nan=False).encode()


def _reply(fd, data):
    _write_all(fd, _LEN.pack(len(data)) + data)


def _limits(cpu_s):
    try:
        import resource as r
    except ImportError:
        return
    for name, value in (
        ("RLIMIT_AS", ADDRESS_SPACE_BYTES),
        ("RLIMIT_CPU", cpu_s),
        ("RLIMIT_NOFILE", 64),
        ("RLIMIT_FSIZE", 1024 * 1024),
        ("RLIMIT_CORE", 0),
        ("RLIMIT_NPROC", 0),  # no processes or threads at all
    ):
        r.setrlimit(getattr(r, name), (value, value))


def _describe(e):
    try:
        return f"{type(e).__name__}: {e}"[:MAX_DETAIL_CHARS]
    except BaseException:
        return "exception"


def child_main(rfd, wfd):
    """Serve ops of a single kind until the parent kills us."""
    hello = json.loads(_read_frame(rfd))
    kind = hello["kind"]
    _limits(hello["cpu_s"])
    sys.setrecursionlimit(1000)
    try:
        module = type(sys)("env")
        sys.modules["env"] = module  # dataclasses looks its module up here
        # Compiling text, not bytes: a coding cookie must not change what
        # static_check saw.
        exec(compile(hello["source"], "env.py", "exec"), module.__dict__)
        fn = getattr(module, kind)
        if not callable(fn):
            raise TypeError(f"{kind} is not callable")
    except BaseException as e:
        return _reply(wfd, _pack("load_error", _describe(e)))
    _reply(wfd, _pack("ready", ""))
    while True:
        args = json.loads(_read_frame(rfd))  # a fresh copy of the task every time
        try:
            value = fn(*args)
        except MemoryError:
            reply = _pack("memory", "MemoryError")
        except BaseException as e:
            reply = _pack("exception", _describe(e))
        else:
            try:
                _check_shape(value)
                reply = _pack("ok", value)
                if len(reply) > MAX_VALUE_BYTES:
                    raise ValueError(f"return value exceeds {MAX_VALUE_BYTES} bytes")
            except MemoryError:
                reply = _pack("memory", "MemoryError")
            except BaseException as e:
                reply = _pack("bad_output", _describe(e))
        value = None
        _reply(wfd, reply)


# --- parent: channels to a child ----------------------------------------------


class ChildTimeout(Exception):
    pass


class ChildGone(Exception):
    """The child exited or closed its pipe."""


class ChildGarbage(Exception):
    """The child broke the protocol."""


class ForkChild:
    """A forked child, driven with non-blocking pipes."""

    gone = False

    def __init__(self):
        import select

        child_r, self.w = os.pipe()
        self.r, child_w = os.pipe()
        self.pid = os.fork()
        if self.pid == 0:
            try:
                self._become_child(child_r, child_w)
            finally:
                os._exit(0)
        os.close(child_r)
        os.close(child_w)
        os.set_blocking(self.r, False)
        os.set_blocking(self.w, False)
        self.buf = bytearray()
        self.poll_r, self.poll_w = select.poll(), select.poll()
        self.poll_r.register(self.r, select.POLLIN)
        self.poll_w.register(self.w, select.POLLOUT)

    @staticmethod
    def _become_child(child_r, child_w):
        null = os.open(os.devnull, os.O_RDWR)
        # Park the pipes above the range being rewritten.
        r, w, null = (os.dup2(fd, 10 + i) for i, fd in enumerate((child_r, child_w, null)))
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        os.closerange(3, 10)
        os.closerange(12, 4096)
        # Volunteer for the OOM killer, so that it never picks the parent.
        # Needs to be dumpable to own its /proc entries.
        _prctl_dumpable(1)
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("1000")
        child_main(r, w)

    def _wait(self, poller, deadline):
        left = deadline - time.monotonic()
        if left <= 0 or not poller.poll(math.ceil(left * 1000)):
            raise ChildTimeout

    def send(self, data, deadline):
        view = memoryview(_LEN.pack(len(data)) + data)
        while view:
            try:
                view = view[os.write(self.w, view[: 1 << 16]) :]
            except BlockingIOError:
                self._wait(self.poll_w, deadline)
            except BrokenPipeError:
                raise ChildGone from None

    def _fill(self, n, deadline):
        while len(self.buf) < n:
            try:
                part = os.read(self.r, 1 << 16)
            except BlockingIOError:
                self._wait(self.poll_r, deadline)
                continue
            if not part:
                raise ChildGone
            self.buf += part

    def recv(self, deadline):
        self._fill(4, deadline)
        size = _LEN.unpack(self.buf[:4])[0]
        if size > MAX_VALUE_BYTES:
            raise ChildGarbage
        self._fill(4 + size, deadline)
        if len(self.buf) != 4 + size:
            raise ChildGarbage  # more than one reply to one request
        data = bytes(self.buf[4:])
        self.buf.clear()
        return data

    def close(self):
        """Kill the child and everything it started; return its wait status or None."""
        status = None
        for _ in range(20):  # a child that just closed its pipe is usually exiting
            pid, st = os.waitpid(self.pid, os.WNOHANG)
            if pid:
                status = st
                break
            if not self.gone:
                break
            time.sleep(0.005)
        if status is None:
            os.kill(self.pid, signal.SIGKILL)
        if os.getpid() == 1:
            # Everything else in this PID namespace descends from the child.
            try:
                os.kill(-1, signal.SIGKILL)
            except ProcessLookupError:
                pass
        while True:
            try:
                os.waitpid(-1, 0)
            except ChildProcessError:
                break
        os.close(self.r)
        os.close(self.w)
        _wipe("/tmp")
        _wipe("/dev/shm")
        return status


class SpawnChild:
    """A child in a new interpreter, driven with threads (Windows pipes cannot be polled)."""

    gone = False

    def __init__(self):
        import queue

        self.proc = subprocess.Popen(
            [sys.executable, "-sP", os.path.abspath(__file__), "--child"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        self.replies, self.requests = queue.Queue(maxsize=4), queue.Queue()
        self.empty = queue.Empty
        for target in (self._reader, self._writer):
            threading.Thread(target=target, daemon=True).start()

    def _reader(self):
        fd = self.proc.stdout.fileno()
        try:
            while True:
                head = self._read(fd, 4)
                size = _LEN.unpack(head)[0]
                if size > MAX_VALUE_BYTES:
                    return self.replies.put(ChildGarbage())
                self.replies.put(self._read(fd, size))
        except (OSError, ChildGone):
            self.replies.put(ChildGone())

    @staticmethod
    def _read(fd, n):
        parts = []
        while n:
            part = os.read(fd, n)
            if not part:
                raise ChildGone
            parts.append(part)
            n -= len(part)
        return b"".join(parts)

    def _writer(self):
        try:
            while (data := self.requests.get()) is not None:
                _write_all(self.proc.stdin.fileno(), _LEN.pack(len(data)) + data)
        except OSError:
            pass  # the reader reports the death

    def send(self, data, deadline):
        if not self.replies.empty():
            raise ChildGarbage
        self.requests.put(data)

    def recv(self, deadline):
        try:
            item = self.replies.get(timeout=max(0.0, deadline - time.monotonic()))
        except self.empty:
            raise ChildTimeout from None
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        status = None
        if self.gone:
            try:
                status = self.proc.wait(0.2)
            except subprocess.TimeoutExpired:
                pass
        self.proc.kill()
        self.proc.wait()
        self.requests.put(None)
        return None if status is None else (-status if status < 0 else (status & 0xFF) << 8)


def _wipe(root):
    """Best effort; KIND_ORDER is what verify()'s isolation rests on."""
    import shutil

    try:
        for entry in os.scandir(root):
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                os.unlink(entry.path)
    except (OSError, RecursionError):
        pass


def _prctl_dumpable(flag):
    import ctypes

    if ctypes.CDLL(None, use_errno=True).prctl(4, flag, 0, 0, 0) != 0:
        raise OSError("prctl(PR_SET_DUMPABLE) failed")


# --- parent: scheduling ---------------------------------------------------------


def _parse_reply(data):
    try:
        reply = json.loads(data.decode("utf-8"), parse_constant=_no_constant)
        status, body = reply
        if type(status) is not str:
            raise ValueError
        return status, body
    except (ValueError, TypeError, RecursionError):
        raise ChildGarbage from None


def _death(status):
    """(error, detail) for a child that went away on its own."""
    if status is None:
        return "crash", "closed its pipe"
    code = os.waitstatus_to_exitcode(status) if os.name != "nt" else status >> 8
    if code == -getattr(signal, "SIGKILL", 9):
        return "memory", "killed by the kernel, most likely out of memory"
    if code == -getattr(signal, "SIGXCPU", 24):
        return "timeout", "CPU limit"
    return "crash", f"killed by signal {-code}" if code < 0 else f"exited with status {code}"


class Session:
    """Runs all ops of one kind, restarting the child whenever it misbehaves."""

    def __init__(self, make_child, kind, source, n_ops, stop_at, load_timeout_s):
        self.make_child, self.kind, self.stop_at = make_child, kind, stop_at
        self.load_timeout_s = load_timeout_s
        cpu_s = math.ceil(load_timeout_s + n_ops * OP_TIMEOUT_S[kind]) + 5
        self.hello = json.dumps({"kind": kind, "source": source, "cpu_s": cpu_s}).encode()
        self.child = None
        self.load_error = None

    def close(self):
        if self.child is not None:
            child, self.child = self.child, None
            return child.close()

    def _exchange(self, data, timeout_s):
        """Send one frame and return (status, body); the child is dead unless it behaved."""
        deadline = min(time.monotonic() + timeout_s, self.stop_at)
        try:
            self.child.send(data, deadline)
            return _parse_reply(self.child.recv(deadline))
        except ChildTimeout:
            self.close()
            return "timeout", f"exceeded {timeout_s:g} s"
        except ChildGarbage:
            self.close()
            return "crash", "wrote garbage to the result pipe"
        except ChildGone:
            self.child.gone = True
            return _death(self.close())

    def _ensure_loaded(self):
        if self.child is not None or self.load_error is not None:
            return
        self.child = self.make_child()
        status, detail = self._exchange(self.hello, self.load_timeout_s)
        if status != "ready":
            self.load_error = clean_detail(detail if status == "load_error" else f"{status}: {detail}")
            self.close()

    def run(self, args):
        """Return [ok, value, error, detail, ms]."""
        if time.monotonic() >= self.stop_at:
            return [False, None, "timeout", "run budget exhausted", 0.0]
        self._ensure_loaded()
        if self.load_error is not None:
            return [False, None, "load_error", self.load_error, 0.0]
        start = time.perf_counter()
        status, body = self._exchange(args, OP_TIMEOUT_S[self.kind])
        ms = round((time.perf_counter() - start) * 1000, 3)
        if status == "ok":
            try:
                return [True, check_value(self.kind, body), None, "", ms]
            except (ValueError, RecursionError, OverflowError) as e:
                status, body = "bad_output", str(e)
        if status not in ERRORS:
            self.close()
            status, body = "crash", "wrote garbage to the result pipe"
        elif status == "memory":
            self.close()  # a heap that just ran out is not a fair start for the next op
        return [False, None, status, clean_detail(body), ms]


def _encode_args(op, blobs):
    if op[0] == "generate":
        return json.dumps(op[1:]).encode()
    return ("[" + ",".join(blobs[i] for i in op[1:]) + "]").encode()


def _preload(source):
    """Import the trusted heavy libraries before forking, so restarts are cheap."""
    import importlib

    for name in sorted(set(re.findall(r"^[ \t]*(?:import|from)[ \t]+(numpy|sympy|networkx)\b", source, re.M))):
        importlib.import_module(name)


def serve(request, make_child):
    source, blobs, ops = request["files"]["env.py"], request["blobs"], request["ops"]
    stop_at = time.monotonic() + request["budget_s"]
    results = [None] * len(ops)
    room = MAX_TOTAL_BYTES
    for kind in KIND_ORDER:
        indices = [i for i, op in enumerate(ops) if op[0] == kind]
        if not indices:
            continue
        session = Session(make_child, kind, source, len(indices), stop_at, request["load_timeout_s"])
        for i in indices:
            result = session.run(_encode_args(ops[i], blobs))
            text = json.dumps(result, allow_nan=False)
            if len(text) > room:
                text = json.dumps([False, None, "bad_output", "run output budget exhausted", result[4]])
            room -= len(text)
            results[i] = text
        session.close()
    return '{"results":[' + ",".join(results) + "]}"


def main(argv):
    if argv == ["--child"]:
        r, w = os.dup(0), os.dup(1)
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        if os.name == "nt":
            import msvcrt

            for fd in (r, w):
                msvcrt.setmode(fd, os.O_BINARY)
        return child_main(r, w)
    in_container = argv == ["--container"]
    if in_container:
        # Children share our uid. PID 1 ignores their default-action signals;
        # being non-dumpable keeps them out of /proc/1/mem and /proc/1/fd.
        if os.getpid() != 1:
            raise SystemExit("--container requires being PID 1")
        _prctl_dumpable(0)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    request = json.loads(sys.stdin.buffer.read())
    if in_container:
        _preload(request["files"]["env.py"])
    response = serve(request, ForkChild if in_container else SpawnChild)
    sys.stdout.buffer.write(response.encode())
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
