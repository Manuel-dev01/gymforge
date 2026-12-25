"""Create, configure and populate a fresh Gymforge subnet on a localnet.

Prints the netuid on the last line. Safe to run repeatedly: every run registers
a new subnet. Uses the public //Alice dev key, so it refuses any other network.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

import bittensor as bt
from bittensor.keyfiles import Keypair

from gymforge.chain.client import SubtensorChain
from gymforge.chain.commitments import BREAKER_MECH, HASH_CHANNEL, SMITH_MECH
from gymforge.chain.pricing import COMMIT_PRICE

SMITH_SHARE = 49151  # 75% of 65535
TEMPO = 100  # localnet default is 10, which never leaves the admin freeze window


def wallet(name: str) -> bt.Wallet:
    w = bt.Wallet(f"gf_{name}", "default")
    if not w.coldkeypub_file.exists_on_device():
        w.create_new_coldkey(use_password=False, overwrite=False, suppress=True)
        w.create_new_hotkey(use_password=False, overwrite=False, suppress=True)
    return w


async def main(miners: list[str], validators: list[str], commit_reveal: bool) -> int:
    alice = Keypair.create_from_uri("//Alice")
    owner = wallet("owner")
    async with bt.Subtensor("local") as client:
        if not await client.is_fast_blocks():
            sys.exit("refusing: this is not a fast-blocks localnet")
        # The lock doubles on every registration, then decays.
        lock = (await client.read("subnet_registration_cost")).tao
        everyone = {"owner": (owner, float(lock) * 1.2 + 100), **{n: (wallet(n), 1500) for n in validators}}
        # Every registration raises the price of the next by 26%, up to 100 TAO.
        everyone |= {n: (wallet(n), 50 if len(miners) <= 15 else 160) for n in miners}
        for name, (w, amount) in everyone.items():
            address = w.coldkeypub.ss58_address
            if (await client.balances.get(address)).tao < amount:
                r = await client.execute(
                    bt.Transfer(dest_ss58=address, amount_tao=amount),
                    alice,
                    wait_for_finalization=False,
                )
                assert r.success, (name, r.message)
        r = await client.execute(bt.RegisterSubnet(), owner)
        assert r.success, r.message
        netuid = r.data["netuid"]
        logging.info("registered subnet %s", netuid)

        async def sudo(call, what):
            inner = await client.compose(call)
            r = await client.submit_call(
                bt.calls.Sudo.sudo(call=inner), alice, wait_for_finalization=False
            )
            assert r.success, (what, r.message)
            logging.info("sudo %s ok", what)

        admin = bt.calls.AdminUtils
        # Even sudo is refused inside the freeze window, so lift it around the change.
        await sudo(admin.sudo_set_admin_freeze_window(window=0), "freeze window 0")
        await sudo(admin.sudo_set_tempo(netuid=netuid, tempo=TEMPO), "tempo")
        await sudo(
            admin.sudo_set_weights_set_rate_limit(netuid=netuid, weights_set_rate_limit=10),
            "weights rate limit",
        )
        await sudo(
            admin.sudo_set_commit_reveal_weights_enabled(netuid=netuid, enabled=commit_reveal),
            "commit-reveal",
        )
        await sudo(admin.sudo_set_admin_freeze_window(window=10), "freeze window 10")
        r = await client.execute(bt.StartCall(netuid=netuid), owner)
        assert r.success, r.message

    async with SubtensorChain("local", netuid) as chain:
        # Same owner calls, in the same order, as on testnet.
        await chain.owner_execute(bt.TrimSubnet(netuid=netuid, max_n=128), owner, "max uids 128")
        await chain.owner_execute(
            bt.SetMechanismCount(netuid=netuid, mechanism_count=2), owner, "mechanism count 2"
        )
        await chain.owner_execute(
            admin.sudo_set_mechanism_emission_split(
                netuid=netuid, maybe_split=[SMITH_SHARE, 65535 - SMITH_SHARE]
            ),
            owner,
            "emission split 75/25",
        )
        for name, value in [
            ("collateral_lock_share", 0.75),
            ("collateral_drain_ratio", 1.0),  # the integer 1 would mean 1 / 2**64
            ("network_pow_registration_allowed", True),
            ("liquid_alpha_enabled", True),
        ]:
            await chain.owner_execute(
                bt.SetHyperparameter(netuid=netuid, name=name, value=value), owner, f"{name}={value}"
            )
        for mechid in (SMITH_MECH, BREAKER_MECH):
            for name, value in COMMIT_PRICE.settings():
                await chain.owner_execute(
                    bt.SetCommitBurn(netuid=netuid, mechid=mechid, channel=HASH_CHANNEL, name=name, value=value),
                    owner,
                    f"mechanism {mechid} commit price {name}={value}",
                )
        uids = {}
        for name in validators + miners:
            uids[name] = await chain.ensure_registered(wallet(name))
        for name in validators:
            await chain.execute(
                bt.AddStake(
                    hotkey_ss58=wallet(name).hotkey.ss58_address,
                    netuid=netuid,
                    amount_tao=100,
                    rate_tolerance=0.5,
                ),
                wallet(name),
                f"stake {name}",
            )
        logging.info("uids %s", json.dumps(uids))
    return netuid


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--miners", default="smith1,smith2,smith3,adv1")
    ap.add_argument("--validators", default="val1")
    ap.add_argument("--commit-reveal", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s", stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    print(asyncio.run(main(a.miners.split(","), a.validators.split(","), a.commit_reveal)))
