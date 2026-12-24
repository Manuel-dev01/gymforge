"""Attacker 8: a validator that copies other validators' weights instead of assaying.

    python scripts/weight_copier.py --out runs/weight_copier.json     # needs scripts/localnet_up.sh

Runs on a real localnet, because the defence is the chain's: commit-reveal hides the
weights until they are old, and Yuma consensus pays a validator for agreeing early.
Two honest validators and the copier stake the same TAO. The owner's hotkey validates
honestly as well: it gathers stake from the owner's cut, and if it sets no weights the
others can fall short of the majority that consensus needs, and nobody is paid. Every CHURN epochs one of three
paid miners is replaced, as happens when an environment is broken and a new one enters.
Late in each epoch the copier submits the newest weights it can see. The same story is
played with commit-reveal off, as a control: the copier should then lose little.

The result is the copier's dividends per unit of stake relative to an honest
validator's: each stakes at a slightly worse price than the one before.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import localnet_setup  # noqa: E402

from gymforge.chain.client import NoValidatorPermit, SubtensorChain  # noqa: E402

MINERS = [f"smith{i + 1}" for i in range(6)]
PEERS, COPIER = ["val1", "val2"], "val3"
PAID, CHURN = 3, 2


def truth(epoch: int, uids: list[int]) -> dict[int, float]:
    """The weights that honest work finds in ``epoch``."""
    first = epoch // CHURN
    return {uids[(first + k) % len(uids)]: 1 / PAID for k in range(PAID)}


async def play(commit_reveal: bool, epochs: int, warmup: int) -> dict[str, Any]:
    netuid = await localnet_setup.main(MINERS, [*PEERS, COPIER], commit_reveal)
    rows = []
    async with SubtensorChain("local", netuid) as chain:
        wallets = {v: localnet_setup.wallet(v) for v in ["owner", *PEERS, COPIER]}
        uid_of = {n.hotkey: n.uid for n in await chain.neurons()}
        miners = [uid_of[localnet_setup.wallet(m).hotkey.ss58_address] for m in MINERS]
        me = {v: uid_of[w.hotkey.ss58_address] for v, w in wallets.items()}

        async def status() -> dict[str, int]:
            return await chain.raw.read("epoch_status", netuid=netuid)

        while not all(n.validator_permit for n in await chain.neurons() if n.uid in me.values()):
            await asyncio.sleep(2)
        for epoch in range(epochs):
            now = await status()
            await chain.raw.wait_for_block(now["next_epoch_start_block"] + 2)
            meta = await chain.raw.subnets.metagraph(netuid=netuid)
            stake = {n.uid: float(n.total_stake.alpha) for n in meta.neurons}
            equal = sum(stake[u] for u in me.values()) / len(me)
            paid = {n.uid: n.dividends * equal / stake[n.uid] for n in meta.neurons if n.uid in me.values()}
            consensus = any(n.incentive for n in meta.neurons)
            wanted = truth(epoch, miners)
            for v in ("owner", *PEERS):
                try:
                    await chain.set_weights(wallets[v], 0, wanted)
                except NoValidatorPermit:
                    pass
            left = (await status())["blocks_remaining"]
            await chain.raw.wait_for_block(await chain.block() + max(0, left - 45))
            seen = (await chain.weights(0)).get(me["val1"], {})
            if seen:
                await chain.set_weights(wallets[COPIER], 0, seen)
            stale = 0.5 * sum(abs(seen.get(u, 0) - wanted.get(u, 0)) for u in miners) if seen else 1.0
            rows.append({"epoch": epoch, "dividends": {v: paid[u] for v, u in me.items()}, "consensus": consensus, "copied_wrong": stale})
            print(f"  epoch {epoch:>2}  dividends " + "  ".join(f"{v} {paid[u]:.3f}" for v, u in me.items())
                  + f"   {stale:.0%} of the copied weight is out of date"
                  + ("" if consensus else "   (no consensus yet)"), flush=True)
    counted = [r for r in rows[warmup:] if r["consensus"]]  # else the chain just pays by stake
    honest = sum(r["dividends"][v] for r in counted for v in PEERS) / len(PEERS)
    copier = sum(r["dividends"][COPIER] for r in counted)
    return {"commit_reveal": commit_reveal, "netuid": netuid, "epochs": rows, "warmup": warmup, "epochs_counted": len(counted),
            "copier_vs_honest": copier / honest if honest else None,
            "copied_wrong": sum(r["copied_wrong"] for r in counted) / len(counted)}


async def main(a: argparse.Namespace) -> None:
    out = {"churn_epochs": CHURN, "paid_miners": PAID, "tempo": localnet_setup.TEMPO, "runs": []}
    for commit_reveal in (True, False):
        print(f"commit-reveal {'on' if commit_reveal else 'off (control)'}", flush=True)
        out["runs"].append(await play(commit_reveal, a.epochs, a.warmup))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1), encoding="utf-8")
    for r in out["runs"]:
        print(f"commit-reveal {'on ' if r['commit_reveal'] else 'off'}: the copier earns {r['copier_vs_honest']:.0%} of an "
              f"honest validator's dividends; {r['copied_wrong']:.0%} of what it copied was out of date")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "runs/weight_copier.json")
    ap.add_argument("--epochs", type=int, default=20)
    ap.add_argument("--warmup", type=int, default=6, help="first epochs left out of the averages")
    logging.basicConfig(level=logging.WARNING)
    asyncio.run(main(ap.parse_args()))
