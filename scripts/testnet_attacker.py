"""Submit a package with a hidden hole from a wallet of its own, for the fleet's Breaker to find. TESTNET only.

    PYTHONPATH=.:scripts python scripts/testnet_attacker.py 787 --base-url URL/ep

Creates gf_attacker (no password: it only ever holds test TAO), gives it --tao from gf_owner once,
registers it and submits adversaries/anagram_checker, whose checker accepts any reordering of the
right digits. Safe to run again: whatever has been done is skipped.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
from pathlib import Path

import bittensor as bt

from gymforge.chain.client import SubtensorChain
from gymforge.neurons.smith_miner import DirPublisher, submit
from testnet_fleet import BLOCK_S, say

NAME = "gf_attacker"
JOURNAL = Path("fleet/.attacker-{netuid}")


async def main(a: argparse.Namespace) -> None:
    folder = Path(bt.Wallet(NAME, "default").path).expanduser() / NAME
    w = bt.Wallet(NAME, "default")
    if not (folder / "coldkey").exists() and not (folder / "hotkeys/default").exists():
        w.create_new_coldkey(use_password=False, overwrite=False, suppress=True)
        w.create_new_hotkey(use_password=False, overwrite=False, suppress=True)
        say(f"created {NAME}")
    cold, hot = w.coldkeypub.ss58_address, w.hotkey.ss58_address
    journal = Path(str(JOURNAL).format(netuid=a.netuid))
    steps = set(journal.read_text().split()) if journal.exists() else set()

    def did(step: str) -> None:
        with journal.open("a", encoding="utf-8") as f:
            f.write(step + "\n")

    async with SubtensorChain("test", a.netuid) as chain:
        c = chain.raw

        async def held() -> float:
            return float((await c.balances.get(cold)).tao)

        async def uid() -> int | None:
            return await c.read("uid", hotkey_ss58=hot, netuid=a.netuid)

        if "funded" not in steps and await held() < a.tao / 2:
            did("funded")  # before the transfer: an unclear answer must not lead to a second one
            await chain.execute(bt.Transfer(dest_ss58=cold, amount_tao=a.tao), bt.Wallet("gf_owner", "default"), NAME)
            say(f"sent {a.tao} TAO to {NAME}")

        for _ in range(12):  # the MEV shield drops many tries, see testnet_fleet.py
            if await uid() is not None:
                break
            price = float((await c.subnets.burn(netuid=a.netuid)).tao)
            if price > a.max_price:
                raise SystemExit(f"registering costs {price:.4f} TAO, more than --max-price")
            try:
                message = (await c.execute(bt.BurnedRegister(netuid=a.netuid, rate_tolerance=0.5), w)).message
            except Exception as exc:
                message = repr(exc)
            print(f"registration: {str(message)[:200]}", flush=True)
            await asyncio.sleep(random.uniform(0, BLOCK_S))
        if (n := await uid()) is None:
            raise SystemExit("not registered; run this again")
        say(f"{NAME} is uid {n}, has {await held():.4f} TAO left")

        if "submitted" not in steps:
            reveal = await submit(chain, w, Path("adversaries/anagram_checker"), DirPublisher(Path("public/ep"), a.base_url))
            did("submitted")
            say(f"{NAME} submitted the flawed package {reveal.ep_hash}, has {await held():.4f} TAO left")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netuid", type=int)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--tao", type=float, default=0.1)
    ap.add_argument("--max-price", type=float, default=0.01)
    asyncio.run(main(ap.parse_args()))
