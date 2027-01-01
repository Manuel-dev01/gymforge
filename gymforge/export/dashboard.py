"""Turn a validator's state directory into the static dashboard, or into the whole website.

Writes ``data.js`` next to either one page (``index.html``) or the pages in ``site/``, with the
dashboard as ``dashboard.html``. Everything shown is already public: records, reports, packages
and fingerprints. Works from file://, so there is no server to run.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

import numpy as np

from gymforge.assay.a4_novelty import Fingerprint, compare
from gymforge.ep.loader import load_tar
from gymforge.ep.spec import EPError

PAGE = Path(__file__).with_name("dashboard.html")
SITE = Path(__file__).with_name("site")
EP_FIELDS = ("ep_hash", "hotkey", "name", "status", "q", "novelty", "reasons", "commit_block", "commit_time",
             "predecessor", "saturation", "reveal_time", "decided_block", "url")
BREAK_FIELDS = ("claim_hash", "breaker", "ep_hash", "claim_type", "status", "severity", "pass_rate", "reasons",
                "commit_block", "commit_time", "decided_block")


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
    refused = np.array([ep["status"] == "rejected" for ep, _ in prints])
    for i, (ep, _) in enumerate(prints):
        # A live environment is compared with its live neighbours, not with a refused copy of one.
        row = d[i] if ep["status"] == "rejected" else np.where(refused, np.inf, d[i])
        near = int(np.argmin(row if np.isfinite(row).any() else d[i]))
        ep |= {"x": round(float(points[i, 0]), 4), "y": round(float(points[i, 1]), 4),
               "nearest": prints[near][0]["ep_hash"], "nearest_distance": round(float(d[i, near]), 3)}


def _panel(state: Path, ep: dict[str, Any]) -> dict[str, Any] | None:
    """Adds which tests passed and, if a panel ran, the pass rates per level. Returns the panel."""
    path = state / "reports" / f"{ep['ep_hash']}.json"
    if not path.exists():
        return None
    stages = json.loads(path.read_text(encoding="utf-8"))["stages"]
    ep["tests"] = {s["stage"]: s["passed"] for s in stages}
    for stage in stages:
        if stage["stage"] == "A1" and "probes" in stage["data"]:
            ep["junk"] = sum(p["kind"] == "reject" and p["n"] > 0 for p in stage["data"]["probes"].values())
    for stage in stages:
        if stage["stage"] == "A2" and "strong_band" in stage["data"]:
            data = stage["data"]
            ep["band"] = [round(x, 3) for x in data["strong_band"]]
            return {"simulated": data["simulated"], "version": data["panel_version"]}
    return None


def _manifest(state: Path, ep: dict[str, Any]) -> None:
    """Adds what the author says about the package. It is parsed, never run."""
    path = state / "packages" / f"{ep['ep_hash']}.tar"
    try:
        package = load_tar(path.read_bytes())
    except (OSError, EPError):
        return
    manifest = package.manifest
    ep |= {"code": hashlib.sha256(package.files["env.py"]).hexdigest()[:16], "skills": list(manifest.skill_tags),
           "about": manifest.description, "levels": manifest.levels}


def _emission(log: Path, eps: list[dict[str, Any]], breaks: list[dict[str, Any]], epoch: int = 360) -> dict[str, Any] | None:
    """What each round paid, in the subnet's token, from the log of `gymforge metrics`: one record per round."""
    if not log.exists():
        return None
    rounds: dict[int, dict[str, Any]] = {}
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
            rounds[row["block"] // epoch] = row
        except (ValueError, KeyError):  # the last line may be half written
            continue
    if not rounds:
        return None
    smiths, breakers = {e["hotkey"] for e in eps}, {b["breaker"] for b in breaks if b["status"] == "confirmed"}
    rows = [rounds[k] for k in sorted(rounds)]

    def paid(row: dict[str, Any], who: set[str]) -> float:
        return round(sum(n["emission"] for n in row["neurons"] if n["hotkey"] in who), 3)

    last = rows[-1]
    return {
        "block": last["block"], "time": last["time"], "commit_tao": last.get("commit_tao"), "register_tao": last.get("register_tao"),
        "by": {n["hotkey"]: round(n["emission"], 3) for n in last["neurons"] if n["hotkey"] in smiths | breakers},
        "rounds": [[r["block"], r["time"], paid(r, smiths - breakers), paid(r, breakers)] for r in rows],
    }


def collect(state: Path, code_sim_zero: float = 0.8, metrics: Path | None = None) -> dict[str, Any]:
    raw = json.loads((state / "validator_state.json").read_text(encoding="utf-8"))
    retested = {t["ep_hash"]: t["saturation"] for t in sorted(raw.get("retests", []), key=lambda t: t["epoch"])
                if t["strong_top"] is not None}
    eps = [{k: r[k] for k in EP_FIELDS} for r in raw["eps"]]
    for ep in eps:
        ep["saturation"] = retested.get(ep["ep_hash"], ep["saturation"])
    panels = [p for ep in eps if (p := _panel(state, ep))]
    for ep in eps:
        _manifest(state, ep)
    _novelty_map(state, eps, code_sim_zero)

    def extra(name: str) -> Any:  # results of scripts/gauntlet.py and scripts/weight_copier.py
        path = state / name
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    return {
        **{k: raw[k] for k in ("netuid", "block", "validator", "config_version", "config_digest")},
        "history": raw["history"],
        "eps": eps,
        "breaks": [{k: b[k] for k in BREAK_FIELDS} for b in raw["breaks"]],
        "emission": _emission(metrics, eps, raw["breaks"]) if metrics else None,
        "panel": panels[0] if panels else None,
        "gauntlet": extra("gauntlet.json"),
        "weight_copier": extra("weight_copier.json"),
    }


def write(state: Path, out: Path, code_sim_zero: float = 0.8, note: str = "", site: bool = False,
          metrics: Path | None = None) -> Path:
    """``note`` is shown at the top of the dashboard, with links to the code and to validators/ next to the page."""
    out.mkdir(parents=True, exist_ok=True)
    data = json.dumps(collect(state, code_sim_zero, metrics) | ({"note": note} if note else {}), separators=(",", ":"))
    tmp = out / "data.js.tmp"  # somebody may be loading the page
    # Names and descriptions come from strangers: no tag may end the script when a page inlines this.
    tmp.write_text(f"window.GYMFORGE={data.replace('</', '<\\/')};\n", encoding="utf-8", newline="\n")
    os.replace(tmp, out / "data.js")
    if site:
        shutil.copytree(SITE, out, dirs_exist_ok=True)
    shutil.copyfile(PAGE, out / ("dashboard.html" if site else "index.html"))
    return out / "index.html"
