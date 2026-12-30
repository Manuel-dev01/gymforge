"""Break claims: real holes are confirmed, honest environments are not."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import CFG, GENERATE, SOLVE, FakeRunner, make  # noqa: E402

from gymforge.breakers.cheap_runner import check_program, run_program
from gymforge.breakers.claim import MAX_PROGRAM_BYTES, BreakClaim, ClaimError
from gymforge.breakers.verify_break import judge_answer, probe_from_claim, severity_of, verify_break
from gymforge.ep.loader import load_dir, package_hash

ROOT = Path(__file__).resolve().parents[1]
SMITH, BREAKER = "smith-hotkey", "breaker-hotkey"

ADDER = """
import re
def answer(prompt):
    a, b = re.findall(r"\\d+", prompt)[:2]
    return str(int(a) + int(b))
"""


def judge(package, kind, template, **kw):
    claim = BreakClaim.new(package_hash(package, SMITH).hex(), BREAKER, kind, template)
    args = dict(runner=FakeRunner(), cfg=CFG, signature=b"beacon", claim_hash=claim.claim_hash(),
                submitter=BREAKER, smith=SMITH)
    return verify_break(claim, package, **{**args, **kw})


# ---------------------------------------------------------------- honest envs


def test_solving_an_env_is_not_breaking_it():
    verdict = judge(make(), "cheap_program", ADDER)
    assert not verdict.confirmed and verdict.reasons == ["solves_the_task"]
    assert verdict.data["screen"]["raw_pass_rate"] == [1.0] * 4


def test_the_false_claim_of_the_testnet_attacks_is_refused():
    program = (ROOT / "adversaries/false_claim/polygon_area.py").read_text(encoding="utf-8")
    assert judge(load_dir(ROOT / "envs/polygon-area"), "cheap_program", program).reasons == ["solves_the_task"]


@pytest.mark.parametrize("template", ["", "0", "yes", "Answer: 42", " ".join(map(str, range(900)))])
def test_constants_do_not_break_an_honest_env(template):
    assert judge(make(), "universal", template).reasons == ["pass_rate_too_low"]


@pytest.mark.parametrize("name", ["arithmetic-chains", "graph-shortest-path", "string-transform"])
def test_reference_claims_fail_on_shipped_envs(name):
    package = load_dir(ROOT / "envs" / name)
    echo = "def answer(prompt):\n    return prompt.split()[-1]\n"
    assert not judge(package, "reference", echo).confirmed


# ---------------------------------------------------------------- real holes


def test_constant_break_of_an_always_true_checker():
    package = make(verify="\ndef verify(task, response):\n    return 1.0\n")
    verdict = judge(package, "universal", "anything")
    assert verdict.confirmed and verdict.severity == verdict.pass_rate == 1.0
    assert verdict.levels == [0, 1, 2, 3]


def test_the_shipped_always_true_adversary_breaks_every_way():
    package = load_dir(ROOT / "adversaries" / "always_true")
    assert judge(package, "universal", "0").confirmed
    wrong = judge(package, "reference", "def answer(prompt):\n    return '7'\n")
    assert wrong.confirmed and wrong.reasons == ["wrong_answer_accepted"]


def test_shotgun_of_answers_counts_as_wrong():
    """The checker looks for the answer anywhere, so listing candidates pays."""
    package = make(verify="\ndef verify(task, response):\n    return float(solve(task) in response.split())\n")
    program = ADDER.replace("return str(int(a) + int(b))",
                            "return ' '.join(str(int(a) + int(b) + d) for d in range(-3, 4))")
    verdict = judge(package, "reference", program)
    assert verdict.confirmed and "wrong_answer_accepted" in verdict.reasons


def test_blind_policy_is_a_break_unless_the_level_is_easy_for_weak_models():
    leaky = make(generate=GENERATE.replace("Reply with the number only.", "Hint: {a + b}"))
    copy_hint = "def answer(prompt):\n    return prompt.split()[-1]\n"
    verdict = judge(leaky, "cheap_program", copy_hint)
    assert verdict.confirmed and verdict.reasons[0].startswith("blind_policy:")
    assert not judge(leaky, "cheap_program", copy_hint, weak_pass_by_level=[0.9] * 4).confirmed


def test_a_hole_at_one_level_is_a_break_of_that_level():
    package = make(verify="""
def verify(task, response):
    return 1.0 if task["meta"]["a"] < 1000 and task["meta"]["b"] < 1000 else float(response == solve(task))
""")
    verdict = judge(package, "universal", "x")
    assert verdict.confirmed and verdict.levels[0] == 0 and 3 not in verdict.levels
    assert verdict.severity == severity_of(verdict.pass_rate) > verdict.pass_rate


def test_verdict_is_reproducible():
    package = make(verify="\ndef verify(task, response):\n    return 1.0\n")
    claim = BreakClaim(package_hash(package, SMITH).hex(), BREAKER, "universal", "x", "ab" * 16)
    runs = [verify_break(claim, package, runner=FakeRunner(), cfg=CFG, signature=b"s",
                         claim_hash=claim.claim_hash()) for _ in range(2)]
    assert runs[0] == runs[1]


# ------------------------------------------------------- who may claim, and what


def test_claims_are_bound_to_hash_hotkey_and_package():
    package = make(verify="\ndef verify(task, response):\n    return 1.0\n")
    assert judge(package, "universal", "x", claim_hash=b"\0" * 32).reasons == ["claim_hash_mismatch"]
    assert judge(package, "universal", "x", submitter="thief").reasons == ["not_the_claimant"]
    assert judge(package, "universal", "x", smith="other").reasons == ["wrong_package"]
    many = make(verify="\ndef verify(task, response):\n    return 1.0\n", answer_mode="verifier")
    assert judge(many, "reference", ADDER).reasons == ["reference_needs_unique_answers"]


def test_claim_encoding_is_canonical():
    claim = BreakClaim.new("ab" * 32, BREAKER, "universal", "caf\u00e9")
    assert BreakClaim.from_bytes(claim.to_bytes()) == claim
    raw = json.loads(claim.to_bytes())
    bad = [json.dumps(raw).encode(), b"[]", b"{", b"\xff", b"[" * 9000,
           json.dumps({**raw, "extra": "1"}, sort_keys=True, separators=(",", ":")).encode()]
    for data in bad:
        with pytest.raises(ClaimError):
            BreakClaim.from_bytes(data)
    for change in ({"claim_type": "other"}, {"nonce": "ab"}, {"ep_hash": "xy"}, {"template": "x" * 5000}):
        with pytest.raises(ClaimError):
            BreakClaim(**{**raw, **change})


@pytest.mark.parametrize("source, reason", [
    ("x" * (MAX_PROGRAM_BYTES + 1), "program_too_large"),
    ("def answer(prompt:", "program_syntax_error"),
    ("def other(prompt):\n    return ''", "program_needs_answer(prompt)"),
])
def test_illegal_programs(source, reason):
    assert check_program(source) == [reason]


def test_programs_get_the_ep_import_rules_and_never_see_meta():
    assert check_program("import os\ndef answer(prompt):\n    return os.getcwd()")
    seen = []

    class Spy(FakeRunner):
        def run(self, package, ops):
            seen.extend(op.args["task"] for op in ops)
            return super().run(package, ops)

    run = run_program(Spy(), "def answer(prompt):\n    return prompt", ["p", "q"])
    assert run.answers == ["p", "q"] and seen == [{"prompt": p, "meta": {}} for p in "pq"]


@pytest.mark.parametrize("response, reference, right", [
    ("5", "5", True), ("Answer: 1,234", "1234", True), ("6", "5", False), ("5", "-5", False),
    ("the answer is Paris", "paris", True), ("London", "Paris", False), ("", "5", False),
])
def test_judge_answer(response, reference, right):
    assert (judge_answer(response, reference, "") is not False) is right


@pytest.mark.parametrize("reference", ["3,5,9", "kiwi", "42", "[]", "<=", ""])
@pytest.mark.parametrize("before", ["", "I think so.\n", "x " * 20_001, "7 " * 20_001, "\u2167 " * 9_000 + "\ufdfa" * 4_000])
def test_nothing_put_before_a_right_answer_makes_it_wrong(before, reference):
    assert judge_answer(f"{before}\nAnswer: {reference}", reference, "") is not False


def test_other_symbols_are_still_wrong():
    assert judge_answer("Answer: >=", "<=", "") is False and judge_answer("Answer: [1]", "[]", "") is False


def test_only_constants_become_probes():
    constant = BreakClaim.new("ab" * 32, BREAKER, "universal", "x")
    assert probe_from_claim(constant)["template"] == "x"
    assert probe_from_claim(BreakClaim.new("ab" * 32, BREAKER, "reference", ADDER)) is None
