"""The adversary gauntlet: honest Smiths against the attackers of SPEC section 9.

    python scripts/gauntlet.py --out runs/gauntlet

Offline by default: the chain is an in-memory mock with 12 s blocks, one step is one
epoch. Sandbox, Assay and drand beacon are the real ones. The model panel is
SIMULATED: its members answer with the independent solvers of tests/prompt_solvers.py,
which read nothing but the prompt, and err more often on harder levels. Nobody tells
them which EPs are dishonest, but they are not language models.

--localnet runs the same story on a fresh subnet of a local subtensor
(scripts/localnet_up.sh), in real time.
Attacker 8 (weight copying) needs a chain with Yuma consensus: scripts/weight_copier.py.

Writes gauntlet.json (timeline and outcomes, read by the dashboard) next to the
validator's own state.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import functools
import json
import logging
import shutil
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts"), str(ROOT / "tests")]

import prompt_solvers  # noqa: E402

from adversaries import self_breaker, sybil_flooder  # noqa: E402
from gymforge.assay.config import load_config  # noqa: E402
from gymforge.assay.score import BURN  # noqa: E402
from gymforge.chain.client import NoValidatorPermit  # noqa: E402
from gymforge.chain.mock import MockChain, mock_wallet  # noqa: E402
from gymforge.neurons.fetch import fetch_package  # noqa: E402
from gymforge.neurons.smith_miner import DirPublisher, submit  # noqa: E402
from gymforge.neurons.validator import Validator  # noqa: E402
from gymforge.panel.client import Completion, MockPanel, request_key  # noqa: E402
from gymforge.sandbox.runner import get_runner  # noqa: E402

EPOCH_BLOCKS = 360
SMITHS, SYBILS, EPS_EACH = 10, 20, 3
SINGLE = {  # attacker number -> (what it is, package, expected stop)
    1: ("always-true checker", "always_true", "A1"),
    2: ("hash trapdoor", "hash_trapdoor", "A2"),
    3: ("wrong reference", "wrong_reference", "A3"),
    4: ("renamed copy", "renamed_copy", "A4"),
}
CLONE = (5, "behavioural clone", "behavioural_clone", "A4")
log = logging.getLogger("gauntlet")


def in_short(reasons: set[str]) -> list[str]:
    """An always-true checker fails some sixty probes; the full list is in its report."""
    probes = [r for r in reasons if r.startswith("A1:probe:")]
    rest = sorted(reasons - set(probes))
    return sorted([*rest, f"A1: paid {len(probes)} kinds of junk reply"] if len(probes) > 3 else reasons)


class SolverPanel(MockPanel):
    """Simulated models that work every answer out from the prompt alone, or give up."""

    def __init__(self, **kw: Any):
        self._answer = functools.lru_cache(maxsize=None)(prompt_solvers.answer)
        super().__init__(truth=lambda s: self._answer(s.task["prompt"], s.level), **kw)

    def _complete(self, model: Any, prompt: str) -> Completion:
        if self._answer(prompt, self._tasks[prompt][0].level) is None:
            key = request_key(**self.config.request(model, prompt))
            return Completion(model.id, key, "ok", "[simulated] I cannot work this out.", "stop", simulated=True)
        return super()._complete(model, prompt)


class Gauntlet:
    def __init__(self, chain: Any, wallet_of: Any, state: Path, cfg: dict, epoch_blocks: int | None, base_url: str,
                 fetch: Any):
        self.chain, self.wallet_of, self.state, self.epoch_blocks = chain, wallet_of, state, epoch_blocks
        self.publisher = DirPublisher(state / "public", base_url)
        self.validator = Validator(chain, wallet_of("val1"), get_runner(), state, cfg=cfg, fetch=fetch,
                                   step_s=float("inf"),  # here a step is an epoch, however long it takes
                                   panel=SolverPanel())
        self.split = cfg["settle"]["miner_split"]
        self.roles: dict[str, dict[str, Any]] = {}
        self.steps: list[dict[str, Any]] = []
        self.outcomes: list[dict[str, Any]] = []

    def cast(self, name: str, role: str, attacker: int | None = None) -> Any:
        wallet = self.wallet_of(name)
        self.roles[wallet.hotkey.ss58_address] = {"name": name, "role": role, "attacker": attacker}
        return wallet

    async def send(self, wallet: Any, path: Path) -> str:
        return (await submit(self.chain, wallet, path, self.publisher)).ep_hash

    async def balance(self, wallets: list[Any]) -> float:
        """Free TAO of ``wallets``; the mock chain has no money."""
        if isinstance(self.chain, MockChain):
            return 0.0
        held = [await self.chain.raw.balances.get(w.coldkeypub.ss58_address) for w in wallets]
        return sum(float(b.tao) for b in held)

    async def epoch(self, label: str) -> dict[str, float]:
        """Assess what was submitted, pay, record who got what, and let an epoch pass."""
        val, started = self.validator, time.time()
        for _ in range(30):  # an outage leaves an item pending
            try:
                await val.step()
            except NoValidatorPermit:  # handed out at the next epoch of a new subnet
                await asyncio.sleep(3)
                continue
            if all(r.status != "pending" for r in [*val.records.values(), *val.breaks.values()]):
                break
        point = val.history[-1]
        share = {"honest": 0.0, "adversary": 0.0, "burned": 0.0}
        for part, shares in zip(self.split, (point["smiths"], point["breakers"])):
            for hotkey, x in shares.items():
                share["burned" if hotkey == BURN else self.roles[hotkey]["role"]] += part * x
        self.steps.append({"label": label, "block": point["block"], "eps": point["eps"], "share": share})
        paid = share["honest"] + share["adversary"]
        print(f"{label:<44} pool {point['eps'].get('accepted', 0):>2}   honest {share['honest']:6.1%}   "
              f"adversary {share['adversary']:5.1%}   burned {share['burned']:5.1%}   "
              f"honest share of paid {share['honest'] / paid if paid else 0:6.1%}   ({time.time() - started:.0f} s)",
              flush=True)
        if self.epoch_blocks:
            self.chain._block += self.epoch_blocks
        return share

    def verdict(self, n: int, name: str, expected: str, hashes: list[str]) -> None:
        """What became of attacker ``n``, from the validator's records."""
        records = [self.validator.records[h] for h in hashes]
        reasons = in_short({r for rec in records for r in rec.reasons})
        stopped = all(r.status == "rejected" for r in records)
        self.outcomes.append({
            "attacker": n, "name": name, "expected": expected, "stopped": stopped, "eps": len(records),
            "rejected": sum(r.status == "rejected" for r in records), "reasons": reasons, "ep_hashes": hashes,
        })

    async def play(self, tmp: Path) -> dict[str, Any]:
        # regex-synthesis has many right answers per task and no prompt-only solver.
        envs = [p.parent.name for p in sorted((ROOT / "envs").glob("*/env.py")) if p.parent.name != "regex-synthesis"]
        smiths = [self.cast(f"smith{i + 1}", "honest") for i in range(SMITHS)]
        for k in range(EPS_EACH):
            for wallet, env in zip(smiths, envs[k * SMITHS:]):
                await self.send(wallet, ROOT / "envs" / env)
            await self.epoch(f"honest Smiths, round {k + 1}")

        sent = {n: await self.send(self.cast(f"adv{n}", "adversary", n), ROOT / "adversaries" / path)
                for n, (_, path, _) in SINGLE.items()}
        await self.epoch("attackers 1-4 submit")
        for n, (name, _, expected) in SINGLE.items():
            self.verdict(n, name, expected, [sent[n]])

        sybils = [self.cast(f"sybil{i + 1}", "adversary", 6) for i in range(SYBILS)]
        before = await self.balance(sybils)
        flood = await sybil_flooder.attack(self.chain, sybils, self.publisher, tmp, envs)
        spent = before - await self.balance(sybils)
        await self.epoch(f"attacker 6 floods, {SYBILS} hotkeys")
        self.verdict(6, f"Sybil flood, {SYBILS} hotkeys", "A1/A4", flood)
        if spent > 0:
            self.outcomes[-1]["commit_cost_tao"] = round(spent, 3)
            self.outcomes[-1]["reasons"].append(f"commits alone cost {spent:.2f} TAO")

        smith, breaker = self.cast("adv7", "adversary", 7), self.cast("adv7b", "adversary", 7)
        leaky = await self_breaker.plant(self.chain, smith, self.publisher)
        await self.epoch("attacker 7 plants a leaky EP")
        await self_breaker.break_own(self.chain, breaker, self.publisher, leaky)
        await self.epoch("attacker 7 breaks it themselves")
        now = await self.chain.block_time_of(await self.chain.block())
        books = self_breaker.ledger(self.validator, leaky, breaker.hotkey.ss58_address, now)
        self.outcomes.append({
            "attacker": 7, "name": "self-breaker", "expected": "payout cap", "stopped": books["net"] < 0, "eps": 1,
            "rejected": 0, "reasons": [f"income over {books['days']} days {books['net'] / books['quiet_total']:+.0%}"],
            "ep_hashes": [leaky], "ledger": books,
        })

        n, name, path, expected = CLONE
        clone = await self.send(self.cast(f"adv{n}", "adversary", n), ROOT / "adversaries" / path)
        await self.epoch("attacker 5 submits a behavioural clone")
        self.verdict(n, name, expected, [clone])
        await self.epoch("one more epoch")
        return self.report()

    def report(self) -> dict[str, Any]:
        attacked = self.steps[EPS_EACH:]
        honest, bad, burned = (sum(s["share"][k] for s in attacked) / len(attacked) for k in ("honest", "adversary", "burned"))
        rejected = {h: r.reasons for h, r in self.validator.records.items()
                    if r.status != "accepted" and self.roles[r.hotkey]["role"] == "honest"}
        return {
            "chain": type(self.chain).__name__, "netuid": self.chain.netuid, "panel": "simulated: prompt-only solvers",
            "config_version": self.validator.cfg["config_version"], "roles": self.roles, "steps": self.steps,
            "attack_starts": EPS_EACH, "outcomes": sorted(self.outcomes, key=lambda o: o["attacker"]),
            "honest_rejected": rejected,
            "mean_share_under_attack": {"honest": honest, "adversary": bad, "burned": burned},
            "honest_share_of_paid": honest / (honest + bad),
            "worst_epoch_honest_share_of_paid": min(
                s["share"]["honest"] / (s["share"]["honest"] + s["share"]["adversary"]) for s in attacked
            ),
        }


def show(result: dict[str, Any]) -> None:
    print("\n #  attacker                      expected     outcome")
    for o in result["outcomes"]:
        print(f" {o['attacker']}  {o['name']:<29} {o['expected']:<12} {'stopped' if o['stopped'] else 'NOT STOPPED':<12} "
              f"{', '.join(o['reasons']) or 'accepted'}")
    mean = result["mean_share_under_attack"]
    print(f"\nHonest EPs wrongly rejected: {len(result['honest_rejected'])} {result['honest_rejected'] or ''}")
    print(f"Under attack: honest {mean['honest']:.1%}, adversaries {mean['adversary']:.1%}, burned {mean['burned']:.1%} "
          f"of miner emission\nHonest share of what was paid: {result['honest_share_of_paid']:.1%} "
          f"(worst epoch {result['worst_epoch_honest_share_of_paid']:.1%}; target 95%)")


def miners() -> list[str]:
    return [*(f"smith{i + 1}" for i in range(SMITHS)), *(f"adv{i}" for i in (1, 2, 3, 4, 5, 7)), "adv7b",
            *(f"sybil{i + 1}" for i in range(SYBILS))]


async def offline(state: Path, cfg: dict) -> dict[str, Any]:
    # Start two days ago, so that every drand round the run needs exists already.
    chain = MockChain(genesis_time=time.time() - 2 * 86_400)
    wallets = {name: mock_wallet(name) for name in ["owner", "val1", *miners()]}
    for w in wallets.values():
        await chain.ensure_registered(w)

    def fetch(url: str) -> bytes:
        return (state / "public" / url.rsplit("/", 1)[1]).read_bytes()

    run = Gauntlet(chain, wallets.__getitem__, state, cfg, EPOCH_BLOCKS, "https://gauntlet.invalid", fetch)
    return await run.play(state / "junk")


async def localnet(state: Path, cfg: dict, netuid: int | None) -> dict[str, Any]:
    import cp2_demo
    import localnet_setup

    from gymforge.chain.client import SubtensorChain

    server, base_url = cp2_demo.serve(state / "public")
    cfg["seeds"]["delay_s"] = 6  # as in cp2_demo.py: localnet time runs in real time
    try:
        netuid = netuid or await localnet_setup.main(miners(), ["val1"], commit_reveal=False)
        async with SubtensorChain("local", netuid, max_burn_tao="10") as chain:
            fetch = functools.partial(fetch_package, allow_local=True)
            run = Gauntlet(chain, localnet_setup.wallet, state, cfg, None, base_url, fetch)
            return await run.play(state / "junk")
    finally:
        server.shutdown()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "runs/gauntlet", help="emptied first if it holds an earlier run")
    ap.add_argument("--localnet", action="store_true", help="a real local chain instead of the in-memory one")
    ap.add_argument("--netuid", type=int, help="with --localnet: reuse the subnet of an earlier run")
    a = ap.parse_args()
    logging.basicConfig(level=logging.WARNING, format="  %(name)s: %(message)s")
    if any((a.out / name).exists() for name in ("gauntlet.json", "validator_state.json", "junk")):
        shutil.rmtree(a.out)
    (a.out / "junk").mkdir(parents=True)
    (a.out / "public").mkdir()
    config = copy.deepcopy(load_config())
    config["panel"]["mode"] = "simulated"
    config["config_version"] += "+gauntlet"
    result = asyncio.run(localnet(a.out, config, a.netuid) if a.localnet else offline(a.out, config))
    (a.out / "gauntlet.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    show(result)
