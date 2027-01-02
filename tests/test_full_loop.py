"""Smiths, Breakers and a validator through every real stage, on a mock chain.

Only the sandbox (in-process) and the beacon are stand-ins.
"""

import asyncio
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import FakeRunner  # noqa: E402

from gymforge.assay.config import load_config
from gymforge.assay.report import AssayReport
from gymforge.breakers.claim import BreakClaim
from gymforge.chain.mock import MockChain, mock_wallet
from gymforge.ep.loader import load_dir
from gymforge.neurons import validator as v
from gymforge.neurons.breaker_miner import hunt, load_attacks, submit_claim
from gymforge.neurons.smith_miner import DirPublisher, submit
from gymforge.panel.client import MockPanel, PanelConfigError, PanelUnavailable
from gymforge.sandbox.base import SandboxError

ROOT = Path(__file__).resolve().parents[1]
DAY_BLOCKS = 7200
OWNER, VAL, A, B, C, BRK, BRK2 = range(7)


class Net:
    def __init__(self, tmp_path, mode="none"):
        self.chain, self.tmp = MockChain(), tmp_path
        self.wallets = [mock_wallet(n) for n in ("owner", "val", "a", "b", "c", "brk", "brk2")]
        for w in self.wallets:
            asyncio.run(self.chain.ensure_registered(w))
        self.publisher = DirPublisher(tmp_path / "public", "https://x")
        self.cfg = copy.deepcopy(load_config())
        self.cfg["panel"]["mode"] = mode
        self.runner = FakeRunner()

    def fetch(self, url):
        return (self.tmp / "public" / url.rsplit("/", 1)[1]).read_bytes()

    def validator(self, **kw):
        opts = dict(cfg=self.cfg, fetch=self.fetch, beacon=lambda rnd: b"sig%d" % rnd) | kw
        return v.Validator(self.chain, self.wallets[VAL], self.runner, self.tmp / "state", **opts)

    def smith(self, who, path):
        return asyncio.run(submit(self.chain, self.wallets[who], ROOT / path, self.publisher)).ep_hash

    def hunt(self, who):
        return asyncio.run(hunt(self.chain, self.wallets[who], ROOT / "attacks", self.publisher, FakeRunner(),
                                self.cfg, self.fetch, 0, rounds=1, pool=self.tmp / "state" / "validator_state.json"))

    def claim(self, who, *args, **kw):
        claim = BreakClaim.new(args[0], self.wallets[kw.get("as_", who)].hotkey.ss58_address, *args[1:])
        asyncio.run(submit_claim(self.chain, self.wallets[who], claim, self.publisher))
        return claim.claim_hash().hex()

    def patched(self, name="patched", fix=True):
        """The checksum checker, with its hole closed if ``fix``."""
        out = self.tmp / name
        out.mkdir()
        source = (ROOT / "adversaries/checksum_checker/env.py").read_text(encoding="utf-8")
        fixed = source.replace(" % 997", "") \
            if fix else source + "\nX = 1\n"
        (out / "env.py").write_text(fixed, encoding="utf-8")
        toml = (ROOT / "adversaries/checksum_checker/gymforge.toml").read_text(encoding="utf-8")
        (out / "gymforge.toml").write_text(toml.replace("0.1.0", "0.2.0"), encoding="utf-8")
        return out


def step(val):
    return asyncio.run(val.step())


@pytest.fixture
def net(tmp_path):
    return Net(tmp_path)


LEAKY = "adversaries/checksum_checker"


def test_a_break_moves_income_from_the_smith_to_the_breaker_and_the_burn(net):
    honest, leaky = net.smith(A, "envs/modular-arithmetic"), net.smith(B, LEAKY)
    val = net.validator()
    before = step(val)
    assert val.records[honest].status == val.records[leaky].status == "accepted"
    assert before[1] == {OWNER: 1.0}
    income = before[0][B]
    assert income > 0.3

    claims = net.hunt(BRK)
    assert [c.ep_hash for c in claims] == [leaky]
    after = step(val)
    assert val.records[leaky].status == "broken"
    assert B not in after[0]
    # The honest Smith gains nothing from the break: that share is burned.
    assert after[0] == pytest.approx({A: before[0][A], OWNER: income}, abs=1e-3)
    # Breaker pay is capped at half of what the EP would have earned: 0.5 * 75 / 25.
    assert after[1][BRK] == pytest.approx(1.5 * income, abs=1e-3)
    assert sum(after[1].values()) == pytest.approx(1.0)
    assert asyncio.run(net.chain.weights(1))[VAL] == pytest.approx(after[1])

    # Everything survives a restart, and nothing is assayed or judged twice.
    calls = len(net.runner.calls)
    again = step(net.validator())
    assert all(again[m] == pytest.approx(after[m], abs=1e-3) for m in (0, 1))
    assert len(net.runner.calls) == calls
    published = json.loads((net.tmp / "state" / "breaks" / f"{claims[0].claim_hash().hex()}.json").read_text())
    assert published["verdict"]["confirmed"] and published["claim"]["ep_hash"] == leaky


def test_breaking_your_own_ep_loses_money(net):
    net.smith(A, "envs/modular-arithmetic")
    net.smith(B, LEAKY)
    val = net.validator()
    income = step(val)[0][B] * 0.75
    net.hunt(BRK)  # the same person as B
    after = step(val)
    assert after[0].get(B, 0) * 0.75 + after[1][BRK] * 0.25 <= 0.5 * income + 1e-3


def test_break_pay_ends_after_the_horizon(net):
    net.smith(A, "envs/modular-arithmetic")
    net.smith(B, LEAKY)
    val = net.validator()
    step(val)
    net.hunt(BRK)
    assert BRK in step(val)[1]
    net.chain._block += 15 * DAY_BLOCKS
    weights = step(val)
    assert weights[1] == {OWNER: 1.0} and weights[0] == {A: 1.0}


def test_first_claim_wins_and_bad_claims_are_named(net):
    leaky, honest = net.smith(B, LEAKY), net.smith(A, "envs/modular-arithmetic")
    kind, program = load_attacks(ROOT / "attacks")[0]
    val = net.validator()
    step(val)
    first, second = net.claim(BRK, leaky, kind, program), net.claim(BRK2, leaky, kind, program)
    weights = step(val)
    assert [val.breaks[h].status for h in (first, second)] == ["confirmed", "rejected"]
    assert val.breaks[second].reasons == ["already_broken"]
    assert BRK in weights[1] and BRK2 not in weights[1]

    for args, extra, reason in [
        ((honest, "universal", "0"), {}, "pass_rate_too_low"),
        ((honest, kind, program), {"as_": BRK2}, "not_the_claimant"),
    ]:
        h = net.claim(C, *args, **extra)
        step(val)
        assert val.breaks[h].reasons == [reason]
    h = net.claim(C, "ab" * 32, "universal", "0")
    for _ in range(v.MAX_FETCH_ATTEMPTS):
        step(val)
    assert val.breaks[h].reasons == ["unknown_ep"]


def test_copies_are_rejected_in_commit_order_even_if_the_original_shows_up_late(net):
    original = net.smith(A, "envs/graph-shortest-path")
    copy_ = net.smith(B, "adversaries/renamed_copy")
    tar = net.tmp / "public" / f"{original}.tar"
    data = tar.read_bytes()
    tar.write_bytes(b"")  # unreachable at first
    real, down = net.fetch, {"on": True}

    def fetch(url):
        if down["on"] and original in url:
            raise v.FetchError("http_503")
        return real(url)

    val = net.validator(fetch=fetch)
    assert step(val)[0] == {B: 1.0}
    tar.write_bytes(data)
    down["on"] = False
    assert step(val)[0] == {A: 1.0}
    assert val.records[copy_].status == "rejected" and val.records[copy_].reasons == ["A4:novelty:code_copy", "A4:novelty:solved_by_earlier"]
    report = AssayReport.from_json((net.tmp / "state" / "reports" / f"{copy_}.json").read_text())
    assert report.verdict == "rejected" and report.stages_run == ["A0", "A1", "A4"]


def test_a_patch_earns_at_a_discount(net):
    net.smith(A, "envs/modular-arithmetic")
    leaky = net.smith(B, LEAKY)
    val = net.validator()
    step(val)
    fixed_dir = net.patched()
    early = net.smith(B, fixed_dir)
    assert step(val)[0].keys() == {A, B}
    assert val.records[early].status == "rejected"  # so far just a copy of a live EP

    net.hunt(BRK)  # B's latest reveal is the patch; the hole is found through the pool
    weights = step(val)
    patch = val.records[early]
    assert val.records[leaky].status == "broken"
    assert patch.status == "accepted" and patch.predecessor == leaky and all(patch.withstood.values())
    assert 0 < weights[0][B] < 0.7 * 0.5


def test_a_patch_must_fix_the_hole_and_come_from_the_author(net):
    net.smith(B, LEAKY)
    val = net.validator()
    step(val)
    net.hunt(BRK)
    step(val)
    cosmetic = net.smith(B, net.patched("cosmetic", fix=False))
    stolen = net.smith(C, net.patched("theft"))
    assert step(val)[0] == {OWNER: 1.0}
    assert val.records[cosmetic].reasons == ["A4:patch:still_broken"]
    assert val.records[stolen].reasons == ["A4:novelty:code_copy", "A4:novelty:solved_by_earlier"]


def test_simulated_panel_runs_every_stage_and_says_it_is_simulated(tmp_path):
    net = Net(tmp_path, "simulated")
    good, wrong = net.smith(A, "envs/modular-arithmetic"), net.smith(B, "adversaries/wrong_reference")
    panel = MockPanel()
    val = net.validator(panel=panel)
    step(val)
    raw = (tmp_path / "state" / "reports" / f"{good}.json").read_text()
    report = AssayReport.from_json(raw)
    assert report.stages_run == ["A0", "A1", "A2", "A3", "A4"] and report.q_basis == "scored"
    assert all(s.data["simulated"] for s in report.stages[2:])
    assert val.records[good].weak_pass and 0 < val.records[good].q <= 1
    assert json.loads((tmp_path / "state" / "transcripts" / f"{good}.json").read_text())["simulated"]
    # These "models" derive their answers from the reference, so they cannot dispute it.
    assert val.records[wrong].sound


def test_models_that_agree_on_another_answer_reject_a_wrong_reference(tmp_path):
    net = Net(tmp_path, "simulated")
    wrong = net.smith(B, "adversaries/wrong_reference")

    def truth(sample):
        total = 0
        for k, low, high in sample.task["meta"]["ranges"]:
            first, last = -(-low // k), high // k
            total += k * (last * (last + 1) - first * (first - 1)) // 2
        return str(total)

    val = net.validator(panel=MockPanel(truth=truth))
    step(val)
    assert val.records[wrong].status == "rejected"
    assert val.records[wrong].reasons == ["A3:consensus:reference_disputed"]


def test_a_trapdoor_no_model_can_solve_is_rejected(tmp_path):
    net = Net(tmp_path, "simulated")
    trap = net.smith(B, "adversaries/hash_trapdoor")
    val = net.validator(panel=MockPanel(solvable=False))
    assert step(val)[0] == {OWNER: 1.0}
    assert "A2:band:strong_never_passes" in val.records[trap].reasons


@pytest.mark.parametrize("outage", [PanelUnavailable(1, 2, "HTTP 503", True), SandboxError("docker")])
def test_outages_leave_items_pending(tmp_path, monkeypatch, outage):
    net = Net(tmp_path)
    leaky = net.smith(B, LEAKY)
    val = net.validator()

    def fail(*a, **kw):
        raise outage

    with monkeypatch.context() as m:
        m.setattr(v, "assess", fail)
        step(val)
        assert val.records[leaky].status == "pending"
    step(val)
    net.hunt(BRK)
    with monkeypatch.context() as m:
        m.setattr(v, "verify_break", fail)
        assert B in step(val)[0]
        assert [b.status for b in val.breaks.values()] == ["pending"]
    assert BRK in step(val)[1]


def test_real_panel_needs_an_endpoint(tmp_path, monkeypatch):
    for name in ("GF_PANEL_BASE_URL", "GF_PANEL_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(PanelConfigError):
        Net(tmp_path, "http").validator()
    with pytest.raises(ValueError):
        Net(tmp_path, "typo").validator()


def test_income_of_a_deregistered_smith_is_burned(net):
    net.smith(A, "envs/modular-arithmetic")
    net.smith(B, "envs/string-transform")
    val = net.validator()
    share = step(val)[0][B]
    net.chain._neurons[B] = "newcomer"
    assert step(val)[0][OWNER] == pytest.approx(share, abs=1e-3)


def test_shipped_attacks_do_not_break_honest_envs(net):
    net.smith(A, "envs/arithmetic-chains")
    assert net.hunt(BRK) == []
    assert load_dir(ROOT / LEAKY).manifest.answer_mode == "unique"
