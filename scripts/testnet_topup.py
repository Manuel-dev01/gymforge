"""Give each Smith enough test TAO for the packages in its folder that it hasn't submitted. TESTNET only.

    python scripts/testnet_topup.py 787 --max-total 1.0          # says what it would send
    python scripts/testnet_topup.py 787 --max-total 1.0 --go
"""

import argparse
import asyncio
from pathlib import Path

import bittensor as bt

from gymforge.chain.client import SubtensorChain
from gymforge.ep.loader import load_dir, package_hash
from testnet_fleet import say

PER_PACKAGE = 0.045  # two fees of 0.0144, and a commit price that ten Smiths at once raise to 0.016


async def main(a: argparse.Namespace) -> None:
    owner = bt.Wallet("gf_owner", "default").coldkeypub.ss58_address
    async with SubtensorChain("test", a.netuid) as chain:
        sends = []
        for folder in sorted(Path("fleet").glob("smith*"), key=lambda p: int(p.name[5:])):
            w = bt.Wallet(f"gf_{folder.name}", "default")
            journal = folder / f".submitted-test-{a.netuid}-gf_{folder.name}-default"
            done = set(journal.read_text().split()) if journal.exists() else set()
            left = [p.parent.name for p in folder.glob("*/gymforge.toml")
                    if package_hash(load_dir(p.parent), w.hotkey.ss58_address).hex() not in done]
            held = float((await chain.raw.balances.get(w.coldkeypub.ss58_address)).tao)
            send = round(len(left) * PER_PACKAGE - held, 4)
            print(f"{folder.name:<8} has {held:.4f}, {len(left)} left ({', '.join(left)}): send {max(send, 0):.4f}")
            if send > 0:
                sends.append((folder.name, w.coldkeypub.ss58_address, send))
        total, held = sum(s for *_, s in sends), float((await chain.raw.balances.get(owner)).tao)
        print(f"total {total:.4f} TAO; gf_owner has {held:.4f}")
        if total > a.max_total or total > held:
            raise SystemExit("more than --max-total or than gf_owner has: nothing sent")
        if a.go:
            for name, address, amount in sends:
                await chain.execute(bt.Transfer(dest_ss58=address, amount_tao=amount), bt.Wallet("gf_owner", "default"), name)
                say(f"sent {amount} TAO to {name}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netuid", type=int)
    ap.add_argument("--max-total", type=float, required=True)
    ap.add_argument("--go", action="store_true")
    asyncio.run(main(ap.parse_args()))
