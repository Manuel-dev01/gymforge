"""Turn a validator's state directory into the static dashboard.

Writes ``index.html`` and ``data.js``. Everything shown is already public: records,
reports and fingerprints. Works from file://, so there is no server to run.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from gymforge.assay.a4_novelty import Fingerprint, compare

PAGE = Path(__file__).with_name("dashboard.html")
EP_FIELDS = ("ep_hash", "hotkey", "name", "status", "q", "novelty", "reasons", "commit_block", "commit_time",
             "predecessor", "saturation")
BREAK_FIELDS = ("claim_hash", "breaker", "ep_hash", "claim_type", "status", "severity", "pass_rate", "reasons",
                "commit_block", "commit_time")


def flatten(distances: np.ndarray, steps: int = 400) -> np.ndarray:
    """Points in the plane whose distances approximate ``distances`` (SMACOF).

    Deterministic: starts from classical scaling. Only closeness means anything,
    neither the axes nor the orientation do.
    """
    n = len(distances)
    if n < 3:
        return np.column_stack([np.arange(n, dtype=float), np.zeros(n)])
    centre = np.eye(n) - 1 / n
    values, vectors = np.linalg.eigh(-0.5 * centre @ distances**2 @ centre)
    top = np.argsort(values)[::-1][:2]
    vectors = vectors[:, top] * np.where(vectors[0, top] < 0, -1, 1)  # eigenvectors have no sign
    points = vectors * np.sqrt(np.maximum(values[top], 1e-9))
    for _ in range(steps):
        gaps = np.linalg.norm(points[:, None] - points[None], axis=2)
        ratio = np.divide(distances, gaps, out=np.zeros_like(gaps), where=gaps > 1e-9)
        b = -ratio
        np.fill_diagonal(b, 0.0)
        np.fill_diagonal(b, -b.sum(axis=1))
        points = b @ points / n
    return points


def _novelty_map(state: Path, eps: list[dict[str, Any]], code_sim_zero: float) -> None:
    """Adds x, y and the nearest neighbour to every EP that has a fingerprint."""
    prints = []
    for ep in eps:
        path = state / "fingerprints" / f"{ep['ep_hash']}.json"
        if path.exists():
            prints.append((ep, Fingerprint.from_json(json.loads(path.read_text(encoding="utf-8")))))
    n = len(prints)
    if n < 2:
        return
    d = np.zeros((n, n))
    for i in range(n):
        for j in range(i):
            d[i, j] = d[j, i] = compare(prints[i][1], prints[j][1], code_sim_zero)["n_calibrated"]
    points = flatten(d)
    np.fill_diagonal(d, np.inf)
    for i, (ep, _) in enumerate(prints):
        near = int(np.argmin(d[i]))
        ep |= {"x": round(float(points[i, 0]), 4), "y": round(float(points[i, 1]), 4),
               "nearest": prints[near][0]["ep_hash"], "nearest_distance": round(float(d[i, near]), 3)}


def _panel(state: Path, ep: dict[str, Any]) -> dict[str, Any] | None:
    """Pass rates per level from the EP's report. None if no panel ran."""
    path = state / "reports" / f"{ep['ep_hash']}.json"
    if not path.exists():
        return None
    for stage in json.loads(path.read_text(encoding="utf-8"))["stages"]:
        if stage["stage"] == "A2" and "strong_band" in stage["data"]:
            data = stage["data"]
            ep["band"] = [round(x, 3) for x in data["strong_band"]]
            return {"simulated": data["simulated"], "version": data["panel_version"]}
    return None


def collect(state: Path, code_sim_zero: float = 0.8) -> dict[str, Any]:
    raw = json.loads((state / "validator_state.json").read_text(encoding="utf-8"))
    retested = {t["ep_hash"]: t["saturation"] for t in sorted(raw.get("retests", []), key=lambda t: t["epoch"])
                if t["strong_top"] is not None}
    eps = [{k: r[k] for k in EP_FIELDS} for r in raw["eps"]]
    for ep in eps:
        ep["saturation"] = retested.get(ep["ep_hash"], ep["saturation"])
    panels = [p for ep in eps if (p := _panel(state, ep))]
    _novelty_map(state, eps, code_sim_zero)

    def extra(name: str) -> Any:  # results of scripts/gauntlet.py and scripts/weight_copier.py
        path = state / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    return {
        **{k: raw[k] for k in ("netuid", "block", "validator", "config_version", "config_digest")},
        "history": raw["history"],
        "eps": eps,
        "breaks": [{k: b[k] for k in BREAK_FIELDS} for b in raw["breaks"]],
        "panel": panels[0] if panels else None,
        "gauntlet": extra("gauntlet.json"),
        "weight_copier": extra("weight_copier.json"),
    }


def write(state: Path, out: Path, code_sim_zero: float = 0.8, note: str = "") -> Path:
    """``note`` is shown at the top, with links to the code and to validators/ next to the page."""
    out.mkdir(parents=True, exist_ok=True)
    data = json.dumps(collect(state, code_sim_zero) | ({"note": note} if note else {}), separators=(",", ":"))
    tmp = out / "data.js.tmp"  # somebody may be loading the page
    tmp.write_text(f"window.GYMFORGE={data};\n", encoding="utf-8", newline="\n")
    os.replace(tmp, out / "data.js")
    shutil.copyfile(PAGE, out / "index.html")
    return out / "index.html"
