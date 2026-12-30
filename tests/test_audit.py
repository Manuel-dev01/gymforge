"""`gymforge audit` against an honest validator and against ones that cheat.

Real stages on a mock chain; only the sandbox and the beacon are stand-ins.
"""

import asyncio
import copy
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import FakeRunner  # noqa: E402
from test_full_loop import A, B, BRK, C, LEAKY, OWNER, VAL, Net, step  # noqa: E402

from gymforge.assay.report import AssayReport  # noqa: E402
from gymforge.audit.replay import FAIL, AuditError, audit, render  # noqa: E402
from gymforge.chain.seeds import DrandUnavailable  # noqa: E402
from gymforge.neurons.smith_miner import DirPublisher  # noqa: E402

GOOD = "envs/modular-arithmetic"


class Sandbox(FakeRunner):
    secure = True


def beacon(rnd):
    return b"sig%d" % rnd


def make(tmp_path, mode="none"):
    """Two honest EPs, a copy, a fake checker, a leaky EP and its break; all settled."""
    net = Net(tmp_path, mode)
    net.runner = Sandbox()
    net.ids = {"good": net.smith(A, GOOD), "leaky": net.smith(B, LEAKY)}
    val = net.validator()
    step(val)
    net.hunt(BRK)
    net.ids["bad"] = net.smith(C, "adversaries/always_true")
    net.ids["patch"] = net.smith(B, net.patched())
    step(val)
    net.ids["claim"] = next(iter(val.breaks))
    return net


@pytest.fixture(scope="module")
def settled(tmp_path_factory):
    return make(tmp_path_factory.mktemp("settled"))


@pytest.fixture
def net(settled, tmp_path):
    """A private copy: tests tamper with the state and the chain."""
    mine = copy.copy(settled)
    mine.chain, mine.tmp = copy.deepcopy(settled.chain), tmp_path / "net"
    shutil.copytree(settled.tmp, mine.tmp)
    mine.publisher = DirPublisher(mine.tmp / "public", "https://x")
    return mine


def check(net, sample=0, **kw):
    options = dict(runner=Sandbox(), sample=sample, sample_seed=1, beacon=beacon, fetch=net.fetch) | kw
    return asyncio.run(audit(net.chain, net.tmp / "state", net.tmp / f"audit-{id(kw)}", **options))


def failures(result):
    return {f.code for f in result.findings if f.level == FAIL}


def edit(net, change, name="validator_state.json"):
    path = net.tmp / "state" / name
    raw = json.loads(path.read_text("utf-8"))
    change(raw)
    path.write_text(json.dumps(raw), "utf-8")


def ep(raw, ep_hash):
    return next(r for r in raw["eps"] if r["ep_hash"] == ep_hash)


def forge_report(net, ep_hash, change):
    """Edit a report and give it a matching digest, as a cheating validator would."""
    path = net.tmp / "state" / "reports" / f"{ep_hash}.json"
    raw = json.loads(path.read_text("utf-8"))
    raw.pop("digest")
    change(raw)
    path.write_text(AssayReport.from_dict(raw).to_json(), "utf-8")


def pay(net, row, mechid=0):
    """Set a row on chain, and log it as if it were the result of the last settlement."""
    asyncio.run(net.chain.set_weights(net.wallets[VAL], mechid, row))

    def log(raw):
        last = [e for e in raw["weight_log"] if e["mechid"] == mechid][-1]
        raw["weight_log"].append({**last, "row": {str(u): w for u, w in row.items()}})

    edit(net, log)


@pytest.mark.parametrize("sample", [0, 1, None])
def test_an_honest_validator_passes(net, sample):
    result = check(net, sample)
    assert result.passed and not result.findings, render(result)
    assert result.checked["commitments"] == 5 and result.checked["weight rows"] == 2
    if sample is None:
        assert result.checked["assays re-run"] == result.checked["EPs"] == 4
        assert result.checked["breaks re-run"] == 1
    assert "AUDIT PASSED" in render(result)


def test_auditing_needs_no_sandbox_and_changes_nothing(net):
    before = {p: p.read_bytes() for p in (net.tmp / "state").rglob("*") if p.is_file()}
    assert check(net, 5, runner=None).passed
    assert before == {p: p.read_bytes() for p in (net.tmp / "state").rglob("*") if p.is_file()}


def test_simulated_panel_is_replayed(tmp_path):
    net = make(tmp_path, "simulated")
    result = check(net, None)
    assert result.passed, render(result)
    assert result.checked["assays re-run"] == 4


def test_weights_that_are_not_the_settlement(net):
    pay(net, {A: 1.0})
    assert failures(check(net)) == {"weights:differ"}


def test_weights_on_chain_that_were_never_published(net):
    asyncio.run(net.chain.set_weights(net.wallets[VAL], 0, {C: 1.0}))
    result = check(net)
    assert failures(result) == {"weights:not_published", "weights:differ"}
    assert result.weights["0"]["largest_difference"] == pytest.approx(1.0)


def test_commit_reveal_lag_is_not_an_offence(net):
    """The chain still shows the previous weights while the state has moved on."""
    old = asyncio.run(net.chain.weights(0))[VAL]
    net.smith(A, "envs/string-transform")
    new = step(net.validator())[0]
    assert abs(new[A] - old[A]) > 0.05
    asyncio.run(net.chain.set_weights(net.wallets[VAL], 0, old))
    result = check(net)
    assert result.passed and result.checked["weight rows"] == 2, render(result)


def test_an_inflated_score(net):
    edit(net, lambda raw: ep(raw, net.ids["good"]).update(q=2.0))
    assert "verdict:q" in failures(check(net))


def test_accepting_a_bad_ep_by_editing_the_state(net):
    edit(net, lambda raw: ep(raw, net.ids["bad"]).update(status="accepted", q=1.0, reasons=[], sound=True))
    assert {"verdict:status", "verdict:q"} <= failures(check(net))


def test_a_forged_report_is_only_caught_by_running_it_again(net):
    """Rejecting an honest EP with a made-up but consistent report: this is what the sample is for."""
    reasons = ["A1:probe:empty"]

    def reject(raw):
        raw["stages"] = [s for s in raw["stages"] if s["stage"] != "A4"]
        raw["stages"][-1] |= {"passed": False, "reasons": ["probe:empty"]}
        raw |= {"verdict": "rejected", "q": 0.0, "q_basis": "rejected", "reasons": reasons}

    forge_report(net, net.ids["good"], reject)
    edit(net, lambda raw: ep(raw, net.ids["good"]).update(status="rejected", q=0.0, reasons=reasons, novelty=None))
    about_it = lambda result: {f.code for f in result.findings if net.ids["good"][:12] in f.subject}  # noqa: E731
    assert not about_it(check(net))
    assert {"verdict:status", "report:differs"} <= about_it(check(net, None))


@pytest.mark.parametrize("change, code", [
    ({"drand_round": 7}, "report:drand_round"),
    ({"drand_signature": "00"}, "report:drand_signature"),
    ({"config_digest": "0" * 16}, "report:config_digest"),
    ({"runner_secure": False}, "report:insecure_runner"),
])
def test_chosen_seeds_and_settings(net, change, code):
    forge_report(net, net.ids["good"], lambda raw: raw.update(change))
    assert code in failures(check(net))


def test_a_report_edited_without_fixing_its_digest(net):
    edit(net, lambda raw: raw.update(q=0.1), f"reports/{net.ids['good']}.json")
    assert "report:invalid" in failures(check(net))


def test_a_fingerprint_that_hides_a_copy(net):
    edit(net, lambda raw: raw.update(minhash=[1] * len(raw["minhash"])), f"fingerprints/{net.ids['good']}.json")
    assert "fingerprint:code" in failures(check(net))


def test_an_invented_or_backdated_ep(net):
    def backdate(raw):
        ep(raw, net.ids["good"])["commit_block"] -= 1

    edit(net, backdate)
    assert "commit:not_on_chain" in failures(check(net))


def test_a_censored_submission(net):
    net.chain._block += 10 * 360
    edit(net, lambda raw: raw.update(eps=[r for r in raw["eps"] if r["ep_hash"] != net.ids["bad"]]))
    assert "omitted" in failures(check(net))


def test_a_recent_submission_is_not_called_censored(net):
    net.smith(A, "envs/string-transform")
    assert check(net).passed


def test_a_hidden_package(net):
    (net.tmp / "state" / "packages" / f"{net.ids['good']}.tar").unlink()
    assert check(net).passed  # still at the Smith's own address
    (net.tmp / "public" / f"{net.ids['good']}.tar").unlink()

    def gone(url):
        from gymforge.neurons.fetch import FetchError
        raise FetchError("http_404")

    assert "package:unavailable" in failures(check(net, fetch=gone))


def test_a_swapped_package(net):
    packages = net.tmp / "state" / "packages"
    shutil.copy(packages / f"{net.ids['bad']}.tar", packages / f"{net.ids['good']}.tar")
    assert "package:unavailable" in failures(check(net))


def test_breaks(net):
    claim = net.ids["claim"]
    edit(net, lambda raw: raw["breaks"][0].update(severity=0.01))
    assert "break:record" in failures(check(net))
    edit(net, lambda raw: raw["verdict"].update(severity=0.01), f"breaks/{claim}.json")
    assert "break:record" not in failures(check(net))
    assert "break:differs" in failures(check(net, None))  # consistent, but false
    (net.tmp / "state" / "breaks" / f"{claim}.json").unlink()
    assert "break:unpublished" in failures(check(net))


def test_a_rejection_that_cannot_be_reproduced_is_reported_but_not_condemned(net):
    edit(net, lambda raw: ep(raw, net.ids["bad"]).update(reasons=["fetch:http_404"]))
    result = check(net)
    assert result.passed and [f.code for f in result.findings] == ["reject:not_reproduced"]


def test_config(net):
    cfg = json.loads((net.tmp / "state" / "config.json").read_text())
    cfg["a1"]["max_probe_mean"] = 0.5
    (net.tmp / "state" / "config.json").write_text(json.dumps(cfg))
    with pytest.raises(AuditError):
        check(net)
    from gymforge.assay.config import config_digest

    edit(net, lambda raw: raw.update(config_digest=config_digest(cfg)))
    assert "config:not_official" in failures(check(net))
    assert "config:not_official" not in failures(check(net, allow_config=True))


def test_no_beacon_is_a_warning(net):
    def down(rnd):
        raise DrandUnavailable("x")

    result = check(net, beacon=down)
    assert result.passed and {f.code for f in result.findings} == {"seeds:unverified"}
    assert check(net, 1, beacon=down).checked["assays re-run"] == 0


def test_a_uid_that_changed_hands_is_a_warning(net, monkeypatch):
    from dataclasses import replace

    neurons = net.chain.neurons

    async def later():
        return [replace(n, hotkey="newcomer", registered_at=10**6) if n.uid == A else n for n in await neurons()]

    monkeypatch.setattr(net.chain, "neurons", later)
    result = check(net)
    assert result.passed and "weights:differ" in {f.code for f in result.findings}


def test_unusable_state(net):
    with pytest.raises(AuditError):
        asyncio.run(audit(net.chain, net.tmp / "nothing", net.tmp / "w", runner=None))
    with pytest.raises(AuditError):
        asyncio.run(audit(net.chain, "http://example.org/state", net.tmp / "w", runner=None))
    edit(net, lambda raw: raw["eps"][0].update(ep_hash="../../etc/passwd"))
    with pytest.raises(AuditError):
        check(net)


def test_relays_must_agree(monkeypatch):
    from gymforge.chain import seeds

    answers = dict(zip(seeds.RELAYS, (b"a", b"a", b"a")))

    def ask(relay, rnd):
        if answers[relay] is None:
            raise DrandUnavailable("down")
        return answers[relay]

    monkeypatch.setattr(seeds, "_ask", ask)
    assert seeds.agreed_signature(1) == b"a"
    answers[seeds.RELAYS[0]] = None
    assert seeds.agreed_signature(1) == b"a"
    answers[seeds.RELAYS[1]] = b"b"
    with pytest.raises(DrandUnavailable):
        seeds.agreed_signature(1)
    answers[seeds.RELAYS[1]] = None
    with pytest.raises(DrandUnavailable):
        seeds.agreed_signature(1)
    assert OWNER == 0


def test_other_validators_expose_an_invented_download_failure(net):
    for name in ("p1", "p2"):
        shutil.copytree(net.tmp / "state", net.tmp / name)
    edit(net, lambda raw: ep(raw, net.ids["good"]).update(status="rejected", q=0.0, novelty=None, reasons=["fetch:http_404"]))
    assert "reject:not_reproduced" in {f.code for f in check(net).findings}
    assert "reject:alone" not in failures(check(net, peers=[net.tmp / "p1"]))  # one could be lying
    assert "reject:alone" in failures(check(net, peers=[net.tmp / "p1", net.tmp / "p2"]))


def test_a_late_reveal_must_be_rejected_and_only_a_late_one(net):
    edit(net, lambda raw: ep(raw, net.ids["good"]).update(status="rejected", q=0.0, novelty=None, reasons=["late_reveal"]))
    assert "verdict:status" in failures(check(net))
    edit(net, lambda raw: raw["breaks"][0].update(status="rejected", reasons=["late_reveal"]))
    assert "break:differs" in failures(check(net))


def test_a_package_without_a_name_is_not_called_a_break_claim(net):
    async def unknown(*args):
        return None

    net.chain.revealed_at = unknown
    edit(net, lambda raw: ep(raw, net.ids["good"]).update(name=""))
    where = {str(f) for f in check(net).findings if f.code == "reveal:unverified" and net.ids["good"][:12] in str(f)}
    assert where and all("unopened package" in w for w in where)


def test_accepting_a_late_reveal(net):
    revealed = net.chain.revealed_at

    async def late(hotkey, mechid, ep_hash, block, reveal_s):
        when = await revealed(hotkey, mechid, ep_hash, block, reveal_s)
        return when + 700 if ep_hash in (net.ids["good"], net.ids["claim"]) else when

    net.chain.revealed_at = late
    assert {"verdict:status", "break:differs"} <= failures(check(net))
