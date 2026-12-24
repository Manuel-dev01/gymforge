"""Chain client against a live localnet subnet made by scripts/localnet_setup.py.

Run with GF_LOCALNET_NETUID=<netuid>; skipped otherwise.
"""

import asyncio
import os
import secrets

import pytest

NETUID = os.environ.get("GF_LOCALNET_NETUID")
pytestmark = [
    pytest.mark.localnet,
    pytest.mark.skipif(not NETUID, reason="GF_LOCALNET_NETUID not set"),
]


def test_commit_reveal_read_and_weights():
    import bittensor as bt

    from gymforge.chain.client import SubtensorChain
    from gymforge.chain.commitments import Reveal

    wallet = lambda n: bt.Wallet(f"gf_{n}", "default")  # noqa: E731

    async def go():
        async with SubtensorChain("local", int(NETUID)) as chain:
            uids = {n.hotkey: n.uid for n in await chain.neurons()}
            smith, thief, val = wallet("smith1"), wallet("adv1"), wallet("val1")
            h, h2 = secrets.token_hex(32), secrets.token_hex(32)

            block = await chain.commit_hash(smith, h)
            await chain.publish(smith, Reveal(h, block, "https://example.org/a.tar"))
            # The thief reveals a hash it never committed.
            await chain.publish(thief, Reveal(h, block, "https://example.org/b.tar"))
            # Channel 1 moves on to the next EP; the first reveal must stay provable.
            await chain.commit_hash(smith, h2)

            subs = {s.hotkey: s for s in await chain.submissions()}
            assert subs[smith.hotkey.ss58_address].ep_hash == h
            assert subs[smith.hotkey.ss58_address].commit_block == block
            assert thief.hotkey.ss58_address not in subs

            uid = uids[smith.hotkey.ss58_address]
            for mechid in (0, 1):
                await chain.set_weights(val, mechid, {uid: 1.0})
                row = (await chain.weights(mechid))[uids[val.hotkey.ss58_address]]
                assert row == {uid: 1.0}

    asyncio.run(go())
