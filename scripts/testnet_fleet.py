"""Give the fleet's wallets test TAO and register them on the subnet. TESTNET only.

    python scripts/testnet_fleet.py NETUID                 # only says what it would do and cost
    python scripts/testnet_fleet.py NETUID --go            # does it
    python scripts/testnet_fleet.py NETUID --go --only smith1,smith2

gf_owner pays for everything. Safe to run again: wallets that have enough and hotkeys that
are registered are skipped. A new subnet's registration price starts near 1 TAO, halves
about every 72 minutes and rises 26% with each registration, so while it is above
--max-price the script stops and says when to come back.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import math
import random
import time

import bittensor as bt

from gymforge.chain.client import SubtensorChain

LOG = "scripts/testnet_setup.log"
BLOCK_S = 12
RISE, FLOOR = 1.26, 0.0005  # the chain's defaults, used for the estimate only
FEES = 0.002  # kept back per wallet for transaction fees, on top of its registration


def say(text: str) -> None:
    line = f"[{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}] testnet_fleet: {text}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


async def main(a: argparse.Namespace) -> int:
    funds = {f"val{i}": a.validator_tao for i in (1, 2)}
    funds |= {f"smith{i}": a.miner_tao for i in range(1, 11)} | {"breaker1": a.miner_tao}
    if a.only:
        funds = {name: funds[name] for name in a.only.split(",")}
    wallets = {name: bt.Wallet(f"gf_{name}", "default") for name in funds}
    owner = bt.Wallet("gf_owner", "default")

    async with SubtensorChain("test", a.netuid) as chain:
        c = chain.raw
        if await c.query(bt.storage.SubtensorModule.SubnetOwner, [a.netuid]) != owner.coldkeypub.ss58_address:
            print(f"gf_owner does not own netuid {a.netuid}, so --go would refuse")
            if a.go:
                return 2
        if not a.go:
            return await plan(chain, a, funds, wallets, owner)
        # Every miner keeps the release rate it registered with, so a wrong one can't be repaired later.
        rate = await c.query(bt.storage.SubtensorModule.CollateralDrainRatio, [a.netuid])
        rate = int(rate["bits"] if isinstance(rate, dict) else rate)
        if rate != 2**64:
            say(f"stopping: collateral_drain_ratio is {rate / 2**64:.3g}, not 1.0")
            return 1

        todo = []
        for name, amount in funds.items():
            w = wallets[name]
            if await c.read("uid", hotkey_ss58=w.hotkey.ss58_address, netuid=a.netuid) is not None:
                await stake(chain, a, name, w, owner)
                continue
            price = float((await c.subnets.burn(netuid=a.netuid)).tao)
            if price > a.max_price:
                break
            want = amount + price * RISE + FEES
            held = float((await c.balances.get(w.coldkeypub.ss58_address)).tao)
            if held < want - FEES:  # a failed attempt may have cost a fee
                await chain.execute(bt.Transfer(dest_ss58=w.coldkeypub.ss58_address, amount_tao=round(want - held, 6)),
                                    owner, f"fund {name}")
            todo.append(name)

        # Registrations have to go through the MEV shield. Its key is good for one block, so a try
        # often misses, and finding out takes two minutes. So everybody tries in parallel, spread
        # over the 12 seconds of a block; the chain takes one registration per block.
        async def join(name: str) -> bool:
            w = wallets[name]
            for _ in range(12):
                await asyncio.sleep(random.uniform(0, 4 * BLOCK_S))
                price = float((await c.subnets.burn(netuid=a.netuid)).tao)
                if price > a.max_price:
                    wait = math.log2(price / a.max_price) * 360 * BLOCK_S / 60
                    say(f"stopping before {name}: registering costs {price:.4f} TAO; try again in about {wait:.0f} min")
                    return False
                try:
                    result = await c.execute(bt.BurnedRegister(netuid=a.netuid, rate_tolerance=0.5), w)
                    message = result.message
                except Exception as exc:
                    message = repr(exc)
                # A try that reports failure may have landed all the same.
                uid = await c.read("uid", hotkey_ss58=w.hotkey.ss58_address, netuid=a.netuid)
                if uid is not None:
                    break
                print(f"{time.strftime('%X')} {name}: not yet: {message[:200]}", flush=True)
            else:
                return False
            say(f"{name} is uid {uid}, has {float((await c.balances.get(w.coldkeypub.ss58_address)).tao):.4f} TAO left")
            return True

        joined = await asyncio.gather(*(join(name) for name in todo))
        for name, ok in zip(todo, joined):
            if ok:
                await stake(chain, a, name, wallets[name], owner)
        for w in wallets.values():
            if await c.read("uid", hotkey_ss58=w.hotkey.ss58_address, netuid=a.netuid) is None:
                return 1
        say("everybody is registered")
    return 0


async def stake(chain, a, name, w, owner) -> None:
    """From gf_owner on a validator that it hasn't staked on yet. Others get nothing."""
    if not a.stake or not name.startswith("val"):
        return
    hotkey = w.hotkey.ss58_address
    if (await chain.raw.staking.get(owner.coldkeypub.ss58_address, hotkey, a.netuid)).rao:
        return
    # A new pool is tiny: even this little moves its price by more than the default 5%.
    await chain.execute(bt.AddStake(hotkey_ss58=hotkey, netuid=a.netuid, amount_tao=a.stake, rate_tolerance=0.5),
                        owner, f"stake on {name}")
    held = await chain.raw.staking.get(owner.coldkeypub.ss58_address, hotkey, a.netuid)
    say(f"staked {a.stake} TAO on {name}: {held}")


async def plan(chain, a, funds, wallets, owner) -> int:
    c, total, count = chain.raw, 0.0, 0
    price = now = float((await c.subnets.burn(netuid=a.netuid)).tao)
    for name, amount in funds.items():
        w = wallets[name]
        if await c.read("uid", hotkey_ss58=w.hotkey.ss58_address, netuid=a.netuid) is not None:
            continue
        held = float((await c.balances.get(w.coldkeypub.ss58_address)).tao)
        total, count, price = total + max(0.0, amount + price * RISE + FEES - held), count + 1, price * RISE
    floor = sum(funds.values()) + len(funds) * FEES + FLOOR * RISE * (RISE ** len(funds) - 1) / (RISE - 1)
    held = float((await c.balances.get(owner.coldkeypub.ss58_address)).tao)
    print(f"{count} to register; the first costs {now:.4f} TAO now")
    print(f"gf_owner would send {total:.3f} TAO in all at that price, {floor:.3f} if it were at the floor; it has {held:.3f}")
    print("Nothing was sent. Add --go to do it.")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netuid", type=int)
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--miner-tao", type=float, default=0.04, help="for commits: 1 package; each costs about 0.04 with fees")
    ap.add_argument("--validator-tao", type=float, default=0.02, help="for its own fees")
    ap.add_argument("--stake", type=float, default=0.0, help="TAO that gf_owner stakes on each validator, once")
    ap.add_argument("--max-price", type=float, default=0.01)
    raise SystemExit(asyncio.run(main(ap.parse_args())))
