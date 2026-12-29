"""The official five-model panel on some of our environments, with a hard spending limit.

    python scripts/panel_full.py --envs envs/race-order,envs/stack-machine --max-usd 3

Runs A2 (difficulty) and A3 (do strong models dispute our answers?) as a validator would, with
the models of gymforge/panel/models.yaml. The one difference is --max-tokens: replies may be
longer than the official limit, and the script reports what the official limit would have cut off.
Needs GF_PANEL_BASE_URL and GF_PANEL_API_KEY in .env. Replies are cached under --out, so running
it again only pays for what is missing.
"""

from __future__ import annotations

import argparse
import copy
import json
import random
import sys
import threading
from collections import Counter
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gymforge import dotenv  # noqa: E402
from gymforge.assay.a2_learnability import run_a2  # noqa: E402
from gymforge.assay.a3_consensus import run_a3  # noqa: E402
from gymforge.assay.config import load_config  # noqa: E402
from gymforge.ep.loader import load_dir  # noqa: E402
from gymforge.panel.cache import TranscriptCache  # noqa: E402
from gymforge.panel.client import Completion, HttpPanel, PanelUnavailable, load_panel_config  # noqa: E402
from gymforge.sandbox.runner import get_runner  # noqa: E402

TRIES = 3
NEVER_SENT = ("ConnectError", "ConnectTimeout", "PoolTimeout")
RATE_LIMITED = 10  # more tries when the provider says "later": those cost nothing


class CappedPanel(HttpPanel):
    """Sets aside the most a call can cost before making it, so the limit holds with calls in flight."""

    def __init__(self, *args, max_usd: float, **kwargs):
        super().__init__(*args, max_attempts=1, **kwargs)
        self.max_usd, self.spent, self.held = max_usd, 0.0, 0.0
        self.stopped = ""
        self.errors: Counter[str] = Counter()
        self._money = threading.Lock()

    def worst(self, model, prompt: str) -> float:
        limit = {**self.config.params, **model.params}["max_tokens"]
        # A token is at least one byte, so this can't be too low.
        size = len((self.config.system_prompt + prompt).encode()) + 100
        return model.cost({"prompt_tokens": size, "completion_tokens": limit})

    def _complete(self, model, prompt: str) -> Completion:
        worst = self.worst(model, prompt)
        attempt = 0
        for turn in range(TRIES + RATE_LIMITED):
            with self._money:
                if not self.stopped and self.spent + self.held + worst > self.max_usd:
                    self.stopped = f"spending limit (${self.spent:.2f} spent)"
                if self.stopped:
                    return Completion(model.id, "", "transport_error", error=self.stopped, retryable=False)
                self.held += worst
            c = super()._complete(model, prompt)
            with self._money:
                self.held -= worst
                if c.status != "transport_error":
                    self.spent += model.cost(c.usage)
                    return c
                self.errors[c.error] += 1
                if not c.error.startswith("HTTP 4") and c.error not in NEVER_SENT:  # may have been billed all the same
                    self.spent += worst
                if not c.retryable:
                    self.stopped = self.stopped or f"{model.id}: {c.error}"
                    return c
            attempt += c.error != "HTTP 429"
            if attempt >= TRIES:
                break
            self._sleep(min(60, 5 * (turn + 1)) * random.uniform(0.7, 1.3))
        return c


def panel_config(max_tokens: int):
    base = load_panel_config()
    # OpenRouter picks a provider per call; max_price keeps it at the prices we count with.
    return replace(base, params={**base.params, "max_tokens": max_tokens}, models=tuple(
        replace(m, params={**m.params, "provider": {"max_price": {
            "prompt": m.usd_per_mtok_in, "completion": m.usd_per_mtok_out}}}) for m in base.models))


def report(name: str, a2, t, a3, official: int, tokens: dict[str, int]) -> dict:
    band, d = t.band(), a2.data
    print(f"\n{name}: A2 {'pass' if a2.passed else 'FAIL ' + ', '.join(a2.reasons)}; "
          f"A3 {'pass' if a3.passed else 'FAIL'}, {len(a3.data.get('disagreements', []))} disputed of "
          f"{a3.data.get('comparable')} comparable; quality {d['band_quality']:.2f}, ${d['list_cost_usd']:.3f}")
    fits = {}
    for model, tier in t.models:
        mine = [r for r in t.records if r.model == model]
        passed = [r for r in mine if r.passed]
        fits[model] = sum(tokens[r.key] <= official for r in passed)
        bad = {o: n for o in ("wrong_value", "format_fail", "truncated", "refusal", "verify_error")
               if (n := sum(r.outcome == o for r in mine))}
        print(f"  {tier:<6} {model:<34}{' '.join(f'{x:4.0%}' for x in band[model])}  "
              f"right {len(passed)}, {fits[model]} within {official} tokens; {bad}")
    for c in a3.data.get("disagreements", []):
        print(f"  disputed: level {c['level']} seed {c['seed']}: models {c['consensus']!r}, ours {c['reference']!r}")
    return {"a2": a2.data, "a2_reasons": a2.reasons, "a3": a3.data, "a3_passed": a3.passed, "within_official": fits,
            "replies": [{"model": r.model, "level": r.level, "outcome": r.outcome, "tokens": tokens[r.key],
                         "reference": t.samples[r.task].reference, "tail": r.text[-200:]} for r in t.records]}


def main(a: argparse.Namespace, panel: CappedPanel | None = None, runner=None) -> int:
    dotenv.load(ROOT / ".env")
    panel = panel or CappedPanel.from_env(
        panel_config(a.max_tokens), max_usd=a.max_usd, concurrency=a.parallel, timeout_s=400)
    runner, cfg = runner or get_runner(a.no_docker), copy.deepcopy(load_config())
    cfg["a2"]["tasks_per_level"] = a.tasks
    cache, official, code = TranscriptCache(a.out / "cache"), load_panel_config().params["max_tokens"], 0
    a.out.mkdir(parents=True, exist_ok=True)
    for path in a.envs.split(","):
        package = load_dir(ROOT / path)
        try:
            a2, t = run_a2(package, runner, cfg, lambda n: range(2_000_000 + a.seed, 2_000_000 + a.seed + n), panel, cache)
        except PanelUnavailable as exc:
            print(f"\n{path}: not finished. {panel.stopped or exc}")
            code = 1
            break
        if not t.records:
            print(f"\n{path}: {a2.reasons}")
            continue
        a3 = run_a3(package, t, None, cfg)
        bodies = {r.key: cache.get(r.key) for r in t.records}
        out = report(path, a2, t, a3, official, {k: b["usage"]["completion_tokens"] for k, b in bodies.items()})
        (a.out / f"{Path(path).name}.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        sys.stdout.flush()
    print(f"\nspent at most ${panel.spent:.3f} of ${a.max_usd:g}; failed calls: {dict(panel.errors) or 'none'}")
    return code


def arguments(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--envs", default="envs/race-order,envs/stack-machine", help="package folders, comma-separated")
    ap.add_argument("--tasks", type=int, default=8, help="per level; a validator uses 8")
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--max-usd", type=float, default=1.0)
    ap.add_argument("--parallel", type=int, default=24)
    ap.add_argument("--no-docker", action="store_true",
                    help="if Docker is down, run package code directly on this machine: only for packages you wrote")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=ROOT / "runs/panel-full")
    return ap.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(main(arguments()))
