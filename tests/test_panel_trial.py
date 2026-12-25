"""The trial script against a pretend endpoint."""

import json
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import panel_trial as pt  # noqa: E402
from helpers_assay import FakeRunner  # noqa: E402

from gymforge import dotenv  # noqa: E402
from gymforge.panel.client import HttpPanel  # noqa: E402


def test_trial_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pt.dotenv, "load", lambda path: None)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "k")
    seen = []

    def answer(request):
        body = json.loads(request.content)
        seen.append((str(request.url), request.headers["authorization"], body["model"], body["thinking"], body["max_tokens"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "Answer: 1"}, "finish_reason": "stop"}],
                                         "usage": {"prompt_tokens": 100, "completion_tokens": 10}})

    panel = HttpPanel(pt.trial_config(), "", transport=httpx.MockTransport(answer))
    run = lambda *extra: pt.main(pt.arguments(  # noqa: E731
        ["--envs", "arithmetic-chains", "--tasks", "1", "--out", str(tmp_path), *extra]), panel, FakeRunner())
    assert run("--max-usd", "0.01") == 0 and not seen
    assert run() == 0
    assert {(*s[:3], s[3]["type"], s[4]) for s in seen} == {
        ("https://api.deepseek.com/chat/completions", "Bearer k", "deepseek-flash", "disabled", 2048),
        ("https://api.deepseek.com/chat/completions", "Bearer k", "deepseek-v4-pro", "enabled", 8192),
    }
    text = capsys.readouterr().out
    assert "deepseek-v4-pro" in text and "cost of this run: $" in text and (tmp_path / "trial.json").exists()


def test_dotenv(tmp_path, monkeypatch):
    for name in ("GF_T_A", "GF_T_B", "GF_T_C", "GF_T_D"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GF_T_C", "kept")
    (tmp_path / ".env").write_bytes(b"# GF_T_D=x\r\nGF_T_A = 'one'\r\nGF_T_B=$GF_T_A\r\nGF_T_C=new\r\nGF_T_D=\r\n")
    dotenv.load(tmp_path / ".env")
    assert [os.environ.get(f"GF_T_{x}") for x in "ABCD"] == ["one", "one", "kept", None]
    dotenv.load(tmp_path / "missing")


def test_peak_hours():
    from datetime import datetime

    assert pt.price_factor(datetime(2026, 12, 25, 22, 40)) == 0.5  # Friday night, then the weekend
    assert pt.price_factor(datetime(2026, 12, 26, 2)) == 0.5
    assert pt.price_factor(datetime(2026, 12, 28, 2)) == 1.0
    assert pt.price_factor(datetime(2026, 12, 27, 23, 30)) == 1.0  # Monday's peak is too close
