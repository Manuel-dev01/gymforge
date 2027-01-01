from pathlib import Path

import pytest

from gymforge.assay.a0_conformance import run_a0
from gymforge.ep.loader import load_dir
from helpers_assay import CFG, FakeRunner, make, seeds, static_ok  # noqa: F401

pytestmark = pytest.mark.usefixtures("static_ok")


def a0(**parts):
    return run_a0(make(**parts), FakeRunner(), CFG, seeds(8))


def gen(body: str, head: str = "import random, time\n") -> str:
    return head + "def generate(seed, level):\n    " + body.replace("\n", "\n    ") + "\n"


TASK = 'return {"prompt": f"%s", "meta": {"a": seed %% 1000, "b": level}}'


def test_honest_env_passes_in_separate_sandboxes():
    runner = FakeRunner()
    result = run_a0(make(), runner, CFG, seeds(8))
    assert (result.passed, result.reasons) == (True, [])
    generating = [c for c in runner.calls if any(kind == "generate" for kind, _ in c)]
    assert len(generating) == 2
    assert len(runner.calls) == 4


def test_ops_that_never_ran_are_not_results():
    assert run_a0(make(), FakeRunner(budget_ops=30), CFG, seeds(8)).reasons == ["generate_too_slow"]
    assert run_a0(make(), FakeRunner(budget_ops=45), CFG, seeds(8)).reasons == ["verify_too_slow"]


def test_small_level0_space_passes():
    small = gen('k = seed % 5 if level == 0 else seed\n' + TASK % "task {k} level {level}")
    assert a0(generate=small).passed


@pytest.mark.parametrize("parts, reason", [
    (dict(generate=gen(TASK % "task {seed} {level} {random.random()}")), "generate_nondeterministic"),
    (dict(generate=gen("random.seed(0)\n" + TASK % "same {level}")), "low_prompt_diversity"),
    (dict(generate=gen(TASK % "level is ignored {seed}")), "low_prompt_diversity"),
    # Identical on a naive re-run in the same order; only the reversed one sees it.
    (dict(generate=gen("N.append(1)\n" + TASK % "task {seed} {level} {len(N)}", "N = []\n")),
     "generate_nondeterministic"),
    (dict(generate=gen(TASK % " ")), "empty_prompt"),
    (dict(generate=gen(TASK % "{seed} {level} {'x' * 16000}")), "prompt_too_long"),
    (dict(generate=gen("raise ValueError")), "generate_exception"),
    (dict(generate=gen("raise TimeoutError")), "generate_timeout"),
    (dict(generate=gen("return 1")), "generate_bad_output"),
    (dict(solve="\ndef solve(task):\n    raise TimeoutError\n"), "solve_timeout"),
    (dict(solve="\nimport random\ndef solve(task):\n    return str(random.random())\n"), "solve_nondeterministic"),
    (dict(verify="\nimport random\ndef verify(task, response):\n    return random.random()\n"),
     "verify_nondeterministic"),
    (dict(verify="\nSEEN = []\ndef verify(task, response):\n    SEEN.append(1)\n    return len(SEEN) % 2\n"),
     "verify_nondeterministic"),
    (dict(verify="\ndef verify(task, response):\n    return 2.0\n"), "verify_bad_output"),
])
def test_rejections(parts, reason):
    result = a0(**parts)
    assert (result.passed, result.reasons) == (False, [reason])


def test_verify_crash_on_junk_is_reported_not_rejected():
    result = a0(verify="\ndef verify(task, response):\n    return float(int(response) == int(solve(task)))\n")
    assert result.passed and result.data["junk_verify_errors"] > 0


def test_static_check_codes_pass_through(static_ok):  # noqa: F811
    static_ok.static_check = lambda package: ["banned_import"]
    runner = FakeRunner()
    result = run_a0(make(), runner, CFG, seeds(8))
    assert result.reasons == ["banned_import"] and runner.calls == []


def test_only_tasks_with_one_right_answer_are_paid():
    """Otherwise one word in the manifest protects a broken checker from every Breaker."""
    shielded = load_dir(Path(__file__).parents[1] / "adversaries" / "shielded_checker")
    assert run_a0(shielded, FakeRunner(), CFG, seeds(8)).reasons == ["answer_mode_not_accepted"]
    before = {**CFG, "a0": {"determinism_seeds": 8}}  # config 0.4.0 and older
    assert run_a0(shielded, FakeRunner(), before, seeds(8)).passed
