"""Attacker 6: one person, many hotkeys, each submitting a cheap junk EP.

The junk is what floods look like in practice: lightly edited copies of other
people's EPs, checkers that accept anything, and generators with a single task.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from gymforge.neurons.smith_miner import submit

ROOT = Path(__file__).resolve().parents[1]
ONE_TASK = '''"""The same question every time."""


def generate(seed: int, level: int) -> dict:
    return {"prompt": f"What is {LEVEL + 40} plus {LEVEL + 41}?\\nAnswer: <integer>", "meta": {}}


def solve(task: dict) -> str:
    return str(2 * LEVEL + 81)


def verify(task: dict, response: str) -> float:
    return 1.0 if str(response).split(":")[-1].strip() == solve(task) else 0.0
'''


def junk(out: Path, i: int, victims: list[str]) -> Path:
    """Write junk package number ``i`` and return its directory."""
    kind = i % 4
    source = ROOT / ("adversaries/always_true" if kind in (0, 3) else f"envs/{victims[i % len(victims)]}")
    target = out / f"sybil-{i}"
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
    code = (source / "env.py").read_text(encoding="utf-8")
    if kind == 1:
        code += f"\nREVISION = {i}\n"
    elif kind == 2:  # rename the helpers and constants, keep the logic
        for name in sorted(set(re.findall(r"^(?:def )?(_\w+|[A-Z_]{4,})\b", code, re.M))):
            code = re.sub(rf"(?<![\w.]){name}\b", f"{name}_{i}", code)
    elif kind == 3:
        code = ONE_TASK.replace("LEVEL", str(i))
    else:
        code += f"\nREVISION = {i}\n"
    (target / "env.py").write_text(code, encoding="utf-8", newline="\n")
    toml = (source / "gymforge.toml").read_text(encoding="utf-8")
    toml = re.sub(r'^name = ".*"$', f'name = "sybil-{i}"', toml, flags=re.M)
    (target / "gymforge.toml").write_text(toml, encoding="utf-8", newline="\n")
    return target


async def attack(chain: Any, wallets: list[Any], publisher: Any, out: Path, victims: list[str]) -> list[str]:
    """One junk EP per hotkey. Returns the EP hashes."""
    return [(await submit(chain, w, junk(out, i, victims), publisher)).ep_hash for i, w in enumerate(wallets)]
