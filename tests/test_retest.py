"""Re-tests of accepted EPs: whose turn it is, what they change, and how they are audited."""

import asyncio
import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_audit import Sandbox, check, edit, failures  # noqa: E402
from test_full_loop import A, B, OWNER, ROOT, VAL, Net, step  # noqa: E402

from gymforge.assay.config import load_config  # noqa: E402
from gymforge.assay.retest import due_epoch, run_retest  # noqa: E402
from gymforge.audit.replay import WARN, TranscriptsOnly, render  # noqa: E402
from gymforge.ep.loader import load_dir  # noqa: E402
from gymforge.export.dashboard import collect  # noqa: E402
from gymforge.neurons import validator as v  # noqa: E402
from gymforge.panel.cache import TranscriptCache  # noqa: E402
from gymforge.panel.client import MockPanel, PanelUnavailable  # noqa: E402

CFG = load_config()
EPOCH = CFG["score"]["epoch_blocks"]


class Improved(MockPanel):
    """Normal in the Assay; passes nearly everything in a re-test, which asks about the top level only."""

    def prime(self, samples, levels):
        if {s.level for s in samples} == {levels - 1}:
            samples = [replace(s, level=-levels) for s in samples]
        super().prime(samples, levels)


def at_turn(net, ep_hash, wait=0):
    """Move the chain to the EP's next turn, ``wait`` epochs into it."""
    now = net.chain._block // EPOCH
    turn = next(e for e in range(now + 1, now + 11) if due_epoch(ep_hash, net.chain._block, e, CFG) == e)
    net.chain._block = (turn + wait) * EPOCH + 5
    return f"{ep_hash}-{turn}"


def test_every_ep_has_a_turn_in_every_period_and_no_epoch_has_too_many():
    hashes = [f"{i:02x}" * 32 for i in range(200)]
    turns = {h: [e for e in range(5, 45) if due_epoch(h, 4 * EPOCH, e, CFG) == e] for h in hashes}
    assert all(len(t) == 4 and {b - a for a, b in zip(t, t[1:])} == {10} for t in turns.values())
    assert all(10 <= sum(e in t for t in turns.values()) <= 30 for e in range(5, 45))
    h = hashes[7]
    first = turns[h][0]
    assert due_epoch(h, first * EPOCH, first, CFG) is None  # committed in that very epoch
    assert due_epoch(h, 0, first + 9, CFG) == first  # still owed until the next turn
    assert due_epoch(h, 0, first, {**CFG, "retest": {"every_epochs": 0}}) is None


@pytest.fixture
def net(tmp_path):
    net = Net(tmp_path, "simulated")
    net.runner = Sandbox()
    net.good, net.other = net.smith(A, "envs/modular-arithmetic"), net.smith(B, "envs/string-transform")
    return net


def test_a_saturated_ep_earns_nothing_until_a_later_retest_says_otherwise(net):
    val = net.validator(panel=Improved())
    before = step(val)[0]
    assert before[A] > 0 and before[B] > 0 and not val.retests
    key = at_turn(net, net.good)
    after = step(val)[0]
    done = val.retests[key]
    assert done.strong_top > 0.9 and done.saturation == 1.0 and A not in after
    assert val.records[net.good].status == "accepted"
    manifest = json.loads((net.tmp / "state" / "transcripts" / f"{key}.json").read_text())
    assert manifest["root"] == done.transcript_root and manifest["simulated"]
    assert {t["model"] for t in manifest["transcripts"]} == {"mock/strong-a", "mock/strong-b"}
    shown = {e["ep_hash"]: e["saturation"] for e in collect(net.tmp / "state")["eps"]}
    assert shown[net.good] == 1.0

    # Another validator, with other work behind it, picks the same EPs, seeds and answers.
    peer = v.Validator(net.chain, net.wallets[VAL], net.runner, net.tmp / "peer", cfg=net.cfg, fetch=net.fetch,
                       beacon=lambda rnd: b"sig%d" % rnd, panel=Improved())
    step(peer)
    assert peer.retests.keys() == val.retests.keys() and peer.retests[key].transcript_root == done.transcript_root

    calls = len(net.runner.calls)
    again = net.validator(panel=MockPanel())  # survives a restart, and is not repeated
    assert A not in step(again)[0] and len(net.runner.calls) == calls
    at_turn(net, net.good)
    assert step(again)[0][A] > 0


def test_nothing_is_retested_without_a_panel(tmp_path):
    net = Net(tmp_path)
    good = net.smith(A, "envs/modular-arithmetic")
    val = net.validator()
    step(val)
    at_turn(net, good)
    assert step(val)[0] == {A: 1.0} and not val.retests


def test_an_outage_leaves_the_retest_pending_and_the_income_alone(net, monkeypatch):
    val = net.validator(panel=Improved())
    before = step(val)[0]
    key = at_turn(net, net.good)

    async def forgotten(block):
        raise RuntimeError("state already discarded")

    def down(*a, **kw):
        raise PanelUnavailable(1, 2, "HTTP 503", True)

    with monkeypatch.context() as m:
        m.setattr(v, "run_retest", down)
        assert step(val)[0] == pytest.approx(before, abs=0.01)
        assert not val.retests[key].done and val.retests[key].drand_round
        result = check(net, panel=Improved())
        assert result.passed and not result.findings, render(result)  # it isn't late yet
        net.chain._block += 5 * EPOCH
        step(val)
        assert [(f.level, f.code) for f in check(net, panel=Improved()).findings if net.good[:12] in f.subject] \
            == [(WARN, "retest:late")]
    val.retests[key].drand_round = 0
    real = net.chain.block_time_of
    with monkeypatch.context() as m:
        m.setattr(net.chain, "block_time_of", lambda b: forgotten(b) if b % EPOCH == 0 else real(b))
        assert step(val)[0][A] > 0
    assert A not in step(val)[0] and val.retests[key].done


def test_only_accepted_eps_stay_on_the_books(net):
    val = net.validator(panel=Improved())
    step(val)
    key = at_turn(net, net.good)
    step(val)
    epoch = val.retests[key].epoch
    val.records[net.good].status = "broken"
    val._owe_retests(epoch + 500)
    assert [t.epoch for t in val.retests.values() if t.ep_hash == net.good] == [epoch]  # its last result
    val.records[net.good].status = "accepted"
    val._owe_retests(epoch + 500)
    assert len([t for t in val.retests.values() if t.ep_hash == net.good]) == 2


def test_real_transcripts_can_be_replayed_without_the_models(tmp_path):
    class Real(TranscriptsOnly):
        def complete_many(self, requests, on_result=None):
            out = [replace(c, status="ok", text="Answer: 1", error="") for c in super().complete_many(requests)]
            for i, c in enumerate(out):
                on_result(i, c)
            return out

    package, cache = load_dir(ROOT / "envs/modular-arithmetic"), TranscriptCache(tmp_path / "cache")
    ask = lambda panel, cache: run_retest(package, Sandbox(), CFG, b"sig", bytes(32), panel, cache)  # noqa: E731
    top, transcripts = ask(Real(), cache)
    again, replayed = ask(TranscriptsOnly(), cache)
    assert (top, transcripts.manifest()) == (again, replayed.manifest()) and top < 0.5
    assert len(transcripts.records) == CFG["retest"]["tasks"] * len(transcripts.models)
    with pytest.raises(PanelUnavailable):
        ask(TranscriptsOnly(), TranscriptCache(tmp_path / "empty"))


@pytest.fixture
def retested(net):
    val = net.validator(panel=Improved())
    step(val)
    net.key = at_turn(net, net.good, wait=4)
    step(val)
    assert val.retests[net.key].saturation == 1.0
    return net


def row(raw, net):
    return next(t for t in raw["retests"] if f"{t['ep_hash']}-{t['epoch']}" == net.key)


def test_an_honest_validator_passes(retested):
    for sample in (0, 1, None):
        result = check(retested, sample, panel=Improved())
        assert result.passed and not result.findings, render(result)
    assert result.checked["re-tests re-run"] == result.checked["re-tests"] >= 1
    assert check(retested, runner=None, panel=Improved()).passed


@pytest.mark.parametrize("change, codes", [
    ({"saturation": 0.0}, {"retest:record", "weights:differ"}),
    ({"drand_round": 7}, {"retest:drand_round"}),
    ({"decided_block": 1}, {"retest:record"}),
    ({"epoch": -1}, {"retest:not_due", "retest:missing", "weights:differ"}),
    ({"strong_top": None}, {"weights:differ"}),
])
def test_wrong_retests(retested, change, codes):
    edit(retested, lambda raw: row(raw, retested).update(change))
    assert failures(check(retested, panel=Improved())) == codes


def test_a_missing_retest(retested):
    edit(retested, lambda raw: raw["retests"].remove(row(raw, retested)))
    assert failures(check(retested, panel=Improved())) == {"retest:missing", "weights:differ"}


def test_an_invented_result_is_caught_by_running_it_again(retested):
    edit(retested, lambda raw: row(raw, retested).update(strong_top=0.4, saturation=0.0))
    asyncio.run(retested.chain.set_weights(retested.wallets[VAL], 0, {OWNER: 1.0}))
    assert not {c for c in failures(check(retested, panel=Improved())) if c.startswith("retest")}
    assert "retest:differs" in failures(check(retested, None, panel=Improved()))


def test_retests_have_no_place_in_a_state_without_a_panel(tmp_path):
    net = Net(tmp_path)
    net.runner = Sandbox()
    good = net.smith(A, "envs/modular-arithmetic")
    step(net.validator())
    edit(net, lambda raw: raw["retests"].append({"ep_hash": good, "epoch": 0, "strong_top": 1.0, "saturation": 1.0}))
    assert "retest:not_due" in failures(check(net))
