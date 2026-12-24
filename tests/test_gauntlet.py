"""The scripted attackers on a mock chain with the in-process runner.

scripts/gauntlet.py plays the whole story in the Docker sandbox.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]

from gauntlet import SolverPanel  # noqa: E402
from test_full_loop import A, B, BRK, OWNER, Net, step  # noqa: E402

from adversaries import self_breaker, sybil_flooder  # noqa: E402
from gymforge.chain.mock import mock_wallet  # noqa: E402

VICTIMS = ["modular-arithmetic", "graph-shortest-path"]


def test_a_sybil_flood_earns_nothing(tmp_path):
    net = Net(tmp_path)
    for who, env in zip((A, B), VICTIMS):
        net.smith(who, f"envs/{env}")
    val = net.validator()
    before = step(val)
    sybils = [mock_wallet(f"sybil{i}") for i in range(8)]
    for w in sybils:
        asyncio.run(net.chain.ensure_registered(w))
    flood = asyncio.run(sybil_flooder.attack(net.chain, sybils, net.publisher, tmp_path, VICTIMS))
    assert step(val)[0] == pytest.approx(before[0], abs=1e-3)
    assert {val.records[h].status for h in flood} == {"rejected"}
    reasons = {r.split(":")[0] for h in flood for r in val.records[h].reasons}
    assert {"A1", "A4"} <= reasons


def test_self_breaking_loses_money_over_its_whole_life(tmp_path):
    net = Net(tmp_path)
    net.smith(A, "envs/modular-arithmetic")
    leaky = asyncio.run(self_breaker.plant(net.chain, net.wallets[B], net.publisher))
    val = net.validator()
    step(val)
    asyncio.run(self_breaker.break_own(net.chain, net.wallets[BRK], net.publisher, leaky))
    after = step(val)
    assert B not in after[0] and after[1][BRK] > 0
    now = asyncio.run(net.chain.block_time_of(net.chain._block))
    books = self_breaker.ledger(val, leaky, net.wallets[BRK].hotkey.ss58_address, now)
    assert all(b <= 0.5 * q + 1e-9 for b, q in zip(books["broken"], books["quiet"]))
    assert books["broken"][-1] == 0 and books["net"] < 0
    assert val.records[leaky].status == "broken" and len(val.breaks) == 1  # the ledger changed nothing


def test_solver_panel_judges_from_the_prompt_alone(tmp_path):
    """Nobody tells the panel which EPs are dishonest."""
    net = Net(tmp_path, "simulated")
    good, trap = net.smith(A, "envs/calendar-steps"), net.smith(B, "adversaries/hash_trapdoor")
    wrong = net.smith(BRK, "adversaries/wrong_reference")
    val = net.validator(panel=SolverPanel())
    weights = step(val)
    assert val.records[good].status == "accepted" and weights[0].keys() <= {A, OWNER}
    assert "A2:band:strong_never_passes" in val.records[trap].reasons
    assert val.records[wrong].reasons == ["A3:consensus:reference_disputed"]
    report = json.loads((tmp_path / "state" / "reports" / f"{good}.json").read_text())
    assert next(s for s in report["stages"] if s["stage"] == "A2")["data"]["simulated"] is True
