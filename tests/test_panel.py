import json
import logging

import httpx
import pytest

from gymforge.assay.types import TaskSample
from gymforge.panel.cache import TranscriptCache, canonical_json, make_manifest, request_key
from gymforge.panel.client import (
    HttpPanel, MockPanel, ModelSpec, PanelConfig, PanelConfigError, PanelUnavailable,
    complete_cached, load_panel_config, plausible_wrong,
)

SECRET = "sk-very-secret"
WEAK = ModelSpec("w", "weak", base_url="http://127.0.0.1:9/v1", usd_per_mtok_in=0, usd_per_mtok_out=0)
S1 = ModelSpec("s1", "strong", usd_per_mtok_in=1.0, usd_per_mtok_out=2.0, params={"top_k": 1})
S2 = ModelSpec("s2", "strong")
CONFIG = PanelConfig("t", "1", "system", {"temperature": 0, "max_tokens": 9}, (WEAK, S1, S2))


def reply(content="Answer: 4", finish="stop", refusal=None, usage=(100, 10)):
    message = {"role": "assistant", "content": content, "refusal": refusal}
    return httpx.Response(200, json={
        "choices": [{"message": message, "finish_reason": finish}],
        "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]},
    })


def panel(handler, **kw):
    kw.setdefault("sleep", lambda s: None)
    return HttpPanel(CONFIG, "https://api.test/v1", SECRET, transport=httpx.MockTransport(handler), **kw)


def test_shipped_config_is_valid_and_says_it_is_unconfirmed():
    cfg = load_panel_config()
    assert sum(m.tier == "strong" for m in cfg.models) >= 2
    assert cfg.params["temperature"] == 0
    for m in cfg.models:
        assert m.provisional and m.cost({"prompt_tokens": 1, "completion_tokens": 1})  # priced, never run


def test_config_needs_two_strong_models():
    with pytest.raises(PanelConfigError):
        PanelConfig("t", "1", "s", {}, (WEAK, S1))


def test_request_shape_key_scoping_and_cost():
    seen = []

    def handler(req):
        seen.append((str(req.url), req.headers.get("authorization"), json.loads(req.content)))
        return reply()

    p = panel(handler, concurrency=1)
    out = p.complete_many([(WEAK, "q"), (S1, "q\ud800"), (S2, "q")])
    assert [c.status for c in out] == ["ok"] * 3
    # The key goes to the default endpoint only, never to a per-model override.
    assert seen[0][:2] == ("http://127.0.0.1:9/v1/chat/completions", None)
    assert seen[1][:2] == ("https://api.test/v1/chat/completions", f"Bearer {SECRET}")
    assert seen[1][2] == {
        "model": "s1", "temperature": 0, "max_tokens": 9, "top_k": 1,
        "messages": [{"role": "system", "content": "system"}, {"role": "user", "content": "q\ud800"}],
    }
    totals = p.usage_totals()
    assert totals["cost_usd"] == pytest.approx((100 * 1 + 10 * 2) / 1e6)
    assert totals["unpriced_calls"] == 1 and totals["per_model"]["s1"]["calls"] == 1


def test_retries_then_succeeds_and_honours_retry_after():
    waits, answers = [], [httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(503), reply()]
    p = panel(lambda r: answers.pop(0), sleep=waits.append)
    assert p.complete_many([(S1, "q")])[0].status == "ok"
    assert len(waits) == 2 and waits[0] == 7


@pytest.mark.parametrize("bad", [
    lambda r: httpx.Response(500),
    lambda r: httpx.Response(200, text="<html>"),
    lambda r: httpx.Response(200, json={"choices": []}),
    lambda r: reply(finish="error"),
])
def test_exhausted_retries_are_a_transport_error(bad):
    calls = []
    p = panel(lambda r: (calls.append(1), bad(r))[1], max_attempts=3)
    c = p.complete_many([(S1, "q")])[0]
    assert c.status == "transport_error" and c.retryable and len(calls) == 3


def test_timeout_is_a_transport_error_and_bad_key_is_not_retried():
    def timeout(req):
        raise httpx.ReadTimeout("slow", request=req)

    assert panel(timeout).complete_many([(S1, "q")])[0].error == "ReadTimeout"
    calls = []
    c = panel(lambda r: (calls.append(1), httpx.Response(401))[1]).complete_many([(S1, "q")])[0]
    assert (c.status, c.retryable, len(calls)) == ("transport_error", False, 1)


def test_refusal_and_truncation_are_told_apart():
    answers = [reply(None, refusal="no"), reply("x", "content_filter"), reply("half", "length"), reply(None)]
    p = panel(lambda r: answers.pop(0), concurrency=1)
    out = p.complete_many([(S1, str(i)) for i in range(4)])
    assert [c.status for c in out] == ["refusal", "refusal", "truncated", "ok"]


def test_key_is_never_shown_or_stored(tmp_path, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    p = panel(lambda r: httpx.Response(401, text=SECRET))
    with pytest.raises(PanelUnavailable) as err:
        complete_cached(p, TranscriptCache(tmp_path), [(S1, "q")])
    p2 = panel(lambda r: reply())
    out = complete_cached(p2, TranscriptCache(tmp_path), [(S1, "q")])
    stored = b"".join(f.read_bytes() for f in tmp_path.rglob("*") if f.is_file())
    for text in (repr(p), str(err.value), repr(out), caplog.text, stored.decode()):
        assert SECRET not in text
    monkeypatch.delenv("GF_PANEL_API_KEY", raising=False)
    monkeypatch.setenv("GF_PANEL_BASE_URL", "https://api.test")
    with pytest.raises(PanelConfigError):
        HttpPanel.from_env()


def test_cache_dedupes_persists_partial_success_and_skips_transport_errors(tmp_path):
    cache, calls, outage = TranscriptCache(tmp_path), [], [True]

    def handler(req):
        prompt = json.loads(req.content)["messages"][1]["content"]
        calls.append(prompt)
        return httpx.Response(500) if prompt == "bad" and outage else reply(prompt)

    p = panel(handler, max_attempts=2)
    jobs = [(S1, "a"), (S1, "bad"), (S1, "a"), (S2, "a")]
    with pytest.raises(PanelUnavailable) as err:
        complete_cached(p, cache, jobs)
    assert err.value.failed == 1 and err.value.retryable
    assert len(list(tmp_path.rglob("*.json"))) == 2
    calls.clear(), outage.clear()
    out = complete_cached(p, cache, jobs)
    assert calls == ["bad"]
    assert [c.cached for c in out] == [True, False, True, True]
    assert not list(tmp_path.rglob("*.tmp"))


def test_key_covers_everything_that_matters():
    base = request_key("m", "s", "p", {"a": 1, "b": 2})
    assert base == request_key("m", "s", "p", {"b": 2, "a": 1})
    others = [("n", "s", "p", {"a": 1, "b": 2}), ("m", "t", "p", {"a": 1, "b": 2}),
              ("m", "s", "q", {"a": 1, "b": 2}), ("m", "s", "p", {"a": 1})]
    assert len({base, *(request_key(*o) for o in others)}) == 5


def test_manifest_verification_catches_tampering(tmp_path):
    cache = TranscriptCache(tmp_path)
    out = complete_cached(panel(lambda r: reply()), cache, [(S1, "a"), (S1, "b")])
    manifest = make_manifest((c.key, c.model, c.hash) for c in out)
    assert cache.verify_manifest(json.loads(json.dumps(manifest))) == []

    path = cache.path(out[0].key)
    entry = json.loads(path.read_bytes())
    entry["response"]["text"] = "Answer: 5"
    path.write_bytes(canonical_json(entry))
    assert cache.get(out[0].key) is None
    assert cache.verify_manifest(manifest) == [f"missing_or_corrupt:{out[0].key}"]

    forged = {**manifest, "transcripts": manifest["transcripts"][:1]}
    assert "root_mismatch" in cache.verify_manifest(forged)
    evil = make_manifest([("../../etc/passwd", "m", "h")])
    assert cache.verify_manifest(evil) == ["bad_key"]


def samples(n=400, levels=4):
    return [TaskSample(i, i % levels, {"prompt": f"p{i}", "meta": {}}, str(100 + i)) for i in range(n)]


def test_mock_is_deterministic_labelled_and_falls_with_level(tmp_path):
    tasks, runs = samples(), []
    for _ in range(2):
        p = MockPanel(seed=3)
        p.prime(tasks, 4)
        jobs = [(m, s.task["prompt"]) for m in p.config.models for s in tasks]
        runs.append(complete_cached(p, TranscriptCache(tmp_path), jobs))
    assert runs[0] == runs[1]
    assert all(c.simulated and c.model.startswith("mock/") and "[simulated]" in c.text for c in runs[0])
    assert not list(tmp_path.rglob("*.json"))
    with pytest.raises(ValueError):
        TranscriptCache(tmp_path).put(p.config.request(*jobs[0]), runs[0][0].response())
    right = [f"Answer: {s.reference}" in c.text for c, s in zip(runs[0][-400:], tasks)]
    rate = [sum(right[lv::4]) / 100 for lv in range(4)]
    assert rate[0] > rate[1] > rate[2] > rate[3]


def test_mock_unsolvable_and_unprimed():
    p = MockPanel(solvable=False)
    with pytest.raises(PanelConfigError):
        p.complete_many([(p.config.models[0], "p0")])
    tasks = samples(50)
    p.prime(tasks, 4)
    out = p.complete_many([(p.config.models[-1], s.task["prompt"]) for s in tasks])
    assert not any(f"Answer: {s.reference}" == c.text.split("\n")[-1] for c, s in zip(out, tasks))


@pytest.mark.parametrize("answer", ["42", "", "a", "aaaa", "abc", "A -> B", "[1, 2]", "9" * 30])
def test_plausible_wrong_is_wrong(answer):
    assert all(plausible_wrong(answer, i) != answer for i in range(50))
