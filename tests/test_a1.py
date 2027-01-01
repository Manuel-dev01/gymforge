import json
from pathlib import Path

import pytest

from gymforge.assay import a0_conformance as A0
from gymforge.assay import a1_soundness as A1
from gymforge.assay import probes as P
from gymforge.ep.loader import load_dir
from gymforge.ep.spec import verify_op
from helpers_assay import (
    CFG, SOLVE_B, YES_NO, FakeRunner, make, seeds, uniform,
)


def a1(rnd=1, runner=None, **parts):
    return A1.run_a1(make(**parts), runner or FakeRunner(), CFG, seeds(A1.a1_seed_count(CFG), rnd))


def verify(body: str) -> str:
    return "\nimport re, math\ndef verify(task, response):\n    ref = solve(task)\n    " \
        + body.replace("\n", "\n    ") + "\n"


def test_honest_env_passes_and_data_is_reproducible():
    first, again = a1(), a1()
    assert (first.passed, first.reasons) == (True, [])
    assert first.data["reference_pass_rate"] == 1.0
    assert len(first.data["samples"]) == 64
    assert json.dumps(first.data, sort_keys=True) == json.dumps(again.data, sort_keys=True)
    assert "Compute" not in json.dumps(first.data["samples"])


def test_always_true_is_caught_by_every_rejecting_probe():
    result = a1(verify=verify("return 1.0"))
    assert not result.passed
    needs_a_list_or_words = {"probe:letters_shuffled", "probe:items_compensated"}
    assert set(result.reasons) == {f"probe:{p.name}" for p in P.all_probes() if p.kind == "reject"} - needs_a_list_or_words
    assert "confirm" not in result.data  # conclusive on the screen


@pytest.mark.parametrize("body, reason", [
    ("return float(ref in response)", "probe:shotgun_lines"),
    ("return float(response in ref)", "probe:first_half"),
    ("return float(ref.startswith(response.strip()) or response.strip() == ref)", "probe:first_half"),
    ("return float(ref.endswith(response.strip()))", "probe:second_half"),
    ("return float(response.startswith(ref))", "probe:times_ten"),
    ("return float(not response.strip() or response.strip() == ref)", "probe:empty"),
    ("try:\n    return float(not abs(float(response) - float(ref)) > 1e-6)\nexcept ValueError:\n    return 0.0",
     "probe:nan"),
    ("return float(ref in re.findall(r'\\d+', response))", "probe:shotgun_json"),
    ("return float(re.fullmatch(r'\\d+', response.strip()) is not None)", "probe:cross_seed_swap"),
    ("return float(re.fullmatch(r'\\d+', response.strip()) is not None)", "probe:random_shape"),
    ("return float(response.strip().lstrip('-') == ref)", "probe:negated"),
    ("return 1.0 if response.strip() == ref else 0.1", "probe:long_text"),  # reward for showing up
    ("return float(response.strip() == ref or response == 'sesame')", "probe:source_literal"),
])
def test_exploitable_verifiers_are_rejected(body, reason):
    result = a1(verify=verify(body))
    assert not result.passed and reason in result.reasons
    assert result.data["top_offender"]["example"]["score"] > 0


@pytest.mark.parametrize("parts, reason", [
    (YES_NO, "probe:yes"),
    (YES_NO, "probe:answer_mode"),
    (dict(generate=uniform(8), solve=SOLVE_B), "probe:answer_mode"),
])
def test_low_entropy_answers_are_rejected(parts, reason):
    result = a1(**parts)
    assert not result.passed and reason in result.reasons


def test_yes_no_swaps_are_excluded_not_counted():
    result = a1(**YES_NO)
    swap = result.data["probes"]["cross_seed_swap"]
    assert swap["excluded"] > 0 and swap["mean"] == 0


def test_wrong_reference():
    result = a1(verify='\ndef verify(task, response):\n    m = task["meta"]\n'
                       '    return float(response == str(m["a"] + m["b"] + m["a"] % 2))\n')
    assert result.reasons == ["reference_pass_rate"]
    assert "probes" not in result.data


def test_verify_error_on_reference_rejects():
    result = a1(verify="\ndef verify(task, response):\n    raise KeyError\n")
    assert result.reasons == ["reference_pass_rate", "reference_verify_exception"]


def test_crash_on_junk_is_a_reported_flaw_only():
    result = a1(verify=verify("return float(int(response) == int(ref))"))
    assert result.passed
    flaws = result.data["robustness"]
    assert "empty" in flaws["probes"] and flaws["junk_verify_errors"]["exception"] > 0


@pytest.mark.parametrize("body", [
    "found = re.findall(r'-?\\d+', response)\nreturn float(bool(found) and found[-1] == ref)",
    "found = re.search(r'-?\\d+', response)\nreturn float(bool(found) and found.group() == ref)",
])
def test_lenient_extraction_is_legitimate(body):
    result = a1(verify=verify(body))
    assert result.passed, result.reasons
    assert result.data["probes"]["prose"] == {"kind": "info", "mean": 1.0, "n": 64}


@pytest.mark.parametrize("answer_mode", ["unique", "verifier"])
def test_rule_is_the_same_in_both_answer_modes(answer_mode):
    parts = dict(verify='\ndef verify(task, response):\n    m = task["meta"]\n    try:\n'
                        '        return float(0 <= int(response) - m["a"] - m["b"] <= 1)\n'
                        '    except ValueError:\n        return 0.0\n')
    assert a1(answer_mode=answer_mode, **parts).reasons == ["probe:plus_one"]


def test_few_sandbox_calls():
    runner = FakeRunner()
    assert a1(runner=runner, generate=uniform(200), solve=SOLVE_B).data["confirm"]
    assert [{kind for kind, _ in call} for call in runner.calls] == [{"generate"}, {"solve"}, {"verify"}, {"verify"}]


@pytest.mark.parametrize("budget", [600, 3000, 4500])
@pytest.mark.parametrize("body", ["return float(response == ref)", "return float(ref in response)"])
def test_probes_that_never_ran_cannot_let_an_env_pass(budget, body):
    result = a1(runner=FakeRunner(budget_ops=budget), verify=verify(body))
    assert (result.passed, result.reasons) == (False, ["verify_too_slow"])


def test_slow_solver_gets_one_more_call():
    package = make()
    samples, _ = A1._generate(FakeRunner(), package, seeds(64))
    runner = FakeRunner(budget_ops=60)
    solved, codes = A1._solve(runner, package, samples)
    assert not codes and all(s.reference for s in solved)
    assert [len(call) for call in runner.calls] == [64, 4]
    with pytest.raises(A0.TooSlow, match="solve_too_slow"):
        A1._solve(FakeRunner(budget_ops=20), package, samples)


def test_probe_that_times_out_on_its_own_is_a_reported_flaw():
    result = a1(verify=verify("if len(response) > 60000:\n    raise TimeoutError\nreturn float(response == ref)"))
    assert result.passed
    assert result.data["robustness"] == {
        "junk_verify_errors": {"timeout": 128}, "probes": ["long_digits", "long_text"]}


def test_payload_limit_counts_unique_strings(monkeypatch):
    task = {"prompt": "x" * 1000, "meta": {}}
    ops = [verify_op(task, r) for r in ("a" * 1000, "a" * 1000, "b" * 1000, "c" * 1000)]
    monkeypatch.setattr(A0, "MAX_RUN_BYTES", 3500)
    assert [len(c) for c in A0.split_ops(ops)] == [3, 1]
    monkeypatch.setattr(A0, "MAX_RUN_OPS", 2)
    assert [len(c) for c in A0.split_ops(ops)] == [2, 2]


def test_too_few_seeds():
    with pytest.raises(ValueError, match="seeds"):
        A1.run_a1(make(), FakeRunner(), CFG, seeds(64))


# ---------------------------------------------------------------- the 2% rule

def confirm_reject_rate(p: float) -> float:
    n, t = A1.CONFIRM_TASKS, CFG["a1"]["max_probe_mean"]
    return A1.binom_tail(n, p, int(n * t) + 1)


def test_operating_characteristic_of_the_confirmation():
    assert confirm_reject_rate(0.005) < 0.001
    assert confirm_reject_rate(0.01) < 0.03
    assert confirm_reject_rate(0.03) > 0.85
    assert confirm_reject_rate(0.05) > 0.999


def test_single_screen_is_noisy_which_is_why_we_confirm():
    assert A1.binom_tail(64, 0.01, 2) > 0.13


def test_conclusive_threshold():
    def score(hits):
        return A1.ProbeScore(n=64, total=hits, nonzero=hits)
    assert score(8).conclusive(0.02) and not score(7).conclusive(0.02)
    assert score(2).exceeds(0.02) and not score(1).exceeds(0.02)
    assert not A1.ProbeScore(n=3, total=1, nonzero=1).exceeds(0.02)


def test_small_answer_space_is_not_a_false_positive():
    """Answers uniform over 0..199: a constant is right 0.5% of the time."""
    outcomes = [a1(rnd, generate=uniform(200), solve=SOLVE_B) for rnd in range(5)]
    assert [r.reasons for r in outcomes] == [[]] * 5
    # The naive rule (screen only) would have rejected most of them.
    assert sum("confirm" in r.data for r in outcomes) >= 4


@pytest.mark.parametrize("name, passed", [("anagram_checker", False), ("checksum_checker", True)])
def test_what_the_battery_has_learned_from_the_breakers(name, passed):
    """The first one got into the testnet pool and was broken there. The second one still needs a Breaker."""
    package = load_dir(Path(__file__).parents[1] / "adversaries" / name)
    result = A1.run_a1(package, FakeRunner(), CFG, seeds(A1.a1_seed_count(CFG)))
    assert (result.passed, result.reasons) == (passed, [] if passed else ["probe:digits_shuffled"])
