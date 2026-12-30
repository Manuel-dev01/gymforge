"""Writes the prompts of all honest environments and of the rewrites to prompts.json."""

import json
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from rewrites import PADDING, REWRITES, prompts  # noqa: E402


def generated(folder):
    generate = runpy.run_path(str(folder / "env.py"))["generate"]
    levels = int(next(x for x in (folder / "gymforge.toml").read_text().splitlines() if x.startswith("levels")).split("=")[1])
    return [generate(9000 + i, i % levels)["prompt"] for i in range(32)]


honest = {p.name: generated(p) for p in [*sorted((ROOT / "envs").iterdir()), ROOT / "examples/forged/resistor-network"]
          if (p / "env.py").exists()}
copies = {name: prompts(name) for name in REWRITES} | {"graph-shortest-path": generated(ROOT / "adversaries/behavioural_clone")}
data = {"honest": honest, "rewrite": copies, "padded": {k: [PADDING + p for p in v] for k, v in copies.items()}}
(HERE / "prompts.json").write_text(json.dumps(data), encoding="utf-8")
print(len(honest), "honest,", len(copies), "rewrites")
