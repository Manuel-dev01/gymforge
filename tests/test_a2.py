import json
import re

import httpx
import pytest

from gymforge.assay.a2_learnability import (
    answer_tail, average_ranks, binomial_tail, extract_answer, judge_band, run_a2, slope_t, spearman,
)
from gymforge.assay.config import load_config
from gymforge.ep.spec import Manifest, OpResult, Package
from gymforge.panel.cache import TranscriptCache
from gymforge.panel.client import HttpPanel, MockPanel, ModelSpec, PanelConfig, PanelUnavailable

CFG = load_config()
SOURCE = '''
def generate(seed, level):
    return {"prompt": f"task {seed} level {level}", "meta": {"x": seed % 1000 + 10}}
def solve(task):
    return str(task["meta"]["x"])
def verify(task, response):
    last = response.strip().split("\\n")[-1]
    return 1.0 if last.removeprefix("Answer: ") == solve(task) else 0.0
'''


class InProcessRunner:
    """Test double: runs trusted fixture code directly."""

    secure = False

    def run(self, package, ops):
        ns = {}
        exec(package.source, ns)
        out = []
        for op in ops:
            try:
                out.append(OpResult(True, ns[op.kind](**op.args)))
            except Exception as exc:
                out.append(OpResult(False, error="exception", detail=str(exc)))
        return out


def pkg(source=SOURCE, levels=6, mode="unique"):
    m = Manifest("demo-env", "0.1.0", ("demo",), mode, levels, "MIT", "d")
    return Package(m, {"env.py": source.encode(), "gymforge.toml": b""})


def assay(panel, source=SOURCE, cfg=CFG, **kw):
    return run_a2(pkg(source, **kw), InProcessRunner(), cfg, lambda n: list(range(n)), panel)


def test_average_ranks_and_spearman_with_ties():
    assert average_ranks([3, 1, 3, 2]) == [3.5, 1, 3.5, 2]
    assert spearman([0, 1, 2], [9, 5, 1]) == pytest.approx(-1)
    # scipy.stats.spearmanr([1,2,3,4,5], [5,6,7,8,7]) is the textbook 0.8207826817
    assert spearman([1, 2, 3, 4, 5], [5, 6, 7, 8, 7]) == pytest.approx(0.8207826817)
    assert spearman([0, 1, 2], [0.5, 0.5, 0.5]) is None


def test_slope_t_and_binomial_tail():
    assert slope_t([0, 0, 1, 1], [1, 1, 1, 1]) == 0
    assert slope_t([0, 0, 1, 1], [1, 1, 0, 0]) == -1e6
    # slope -0.5, residual SS 0.5, 2 dof, Sxx 1
    assert slope_t([0, 0, 1, 1], [1, 0.5, 0.5, 0]) == pytest.approx(-0.5 / (0.25 / 2 / 1) ** 0.5)
    assert binomial_tail(12, 16, 0.5) == pytest.approx(2517 / 65536)


@pytest.mark.parametrize("text,answer", [
    ("Answer: 4", "4"), ("Answer: 3\nwait\n**Answer:** 4", "4"), ("answer : 4\nthanks", "4"),
    ("  42 \n", "42"), ("The answer: 4", "The answer: 4"), ("Answer:\n7", "7"), ("Answer:", "Answer:"),
])
def test_extract_answer(text, answer):
    assert extract_answer(text) == answer


def test_answer_tail_keeps_multiple_lines_and_is_linear():
    assert answer_tail("x\nAnswer: a\nb") == "a\nb"
    assert answer_tail("\n" * 200_000 + " " * 200_000) is None


def test_honest_env_passes_and_is_labelled_simulated():
    result, transcripts = assay(MockPanel())
    assert result.passed, result.reasons
    d = result.data
    assert d["simulated"] is True and transcripts.simulated and d["panel_version"] == "simulated"
    assert len(d["band"]) == 5 and all(len(r) == 6 for r in d["band"].values())
    assert 0 < d["band_quality"] <= 1 and len(transcripts.records) == 5 * 48
    assert sum(d["errors"].values()) == pytest.approx(1) and d["errors"]["wrong_value"] > 0.5
    assert transcripts.manifest()["simulated"] is True
    assert json.loads(json.dumps(d)) == json.loads(json.dumps(assay(MockPanel())[0].data))


def test_trapdoor_and_too_easy_and_flat():
    trapdoor, _ = assay(MockPanel(solvable=False))
    assert not trapdoor.passed and {"band:flat", "band:strong_never_passes"} <= set(trapdoor.reasons)
    easy, _ = assay(MockPanel(difficulty_offset=-3))
    assert not easy.passed and "band:no_headroom" in easy.reasons


def test_generate_failure_rejects_and_flaky_generate_is_retried():
    bad, _ = assay(MockPanel(), SOURCE.replace("return {", "assert level < 5; return {"))
    assert bad.reasons == ["band:generate_failed"] and bad.data["generate_errors"] == {"exception": 8}

    class Flaky(InProcessRunner):
        calls = 0

        def run(self, package, ops):
            out = super().run(package, ops)
            if not self.calls:
                out[3] = OpResult(False, error="timeout")
            self.calls += 1
            return out

    ok, _ = run_a2(pkg(), Flaky(), CFG, range(48), MockPanel())
    assert ok.passed


def test_seed_supply_is_checked():
    with pytest.raises(ValueError):
        run_a2(pkg(), InProcessRunner(), CFG, [1, 2, 3], MockPanel())


def http_panel(handler):
    models = (ModelSpec("w", "weak"), ModelSpec("s1", "strong"), ModelSpec("s2", "strong"))
    cfg = PanelConfig("t", "1", "s", {"temperature": 0}, models)
    return HttpPanel(cfg, "https://x.test", "k", transport=httpx.MockTransport(handler),
                     max_attempts=1, sleep=lambda s: None)


def model_reply(req):
    body = json.loads(req.content)
    seed, level = map(int, re.findall(r"\d+", body["messages"][1]["content"]))
    model, text, finish = body["model"], f"Answer: {seed % 1000 + 10}", "stop"
    if model == "w" or level >= 3:
        text = "Answer: 1"
    if model == "s2" and level == 5:  # the right answer, but cut off: must not count
        text, finish = f"Answer: {seed % 1000 + 10}", "length"
    if model == "w" and level == 0:
        text, finish = "", "content_filter"
    if model == "w" and level == 1:
        text = "dunno"
    choice = {"message": {"content": text}, "finish_reason": finish}
    return httpx.Response(200, json={"choices": [choice]})


def test_outcomes_from_a_real_client_and_cached_rerun_is_identical(tmp_path):
    args = (pkg(), InProcessRunner(), CFG, range(48))
    first, transcripts = run_a2(*args, http_panel(model_reply), TranscriptCache(tmp_path))
    outcome = {(r.model, r.level): r.outcome for r in transcripts.records}
    assert outcome["s1", 0] == "pass" and outcome["s1", 4] == "wrong_value"
    assert outcome["s2", 5] == "truncated" and outcome["w", 0] == "refusal"
    assert outcome["w", 1] == "format_fail"
    assert first.data["simulated"] is False and first.data["truncation_rate"]["s2"] == pytest.approx(1 / 6)

    def offline(req):
        raise AssertionError("should have been cached")

    again, _ = run_a2(*args, http_panel(offline), TranscriptCache(tmp_path))
    assert again == first
    assert TranscriptCache(tmp_path).verify_manifest(transcripts.manifest()) == []


def test_transport_error_gives_no_verdict(tmp_path):
    def flaky(req):
        return httpx.Response(503) if b"task 7 " in req.content else model_reply(req)

    with pytest.raises(PanelUnavailable):
        run_a2(pkg(), InProcessRunner(), CFG, range(48), http_panel(flaky), TranscriptCache(tmp_path))


def judge(strong_rows, weak_rows=None, cfg=CFG):
    levels = len(strong_rows[0])
    weak_rows = weak_rows or [[0] * levels]
    k = lambda n: [1] * n + [0] * (8 - n)  # noqa: E731
    passes = {f"s{i}": [k(n) for n in r] for i, r in enumerate(strong_rows)}
    passes |= {f"w{i}": [k(n) for n in r] for i, r in enumerate(weak_rows)}
    return judge_band(passes, {m: "strong" if m[0] == "s" else "weak" for m in passes}, cfg)["rules"]


def test_each_requirement_and_the_two_rules():
    assert judge([[8, 6, 4, 2], [7, 5, 3, 1]]) == {"point": [], "evidence": []}
    assert judge([[4, 4, 4, 4]] * 2)["point"] == ["band:flat"]
    assert "band:not_decreasing" in judge([[1, 2, 3, 4]] * 2)["point"]
    assert "band:weak_not_below_strong" in judge([[4, 3, 2, 1]] * 2, [[5, 4, 3, 2]])["point"]
    # 5/8 at the top for one strong model is within noise of a true 0.5:
    # the literal rule rejects, the evidence rule doesn't.
    assert judge([[8, 7, 6, 5], [7, 6, 5, 3]]) == {"point": ["band:no_headroom"], "evidence": []}
    # One lucky cell for one model isn't evidence that a trapdoor is learnable.
    lucky = judge([[2, 1, 0, 0], [0, 0, 0, 0]])
    assert "band:strong_never_passes" not in lucky["point"]
    assert "band:strong_never_passes" in lucky["evidence"]
