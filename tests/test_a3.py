import pytest

from gymforge.assay.a2_learnability import Transcript, Transcripts, run_a2
from gymforge.assay.a3_consensus import normalize_answer, run_a3
from gymforge.assay.config import load_config
from gymforge.assay.types import TaskSample
from gymforge.panel.client import MockPanel
from test_a2 import SOURCE, InProcessRunner, assay, pkg

CFG = load_config()


def transcripts(rows, tiers=("strong", "strong")):
    """rows: per task, a (text, passed[, status]) per model; the reference is always "12"."""
    samples = [TaskSample(i, 0, {"prompt": str(i), "meta": {}}, "12") for i in range(len(rows))]
    records = []
    for i, row in enumerate(rows):
        for m, cell in enumerate(row):
            text, passed, status = (*cell, "ok")[:3]
            outcome = "pass" if passed else "wrong_value" if status == "ok" else status
            records.append(Transcript(i, 0, f"m{m}", tiers[m], status, text, float(passed), outcome, "k", "h", 0.0))
    return Transcripts(samples, records, 1, [(f"m{m}", t) for m, t in enumerate(tiers)], "t", False)


GOOD = [("Answer: 12", True)] * 2
DISPUTE = [("Answer: 13", False), ("so\nAnswer: 13.0", False)]
SPLIT = [("Answer: 13", False), ("Answer: 14", False)]


@pytest.mark.parametrize("a,b", [
    ("12", "12.0"), ("1,234", "1234"), ("$\\boxed{7}$", "7"), ("**Paris.**", "paris"), ("1/2", "0.5"),
    ("[1, 2]", "[1,2]"), ("\u22125", "-5"), ("a  b", "a b"), ("\uff11\uff12", "12"),
])
def test_normalisation_merges_formats(a, b):
    assert normalize_answer(a) == normalize_answer(b)


@pytest.mark.parametrize("a,b", [("1,2", "12"), ("1/0", "0"), ("a b", "ab"), ("12", "-12"), ("1,23", "123")])
def test_normalisation_keeps_values_apart(a, b):
    assert normalize_answer(a) != normalize_answer(b)


@pytest.mark.parametrize("bad,passed,multiplier", [
    (0, True, 1.0), (4, True, 1.0), (5, True, 0.3), (10, True, 0.3), (11, False, 0.0),
])
def test_thresholds(bad, passed, multiplier):
    r = run_a3(pkg(), transcripts([DISPUTE] * bad + [GOOD] * (100 - bad)), None, CFG)
    assert (r.passed, r.data["multiplier"], r.data["rate"]) == (passed, multiplier, bad / 100)
    assert r.reasons == ([] if passed else ["consensus:reference_disputed"])
    assert len(r.data["disagreements"]) == bad and r.data["simulated"] is False


def test_only_agreement_against_the_reference_counts():
    assert run_a3(pkg(), transcripts([SPLIT] * 10), None, CFG).data["rate"] == 0
    one_strong_one_weak = transcripts([DISPUTE] * 10, ("strong", "weak"))
    with pytest.raises(ValueError):
        run_a3(pkg(), one_strong_one_weak, None, CFG)


def test_giving_up_in_the_same_words_is_not_a_dispute():
    give_up = [("I cannot work this out.", False)] * 2
    r = run_a3(pkg(), transcripts([give_up] * 10 + [GOOD] * 10), None, CFG)
    assert r.passed and r.data["rate"] == 0 and r.data["comparable"] == 10


def test_a_prompt_that_asks_for_the_bare_value_cannot_dodge_the_check():
    assert not run_a3(pkg(), transcripts([[("13", False)] * 2] * 10), None, CFG).passed


def test_a_correct_answer_in_another_format_never_counts():
    # verify() accepted a form that the normaliser doesn't equate with the reference.
    accepted = [("Answer: a dozen", True), ("Answer: a dozen", True)]
    # The same answer, accepted once and rejected once for its surrounding text.
    half = [("Answer: a dozen", True), ("Answer: a dozen", False)]
    # Rejected both times on format alone.
    strict = [("Answer: 12.0", False), ("Answer: 12.0", False)]
    r = run_a3(pkg(), transcripts([accepted, half, strict] * 5), None, CFG)
    assert r.data["rate"] == 0 and r.data["multiplier"] == 1.0


def test_unusable_replies_neither_dispute_nor_dilute():
    cut = [("Answer: 13", False, "truncated")] * 2
    r = run_a3(pkg(), transcripts([cut] * 10), None, CFG)
    assert r.data["comparable"] == 0 and r.data["rate"] == 0
    # 20 tasks, 12 comparable, 2 disputed: 2/12, not 2/20.
    assert not run_a3(pkg(), transcripts([cut] * 8 + [DISPUTE] * 2 + [GOOD] * 10), None, CFG).passed
    # 20 tasks, 2 comparable, 1 disputed: 1/10, not 1/2.
    assert run_a3(pkg(), transcripts([cut] * 18 + [DISPUTE, GOOD]), None, CFG).data["rate"] == 0.1


def test_verifier_mode_is_skipped_visibly():
    r = run_a3(pkg(mode="verifier"), transcripts([DISPUTE] * 10), None, CFG)
    assert r.passed and r.data["skipped"] == "verifier_mode" and r.data["multiplier"] == 1.0


def test_wrong_reference_solver_is_caught_end_to_end():
    wrong = SOURCE.replace('str(task["meta"]["x"])', 'str(task["meta"]["x"] + 1)')
    panel = MockPanel(truth=lambda s: str(s.task["meta"]["x"]))
    _, t = run_a2(pkg(wrong), InProcessRunner(), CFG, range(48), panel)
    r = run_a3(pkg(wrong), t, t.references(), CFG)
    assert r.reasons == ["consensus:reference_disputed"] and r.data["simulated"] is True
    honest = run_a3(pkg(), assay(MockPanel())[1], None, CFG)
    assert honest.passed and honest.data["multiplier"] == 1.0
