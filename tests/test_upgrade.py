"""New rules on a live subnet: who is tested again, who is paid meanwhile, and what an auditor sees."""

import asyncio
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_audit import GOOD, Sandbox, check, edit, ep, failures  # noqa: E402
from test_full_loop import A, B, BRK, C, LEAKY, Net, step  # noqa: E402

from gymforge.assay.config import PAST, config_digest, load_config  # noqa: E402
from gymforge.audit.replay import WARN, render  # noqa: E402
from gymforge.sandbox.base import SandboxError  # noqa: E402

OPEN = "examples/regex-synthesis"  # several right answers: paid until 0.4.0


def rules_0_5_0():
    cfg = copy.deepcopy(load_config())
    cfg["config_version"] = "0.5.0"
    del cfg["limits"]["cross_s"], cfg["a4"]["max_hidden_share"], cfg["a4"]["cross_solve"]
    return cfg


def rules_0_4_0():
    cfg = rules_0_5_0()
    cfg["config_version"] = "0.4.0"
    del cfg["a0"]["answer_modes"]
    return cfg


@pytest.fixture
def net(tmp_path):
    """A pool settled under 0.4.0: an honest EP, one that the new rules refuse, and a broken one."""
    net = Net(tmp_path)
    net.runner, net.new, net.cfg = Sandbox(), net.cfg, rules_0_4_0()
    net.ids = {"good": net.smith(A, GOOD), "open": net.smith(C, OPEN), "leaky": net.smith(B, LEAKY)}
    val = net.validator()
    step(val)
    net.hunt(BRK)
    net.before = step(val)
    assert {net.ids[k]: s for k, s in (("good", "accepted"), ("open", "accepted"), ("leaky", "broken"))} == {
        h: r.status for h, r in val.records.items()}
    return net


def upgraded(net, **kw):
    net.cfg = net.new
    return net.validator(**kw)


def test_the_old_rules_are_on_file():
    assert PAST[config_digest(rules_0_4_0())] == "0.4.0"
    assert PAST[config_digest(rules_0_5_0())] == "0.5.0"
    assert config_digest(load_config()) not in PAST, "config.yaml changed back, or PAST names the current rules"


def test_what_is_still_paid_must_pass_the_new_rules(net):
    val = upgraded(net)
    assert {h for h, r in val.records.items() if r.recheck} == {net.ids["good"], net.ids["open"]}
    after = step(val)
    good, refused, leaky = (val.records[net.ids[k]] for k in ("good", "open", "leaky"))
    assert (good.status, refused.status, leaky.status) == ("accepted", "rejected", "broken")
    assert refused.reasons == ["A0:answer_mode_not_accepted"] and refused.q == 0 and not refused.sound
    assert A in after[0] and C not in after[0] and after[0][A] > net.before[0][A]
    assert BRK in after[1]  # earned under the old rules
    assert not any(r.recheck for r in val.records.values())

    # A restart is not another upgrade.
    calls = len(net.runner.calls)
    again = net.validator()
    assert all(row == pytest.approx(after[m], abs=1e-3) for m, row in step(again).items())
    assert len(net.runner.calls) == calls and len(again.upgrades) == 1


def test_the_old_verdict_counts_until_the_new_one_is_in(net, monkeypatch):
    val = upgraded(net)
    monkeypatch.setattr(net.runner, "run", lambda *a: (_ for _ in ()).throw(SandboxError("no docker")))
    during, good = step(val), net.ids["good"]
    assert A in during[0] and BRK in during[1]
    assert C not in during[0]  # refused by its manifest, which takes no sandbox
    monkeypatch.undo()
    val = net.validator()  # also across a restart
    assert [h for h, r in val.records.items() if r.recheck] == [good] and len(val.upgrades) == 1
    assert A in step(val)[0] and not val.records[good].recheck


@pytest.mark.parametrize("sample", [0, None])
def test_an_audit_after_the_upgrade(net, sample):
    step(upgraded(net))
    result = check(net, sample)
    assert result.passed, render(result)
    assert {(f.level, f.code) for f in result.findings} == {("note", "report:earlier_rules")}
    assert net.ids["leaky"][:12] in result.findings[0].subject


def test_an_audit_before_the_new_weights_are_on_chain(net):
    asyncio.run(upgraded(net).step(set_weights=False))
    result = check(net)
    assert result.passed, render(result)
    assert "weights:before_upgrade" in {f.code for f in result.findings if f.level == WARN}


def test_skipping_the_new_tests_is_caught(net):
    old = (net.tmp / "state" / "reports" / f"{net.ids['open']}.json").read_bytes()
    was = ep(json.loads((net.tmp / "state" / "validator_state.json").read_text("utf-8")), net.ids["open"])
    step(upgraded(net))
    (net.tmp / "state" / "reports" / f"{net.ids['open']}.json").write_bytes(old)
    edit(net, lambda raw: ep(raw, net.ids["open"]).update(was))
    assert "recheck:missing" in failures(check(net))
    # Saying that it is still to be done helps for a few epochs only.
    edit(net, lambda raw: ep(raw, net.ids["open"]).update(recheck=True))
    assert "recheck:missing" not in failures(check(net))
    net.chain._block += 4 * net.cfg["score"]["epoch_blocks"]
    assert "recheck:missing" in failures(check(net))


def test_only_official_rules_excuse_an_old_report(net):
    step(upgraded(net))
    edit(net, lambda raw: raw["upgrades"][0].update({"from": "0" * 16}))
    assert {"upgrade:unknown_rules", "report:config_digest"} <= failures(check(net))
    edit(net, lambda raw: raw.update(upgrades=[]))
    assert "report:config_digest" in failures(check(net))
    edit(net, lambda raw: raw.update(upgrades=[{"from": config_digest(rules_0_4_0()), "block": 1}]))
    assert "report:config_digest" in failures(check(net))  # committed after those rules had gone


def test_a_package_that_was_broken_meanwhile_is_left_alone(net):
    val = upgraded(net)
    rec = val.records[net.ids["open"]]
    rec.status = "broken"
    val.recheck(rec)
    assert rec.status == "broken" and not rec.recheck
