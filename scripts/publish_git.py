"""Serve ``public/`` from a branch of the public GitHub repo, for a fleet without a web server.

    python scripts/publish_git.py public                     # keeps going, looks every 60 s
    base_url for the fleet: https://raw.githubusercontent.com/OWNER/REPO/testnet-data

Works in its own clone, so the checkout you develop in is never touched. Only adds and updates
files: a URL that a miner has revealed must stay valid. Packages and claims go out at once,
validators' reports every --reports-every seconds, to keep the number of commits down.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import time
from pathlib import Path

AT_ONCE = ("ep", "claims")


def git(clone: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, timeout=120)
    if done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def prepare(clone: Path, remote: str, branch: str) -> None:
    if not (clone / ".git").exists():
        clone.mkdir(parents=True, exist_ok=True)
        git(clone, "init", "-q")
        git(clone, "remote", "add", "origin", remote)
        git(clone, "config", "core.autocrlf", "false")  # packages are hashed byte by byte
    if git(clone, "ls-remote", "--heads", "origin", branch):
        git(clone, "fetch", "-q", "--depth", "1", "origin", branch)
        git(clone, "checkout", "-q", "-f", "-B", branch, "FETCH_HEAD")
    else:
        git(clone, "checkout", "-q", "--orphan", branch)


def sync(source: Path, clone: Path, branch: str, reports: bool) -> int:
    """Copy what is new, commit and push. Returns how many files changed."""
    for path in sorted(p for p in source.rglob("*") if p.is_file()):
        rel = path.relative_to(source)
        if rel.parts[0] not in AT_ONCE and not reports:
            continue
        if path.suffix in (".tmp", ".lock") or path.is_symlink():
            continue
        target = clone / rel
        if target.exists() and target.read_bytes() == path.read_bytes():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    git(clone, "add", "-A")
    changed = git(clone, "status", "--porcelain").splitlines()
    if changed:
        git(clone, "commit", "-q", "-m", f"data: {len(changed)} files")
    # Also pushes a commit that an earlier, failed push left behind.
    if changed or git(clone, "rev-list", "--count", branch, "--not", "--remotes") != "0":
        git(clone, "push", "-q", "-u", "origin", branch)
    return len(changed)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", type=Path)
    ap.add_argument("--branch", default="testnet-data")
    ap.add_argument("--remote", default="", help="default: origin of this checkout")
    ap.add_argument("--clone", type=Path, default=Path("runs/publish"))
    ap.add_argument("--interval", type=float, default=60)
    ap.add_argument("--reports-every", type=float, default=900)
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()
    if a.branch in ("main", "master"):
        raise SystemExit("use a branch of its own")
    prepare(a.clone, a.remote or git(Path("."), "remote", "get-url", "origin"), a.branch)
    last = float("-inf")
    while True:
        due = time.monotonic() - last >= a.reports_every
        try:
            n = sync(a.source, a.clone, a.branch, due)
            last = time.monotonic() if due else last
            if n:
                print(f"{time.strftime('%H:%M:%S')} pushed {n} files", flush=True)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            print(f"{time.strftime('%H:%M:%S')} will try again: {exc}", flush=True)
            if a.once:
                raise SystemExit(1) from exc
        if a.once:
            return
        time.sleep(a.interval)


if __name__ == "__main__":
    main()
