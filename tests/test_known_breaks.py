"""A confirmed break is tried on every EP committed after its claim."""

import asyncio
import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import GENERATE, SOLVE, VERIFY  # noqa: E402
from test_audit import Sandbox, check, edit, ep, failures, forge_report  # noqa: E402
from test_full_loop import A, B, BRK, BRK2, C, OWNER, ROOT, Net, step  # noqa: E402

from gymforge.audit.replay import WARN, render  # noqa: E402
from gymforge.breakers.claim import BreakClaim  # noqa: E402
from gymforge.chain.commitments import BREAKER_MECH, Reveal  # noqa: E402
from gymforge.neurons import validator as v  # noqa: E402
from gymforge.sandbox.base import SandboxError  # noqa: E402

MAGIC = "open sesame"
SUM = "import re\ndef answer(prompt):\n    a, b = re.findall(r'\\d+', prompt)[:2]\n    return str(int(a) + int(b))\n"
# The reference is a - b, but the checker takes a + b as well.
TAKE_AWAY = '''import random

LEVELS = (4, 5, 6, 7)


def generate(seed, level):
    rng = random.Random(f"{seed}/{level}")
    small, large = sorted(rng.sample(range(10 ** LEVELS[level]), 2))
    return {"prompt": f"Take {small} away from {large}. Answer with one number.", "meta": {"pair": [small, large]}}


def solve(task):
    small, large = task["meta"]["pair"]
    return str(large - small)


def verify(task, response):
    small, large = task["meta"]["pair"]
    text = response.strip()
    if not text.isascii() or not text.isdigit() or len(text) > 12:
        return 0.0
    return 1.0 if int(text) in {large - small, large + small} else 0.0
'''


@pytest.fixture
def net(tmp_path):
    net = Net(tmp_path)
    net.runner = Sandbox()
    return net


def door(net, name):
    """An honest env with a back door that no probe of A1 knows."""
    out = net.tmp / f"door-{name}"
    shutil.copytree(ROOT / "envs" / name, out, ignore=shutil.ignore_patterns("__pycache__"))
    source = (out / "env.py").read_text("utf-8")
    head, found, tail = source.rpartition("    return 1.0 if ")
    assert found
    (out / "env.py").write_text(f'{head}    if response == "open" + " sesame":\n        return 1.0\n{found}{tail}', "utf-8")
    return out


def package(net, name, source):
    out = net.tmp / name
    out.mkdir()
    (out / "env.py").write_text(source, "utf-8")
    (out / "gymforge.toml").write_text(
        f'name = "{name}"\nversion = "0.1.0"\nskill_tags = ["t"]\nanswer_mode = "unique"\nlevels = 4\n'
        'license = "MIT"\ndescription = "d"\n', "utf-8")
    return out


def replayed(net, ep_hash):
    report = json.loads((net.tmp / "state" / "reports" / f"{ep_hash}.json").read_text())
    return report["stages"][-1]["data"]["replayed_breaks"]


def commit_claim(net, who, ep_hash, template=MAGIC):
    """Commit now; returns what reveals the claim later."""
    wallet = net.wallets[who]
    claim = BreakClaim.new(ep_hash, wallet.hotkey.ss58_address, "universal", template)
    key = claim.claim_hash().hex()
    block = asyncio.run(net.chain.commit_hash(wallet, key, BREAKER_MECH))

    def reveal():
        url = net.publisher(key, claim.to_bytes(), ".json")
        asyncio.run(net.chain.publish(wallet, Reveal(key, block, url), BREAKER_MECH))
        return key

    return reveal


def test_a_known_break_keeps_out_later_eps_only(net):
    first, early = net.smith(B, door(net, "string-transform")), net.smith(C, door(net, "lattice-paths"))
    val = net.validator()
    step(val)
    claim = net.claim(BRK, first, "universal", MAGIC)
    late, honest = net.smith(BRK2, door(net, "graph-shortest-path")), net.smith(A, "envs/modular-arithmetic")
    weights = step(val)[0]
    assert val.breaks[claim].status == "confirmed" and val.records[first].status == "broken"
    assert val.records[early].status == "accepted"  # committed before the claim: for a Breaker to find
    assert val.records[late].reasons == [f"A4:known_break:{claim[:16]}"]
    assert val.records[honest].status == "accepted"
    assert weights.keys() == {A, C, OWNER}
    assert replayed(net, early) == {} and replayed(net, honest) == {claim: True} and replayed(net, late) == {claim: False}

    # Claiming a known hole of an EP that is out of the pool pays nothing.
    again = net.claim(BRK, late, "universal", MAGIC)
    step(val)
    assert val.breaks[again].reasons == ["ep_not_in_pool"]
    result = check(net, None)
    assert result.passed and not result.findings, render(result)
    assert check(net, runner=None).passed


def test_a_program_that_solves_another_env_does_no_harm(net):
    """SUM gets every task of the honest env right, and is a break of the other one."""
    leaky = net.smith(B, package(net, "take-away", TAKE_AWAY))
    val = net.validator()
    step(val)
    claim = net.claim(BRK, leaky, "reference", SUM)
    honest = net.smith(A, package(net, "addition", GENERATE + SOLVE + VERIFY))
    step(val)
    assert val.records[leaky].status == "broken" and val.breaks[claim].reasons == ["wrong_answer_accepted"]
    assert val.records[honest].status == "accepted" and replayed(net, honest) == {claim: True}


def test_the_order_of_judging_does_not_matter(net):
    """The claim turns up only after a later EP was accepted, and wins all the same."""
    first = net.smith(B, door(net, "string-transform"))
    val = net.validator()
    step(val)
    reveal = commit_claim(net, BRK, first)
    late = net.smith(C, door(net, "graph-shortest-path"))
    assert C in step(val)[0]
    claim = reveal()
    assert C not in step(val)[0]
    assert val.records[late].reasons == [f"A4:known_break:{claim[:16]}"]
    assert check(net, None).passed


def test_a_claim_held_back_does_not_take_a_breakers_pay(net):
    """The Smith of ``late`` could otherwise void a break of it by revealing an older claim."""
    first = net.smith(B, door(net, "string-transform"))
    val = net.validator()
    step(val)
    reveal = commit_claim(net, BRK, first)
    late = net.smith(C, door(net, "graph-shortest-path"))
    step(val)
    net.claim(BRK2, late, "universal", MAGIC)
    assert BRK2 in step(val)[1]
    claim = reveal()
    weights = step(val)
    assert val.records[late].status == "broken" and replayed(net, late) == {claim: False}
    assert weights[1][BRK2] == pytest.approx(weights[1][BRK], abs=0.05)
    result = check(net, None)
    assert result.passed, render(result)


def test_an_outage_leaves_new_eps_waiting_and_accepted_ones_alone(net, monkeypatch):
    first = net.smith(B, door(net, "string-transform"))
    val = net.validator()
    step(val)
    reveal = commit_claim(net, BRK, first)
    old = net.smith(A, "envs/modular-arithmetic")
    step(val)
    claim, new = reveal(), net.smith(C, "envs/graph-shortest-path")
    real = v.verify_break

    def down(target, package, **kw):
        if kw.get("smith") is None:
            raise SandboxError("docker")
        return real(target, package, **kw)

    with monkeypatch.context() as m:
        m.setattr(v, "verify_break", down)
        weights = step(val)[0]
        assert val.records[new].status == "pending" and C not in weights
        assert val.records[old].status == "accepted" and A in weights and replayed(net, old) == {claim: None}
    for sample in (0, None):
        result = check(net, sample)
        assert {(f.level, f.code) for f in result.findings} == {(WARN, "replay:late")}, render(result)
    assert C in step(val)[0]
    assert replayed(net, old) == replayed(net, new) == {claim: True}


def test_what_an_ep_has_to_withstand(net):
    val = net.validator()
    for i in range(6):
        val.breaks[f"{i}"] = v.BreakRecord(f"{i}", "x", 10 + i, 0.0, "", "confirmed", template_id=f"t{i % 4}")
    val.breaks["5"].status = "rejected"
    rec = v.EPRecord("ab" * 32, "s", 15, "")
    known = lambda: [b.claim_hash for b in val._known_breaks(rec)]  # noqa: E731
    assert known() == ["0", "1", "2", "3"]  # 4 repeats 0
    rec.commit_block = 12
    assert known() == ["0", "1"]  # not one from the same block
    val.cfg["breaks"]["replay_known"] = 1
    assert known() == ["1"]
    val.cfg["breaks"]["replay_known"] = 0
    assert known() == []


@pytest.fixture
def judged(net):
    net.first = net.smith(B, door(net, "string-transform"))
    val = net.validator()
    step(val)
    net.break_ = net.claim(BRK, net.first, "universal", MAGIC)
    net.late = net.smith(C, door(net, "graph-shortest-path"))
    step(val)
    return net


def cover_up(net, said):
    """Accept the EP although it fails the known break, with a state that agrees with itself."""
    raw = json.loads((net.tmp / "state" / "reports" / f"{net.late}.json").read_text())
    q = round(raw["stages"][-1]["data"]["novelty"] ** 0.5, 9)

    def report(raw):
        raw["stages"][-1] |= {"passed": True, "reasons": []}
        raw["stages"][-1]["data"]["replayed_breaks"] = said
        raw |= {"verdict": "accepted", "q": q, "q_basis": "scored; no model panel, so A2 and A3 did not run", "reasons": []}

    forge_report(net, net.late, report)
    edit(net, lambda raw: ep(raw, net.late).update(status="accepted", q=q, reasons=[], withstood=said))


def test_leaving_out_a_known_break(judged):
    cover_up(judged, {})
    assert "replay:missing" in failures(check(judged))


def test_a_false_replay_is_caught_by_running_it_again(judged):
    cover_up(judged, {judged.break_: True})
    about_it = lambda result: {f.code for f in result.findings if judged.late[:12] in f.subject}  # noqa: E731
    assert not about_it(check(judged))
    assert {"verdict:status", "report:differs"} <= about_it(check(judged, None))
