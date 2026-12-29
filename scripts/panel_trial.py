"""First contact with a real language model: how hard are our environments for it?

    python scripts/panel_trial.py                     # 6 environments, at most $1
    python scripts/panel_trial.py --envs race-order,stack-machine --tasks 4 --max-usd 3

Needs only DEEPSEEK_API_KEY in .env. This is NOT the evaluation panel: that needs strong
models of two labs, and its results decide who is paid. Here two DeepSeek models answer
fresh tasks at every level, and the script prints how often each one passes, how often a
reply was unusable, and where the stronger one contradicts the reference answer.
Answers are cached under --out, so a second run costs nothing.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gymforge import dotenv  # noqa: E402
from gymforge.assay.a2_learnability import Transcripts, ask_panel  # noqa: E402
from gymforge.assay.config import load_config  # noqa: E402
from gymforge.ep.loader import load_dir  # noqa: E402
from gymforge.ep.spec import generate_op  # noqa: E402
from gymforge.panel.cache import TranscriptCache  # noqa: E402
from gymforge.panel.client import HttpPanel, ModelSpec, PanelConfig, PanelUnavailable, load_panel_config  # noqa: E402
from gymforge.sandbox.runner import get_runner  # noqa: E402

DEEPSEEK = {"base_url": "https://api.deepseek.com", "api_key_env": "DEEPSEEK_API_KEY"}
# Prices at peak hours, from DeepSeek's price list on 2026-12-25.
MODELS = (
    ModelSpec("deepseek-flash", "weak", **DEEPSEEK, usd_per_mtok_in=0.30, usd_per_mtok_out=1.20,
              params={"thinking": {"type": "disabled"}, "max_tokens": 2048}),
    ModelSpec("deepseek-v4-pro", "strong", **DEEPSEEK, usd_per_mtok_in=1.32, usd_per_mtok_out=3.96,
              params={"thinking": {"type": "enabled"}, "reasoning_effort": "low", "max_tokens": 8192}),
)
DEFAULT = "arithmetic-chains,graph-shortest-path,interval-scheduling,race-order,stack-machine,typo-repair"
PROMPT_TOKENS = 1000  # generous, for the ceiling


class Trial(PanelConfig):
    def __post_init__(self) -> None:  # without the rules for a panel that decides about pay
        pass


def trial_config() -> Trial:
    base = load_panel_config()
    return Trial("trial-deepseek-1", base.system_prompt_version, base.system_prompt, base.params, MODELS)


def price_factor(now: datetime.datetime) -> float:
    """DeepSeek charges half outside 01:00-04:00 and 06:00-10:00 UTC on weekdays.
    Counts as peak from two hours before, so that a run can't slide into it."""
    peak = any(
        t.weekday() < 5 and (1 <= t.hour < 4 or 6 <= t.hour < 10)
        for t in (now + datetime.timedelta(minutes=m) for m in range(0, 121, 10))
    )
    return 1.0 if peak else 0.5


def ceiling(config: PanelConfig, calls_per_model: int) -> float:
    """What it costs if every reply uses all the tokens it may."""
    return sum(calls_per_model * m.cost({
        "prompt_tokens": PROMPT_TOKENS, "completion_tokens": {**config.params, **m.params}["max_tokens"],
    }) for m in config.models)


def table(t: Transcripts) -> str:
    lines = []
    for model, _ in t.models:
        mine = [r for r in t.records if r.model == model]
        rates = []
        for level in range(t.levels):
            here = [r.outcome == "pass" for r in mine if r.level == level]
            rates.append(f"{sum(here) / len(here):4.0%}" if here else "   -")
        rest = Counter(r.outcome for r in mine if r.outcome != "pass")
        lines.append(f"  {model:<17}{' '.join(rates)}   " + ", ".join(f"{k} {n}" for k, n in rest.most_common()))
    return "\n".join(lines)


def main(a: argparse.Namespace, panel: HttpPanel | None = None, runner=None) -> int:
    dotenv.load(ROOT / ".env")
    if panel is None and not os.environ.get("DEEPSEEK_API_KEY"):
        print("Put DEEPSEEK_API_KEY=... into repo/.env first.")
        return 2
    config, names = trial_config(), a.envs.split(",")
    config = replace(config, models=tuple(m for m in config.models if a.model in m.id))
    factor = price_factor(datetime.datetime.now(datetime.timezone.utc))
    packages = [load_dir(ROOT / "envs" / name) for name in names]
    panel, runner = panel or HttpPanel(config, ""), runner or get_runner()
    cfg, cache, out = load_config(), TranscriptCache(a.out / "cache"), {}
    for name, package in zip(names, packages):
        levels = [int(x) for x in a.levels.split(",")] if a.levels else range(package.manifest.levels)
        spent = factor * panel.usage_totals()["cost_usd"]
        worst = factor * ceiling(config, len(levels) * a.tasks)
        if spent + worst > a.max_usd:
            print(f"stopping before {name}: ${spent:.2f} spent, and it could cost ${worst:.2f} more (--max-usd {a.max_usd:g})")
            break
        cells = [(1_000_000 + a.seed + i, level) for level in levels for i in range(a.tasks)]
        tasks = [r.value for r in runner.run(package, [generate_op(s, lv) for s, lv in cells])]
        try:
            t = ask_panel(package, runner, cfg, cells, tasks, panel, cache)
        except PanelUnavailable as exc:
            print(f"{name}: {exc}")
            return 1
        print(f"{name} (pass rate per level, easy to hard)\n{table(t)}", flush=True)
        out[name] = [{"model": r.model, "level": r.level, "outcome": r.outcome, "reference": t.samples[r.task].reference,
                      "reply": r.text[-300:]} for r in t.records]
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "trial.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print(f"cost of this run: ${factor * panel.usage_totals()['cost_usd']:.3f} at list price "
          f"({'peak' if factor == 1 else 'off-peak'}); replies in {a.out / 'trial.json'}")
    return 0


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--envs", default=DEFAULT)
    ap.add_argument("--levels", default="", help="such as 5,7; all by default")
    ap.add_argument("--model", default="", help="part of a model's name; both by default")
    ap.add_argument("--tasks", type=int, default=2, help="per level")
    ap.add_argument("--max-usd", type=float, default=1.0, help="never exceeded, even if every reply is as long as it may be")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=ROOT / "runs/panel-trial")
    return ap.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main(arguments()))
