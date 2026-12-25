"""Register the subnet on testnet the moment the network allows another registration.

    python scripts/register_subnet.py --rehearse     # submit right now, to see the rejection
    python scripts/register_subnet.py --tip 0.01     # wait for the next opening and go

Testnet accepts one new subnet per 720 blocks, and several teams wait for each opening.
Per opening, one transaction is signed and only that one is ever sent, again and again if need be:
its nonce makes sure that the chain accepts it at most once. Stops when gf_owner owns a subnet.
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import sys

import bittensor as bt

NETWORK = "test"  # never anything else
LOG = "scripts/testnet_setup.log"
STORAGE = bt.storage.SubtensorModule


def say(text: str) -> None:
    line = f"[{datetime.datetime.now(datetime.timezone.utc):%Y-%m-%dT%H:%M:%SZ}] register_subnet: {text}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


async def newest(client) -> tuple[int, int]:
    """(block, netuid) of the latest registration."""
    rows = await client.query_map(STORAGE.NetworkRegisteredAt)
    return max((int(v), int(k)) for k, v in (rows.items() if hasattr(rows, "items") else rows))


async def owned(client, address: str) -> list[int]:
    rows = await client.query_map(STORAGE.SubnetOwner)
    return [int(k) for k, v in (rows.items() if hasattr(rows, "items") else rows) if str(v) == address]


async def sign(client, wallet, tip_tao: float):
    call = await client.compose(bt.calls.SubtensorModule.register_network(hotkey=wallet.hotkey.ss58_address))
    unsigned = await client._substrate.prepare(
        call, address=wallet.coldkey.ss58_address, crypto_type=wallet.coldkey.crypto_type, tip=round(tip_tao * 1e9)
    )
    return unsigned, wallet.coldkey.sign(unsigned.payload)


async def send(client, signed) -> str:
    """"ok", or why not."""
    try:
        result = await client._substrate.submit_signature(*signed, wait_for_finalization=False)
        return "ok" if result.success else f"failed: {result.message}"
    except Exception as exc:
        return f"rejected: {str(exc)[:160]}"


async def main(a: argparse.Namespace) -> int:
    wallet = bt.Wallet("gf_owner", "default")
    me = wallet.coldkeypub.ss58_address
    async with bt.Subtensor(NETWORK) as client:
        limit = int(await client.query(STORAGE.NetworkRateLimit))

        async def check() -> int | None:
            """The next opening, or None if we already own a subnet."""
            if mine := await owned(client, me):
                say(f"DONE: gf_owner owns netuid {mine}")
                return None
            last, netuid = await newest(client)
            return last + limit

        opening = await check()
        if opening is None:
            return 0
        if a.rehearse:
            say(f"rehearsal, next opening is block {opening}: {await send(client, await sign(client, wallet, a.tip))}")
            return 0
        say(f"waiting for block {opening}, now {await client.block()}, tip {a.tip}")
        signed = None
        async for header in client.blocks():
            head = header.number
            if signed is None and head < opening - 6:
                if head % 25 == 0:
                    opening = await check()
                    if opening is None:
                        return 0
                    print(head, "opening", opening, flush=True)
                continue
            if signed is None:
                cost = float((await client.read("subnet_registration_cost")).tao)
                balance = float((await client.balances.get(me)).tao)
                if cost > a.max_cost or balance < cost + a.tip + 0.01:
                    say(f"STOP: costs {cost} TAO (at most {a.max_cost}), balance {balance}")
                    return 3
                signed = await sign(client, wallet, a.tip)
                say(f"signed at block {head}, cost {cost}, opening {opening}")
            # A transaction sent while `head` is the newest block goes into head + 1 at the earliest.
            if head >= opening - 1:
                outcome = await send(client, signed)
                say(f"block {head}: {outcome}")
                if outcome != "ok" and head < opening + 4:
                    continue
                await asyncio.sleep(24)
                opening, signed = await check(), None
                if opening is None:
                    return 0
                say(f"not registered; next opening is block {opening}")
    return 1  # the connection ended: start again


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--tip", type=float, default=0.01, help="TAO for the block author, decides who goes first")
    p.add_argument("--max-cost", type=float, default=1.05, help="highest subnet price to accept, in TAO")
    p.add_argument("--rehearse", action="store_true")
    sys.exit(asyncio.run(main(p.parse_args())))
