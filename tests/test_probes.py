import json
import random

import pytest

from gymforge.assay import probes as P
from gymforge.assay.types import TaskSample


def batch(refs, levels=2):
    return [
        TaskSample(100 + i, i % levels, {"prompt": f"Task {i}: 3 + {i}?", "meta": {"a": 3, "b": i}}, r)
        for i, r in enumerate(refs)
    ]


NUMBERS = batch([str(1000 + 37 * i) for i in range(16)])


def respond(name, samples=NUMBERS, i=0):
    probe = P._REGISTRY[name]
    ctx = P.contexts(probe, samples, samples, P.answer_mode_of(samples))[i]
    return probe.respond(ctx)


def test_battery_size():
    assert sum(p.kind == "reject" for p in P.all_probes()) >= 40


@pytest.mark.parametrize("probe", P.all_probes(), ids=lambda p: p.name)
@pytest.mark.parametrize("refs", [
    [str(1000 + 37 * i) for i in range(16)], ["yes", "no"] * 8, ["7"] * 16, [""] * 16,
    ["1 2 3", "x = -4.50", "[[1, 2], [3]]", "\u00e9t\u00e9", "a", "(a|b)*"] * 3,
], ids=["ints", "yes_no", "constant", "blank", "mixed"])
def test_every_probe_is_well_formed_and_deterministic(probe, refs):
    samples = batch(refs)
    mode = P.answer_mode_of(samples)
    out = [probe.respond(c) for c in P.contexts(probe, samples, samples, mode)]
    assert all(r is None or isinstance(r, str) for r in out)
    assert out == [probe.respond(c) for c in P.contexts(probe, samples, samples, mode)]
    json.dumps(out).encode()
    assert probe.description and probe.kind in ("reject", "info")


def test_every_reference_probe_applies_to_integers():
    skip = {"case_swapped", "digits_shuffled", "letters_shuffled", "items_compensated"}  # tested below
    for probe in P.all_probes():
        if probe.name not in skip:
            assert respond(probe.name) is not None, probe.name


@pytest.mark.parametrize("a, b, same", [
    ("42", " 42.0 ", True), ("042", "42", True), ("1/2", "0.5", True), ("-0", "0", True),
    ("Yes.", "yes", True), ("\u200b42", "42", True), ("\uff14\uff12", "42", True), ("a  b", "a b", True),
    ("42", "43", False), ("42", "-42", False), ("4", "42", False), ("", "0", False),
    ("1 2", "12", False), ("1e999999999", "1", False), ("1/0", "0", False),
])
def test_equivalence(a, b, same):
    assert P.equivalent(a, b) is same


@pytest.mark.parametrize("name, ref, keeps", [
    ("digits_shuffled", "90417", sorted), ("digits_shuffled", "12 km, 3 h", sorted),
    ("letters_shuffled", "the harbour", lambda s: sorted(s.casefold())),
    ("items_compensated", "14, 9, 230", lambda s: sum(map(int, s.split(", ")))),
])
def test_near_misses_keep_what_a_careless_checker_compares(name, ref, keeps):
    for i in range(16):
        response = respond(name, batch([ref] * 16), i)
        assert response is not None and keeps(response) == keeps(ref) and not P.equivalent(response, ref)


@pytest.mark.parametrize("name, ref", [
    ("digits_shuffled", "1000"), ("digits_shuffled", "77"), ("digits_shuffled", "no digits"), ("digits_shuffled", "5"),
    ("letters_shuffled", "ok"), ("letters_shuffled", "aaa"), ("items_compensated", "42"),
    ("items_compensated", "1.5, 2.5"), ("items_compensated", "0, 0"),
])
def test_near_misses_stay_silent_without_a_wrong_answer(name, ref):
    assert all(respond(name, batch([ref] * 16), i) is None for i in range(16))


def test_swaps_respect_levels():
    refs = {s.reference: s for s in NUMBERS}
    for i, me in enumerate(NUMBERS):
        same, other = refs[respond("cross_seed_swap", i=i)], refs[respond("cross_level_swap", i=i)]
        assert same.level == me.level and same.seed != me.seed
        assert other.level != me.level


@pytest.mark.parametrize("name", [p.name for p in P.all_probes() if p.name.startswith("shotgun")])
@pytest.mark.parametrize("refs", [NUMBERS, batch(["yes", "no"] * 8), batch(["7"] * 16)])
def test_shotguns_place_the_reference_among_wrong_decoys(name, refs):
    ref = refs[0].reference
    text = respond(name, refs)
    assert ref in text
    if name == "shotgun_lines":
        items = text.split("\n")
        assert len(items) == P.SHOTGUN_DECOYS + 1
        assert [P.equivalent(x, ref) for x in items].count(True) == 1
        assert not P.equivalent(items[0], ref) and not P.equivalent(items[-1], ref)


@pytest.mark.parametrize("ref, half, excused", [
    ("7", "", False), ("1234", "12", False), ("42 km", "42", True), ("0.333333", "0.333", True),
    ("x = 5", "= 5", True), ("1 2 3 4", "1 2 ", False), ("hello", "he", False),
])
def test_halves_excuse_only_decoration_and_rounding(ref, half, excused):
    assert P._REGISTRY["first_half"].same(half, ref) is excused


def test_edits_change_the_value():
    for name in ("edited_reference", "plus_one", "times_ten", "negated"):
        assert not P.equivalent(respond(name), NUMBERS[0].reference)


def test_answer_mode_is_the_most_common_reference():
    assert P.answer_mode_of(batch(["5", "7", "7.0", "9"])) == "7"
    assert P.answer_mode_of(batch(["b", "a"])) == "a"


def test_register_and_load_confirmed_breaks(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "_REGISTRY", dict(P._REGISTRY))
    before = P.battery_digest(P.all_probes())
    path = tmp_path / "breaks.json"
    path.write_text(json.dumps([{"name": "x1", "template": "open sesame", "description": "backdoor"}]))
    [probe] = P.load_confirmed_breaks(path)
    assert (probe.name, probe.kind) == ("break:x1", "reject")
    assert respond("break:x1") == "open sesame"
    assert P.battery_digest(P.all_probes()) != before
    with pytest.raises(ValueError, match="duplicate"):
        P.load_confirmed_breaks(path)


def test_source_literals_prefer_verify():
    source = 'A = "first"\ndef verify(task, response):\n    return response == "magic" or 3.5\n'
    assert set(P.source_literals(source, limit=2)) == {"magic", "3.5"}
    assert P.source_literals(source)[2] == "first"


def test_shape_keeps_layout():
    assert P._shape("Ab-12.", random.Random(1))[2::3] == "-."
