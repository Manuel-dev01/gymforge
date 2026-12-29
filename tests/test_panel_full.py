"""The spending limit of the full-panel script, against a pretend endpoint."""

import json
import sys
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tests")]
import panel_full as pf  # noqa: E402
from helpers_assay import FakeRunner  # noqa: E402


def panel(answer, max_usd, **kw):
    return pf.CappedPanel(pf.panel_config(1000), "https://x.test/v1", "k", max_usd=max_usd,
                          transport=httpx.MockTransport(answer), sleep=lambda s: None, **kw)


def full(request):  # the dearest reply there is
    n = json.loads(request.content)["max_tokens"]
    return httpx.Response(200, json={"choices": [{"message": {"content": "Answer: 1"}, "finish_reason": "stop"}],
                                     "usage": {"prompt_tokens": 100, "completion_tokens": n}})


def test_never_spends_more_than_the_limit_even_with_calls_in_flight():
    calls = []
    p = panel(lambda r: calls.append(1) or full(r), 0.02, concurrency=16)
    strong = p.config.models[-1]
    out = p.complete_many([(strong, f"task {i}") for i in range(100)])
    price = strong.usd_per_mtok_out * 1000 / 1e6
    assert 0 < len(calls) * price <= 0.02 and p.spent <= 0.02 and p.held == pytest.approx(0)
    assert sum(c.status == "ok" for c in out) == len(calls) and "limit" in p.stopped


def test_timeouts_count_as_spent_and_no_credit_stops_everything():
    def timeout(request):
        raise httpx.ReadTimeout("slow")

    p = panel(timeout, 1.0)
    p.complete_many([(p.config.models[-1], "a")])
    assert p.spent == pytest.approx(pf.TRIES * p.worst(p.config.models[-1], "a"))

    calls = []
    p = panel(lambda r: calls.append(1) or httpx.Response(402), 1.0, concurrency=1)
    p.complete_many([(p.config.models[0], str(i)) for i in range(20)])
    assert len(calls) == 1 and p.spent == 0 and "HTTP 402" in p.stopped


def test_a_run_reports_and_resumes_from_its_cache(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pf.dotenv, "load", lambda path: None)
    args = pf.arguments(["--envs", "envs/arithmetic-chains", "--tasks", "1", "--out", str(tmp_path)])
    first = panel(full, 5.0)
    assert pf.main(args, first, FakeRunner()) == 0 and first.spent > 0
    again = panel(full, 5.0)
    assert pf.main(args, again, FakeRunner()) == 0 and again.spent == 0
    text = capsys.readouterr().out
    assert "A2 FAIL" in text and "spent at most" in text and (tmp_path / "arithmetic-chains.json").exists()
    assert pf.main(args, panel(full, 0.0001), FakeRunner()) == 0  # everything is cached, nothing to pay


def test_rate_limits_are_waited_out():
    left = [1] * 6
    p = panel(lambda r: httpx.Response(429) if left and left.pop() else full(r), 1.0, concurrency=1)
    out = p.complete_many([(p.config.models[0], "a")])
    assert out[0].status == "ok" and not left and p.held == pytest.approx(0)
