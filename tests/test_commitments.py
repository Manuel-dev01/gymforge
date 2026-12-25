import asyncio

import pytest

from gymforge.chain import commitments as cm
from gymforge.chain.mock import MockChain, mock_wallet

H = "ab" * 32


def test_payload_round_trip():
    assert cm.decode_hash(cm.encode_hash(H)) == H
    r = cm.Reveal(H, 7, "https://example.org/x.tar")
    assert cm.decode_reveal(cm.encode_reveal(r)) == r


@pytest.mark.parametrize(
    "text",
    ["", "[]", "{", "null", '{"v":1,"h":"%s"}' % H, '{"v":true,"h":"%s"}' % H, '{"v":0,"h":"zz"}',
     '{"v":0,"h":"%s"}' % H.upper(), "[" * 600, '{"v":0,"h":%s}' % ("[" * 400)],
)
def test_hostile_payloads(text):
    with pytest.raises(cm.PayloadError):
        cm.decode_hash(text)


def test_reveal_must_fit_and_use_http():
    with pytest.raises(cm.PayloadError):
        cm.encode_reveal(cm.Reveal(H, 1, "https://x/" + "a" * 600))
    with pytest.raises(cm.PayloadError):
        cm.encode_reveal(cm.Reveal(H, 1, "file:///etc/passwd"))


def test_mock_chain_rejects_unbacked_reveals():
    async def go():
        chain, a, b = MockChain(), mock_wallet("a"), mock_wallet("b")
        for w in (a, b):
            await chain.ensure_registered(w)
        block = await chain.commit_hash(a, H)
        await chain.publish(b, cm.Reveal(H, block, "https://x/y"))  # b never committed H
        assert await chain.submissions() == []
        await chain.publish(a, cm.Reveal(H, block, "https://x/y"))
        await chain.commit_hash(a, "cd" * 32)  # overwriting channel 1 keeps the first valid
        assert [s.hotkey for s in await chain.submissions()] == ["mock-a"]
        assert await chain.submissions(skip={H}) == []

    asyncio.run(go())


@pytest.mark.parametrize("network, ok", [
    ("test", True), ("local", True), ("ws://127.0.0.1:9944", True), ("wss://test.finney.opentensor.ai:443", True),
    ("finney", False), ("archive", False), ("", False), ("wss://entrypoint-finney.opentensor.ai:443", False),
    ("wss://lite.chain.opentensor.ai", False), ("wss://example.org/test.finney.opentensor.ai", False),
])
def test_only_testnet_and_localnet(network, ok):
    from gymforge.chain.client import ChainFailure, SubtensorChain

    if ok:
        SubtensorChain(network, 1)
    else:
        with pytest.raises(ChainFailure):
            SubtensorChain(network, 1)


def test_revealed_at_looks_back_to_the_deadline():
    """A package that moved later shows up as late, unless one looks at the state at the deadline."""
    import json
    from types import SimpleNamespace

    from gymforge.chain.client import SubtensorChain

    reveals = [(103, H), (900, H)]
    chain = SubtensorChain("test", 1)

    async def channel(hotkey, channel, mechid, block=None):
        seen = [(b, h) for b, h in reveals if block is None or b <= block]
        return SimpleNamespace(block=seen[-1][0], data=cm.encode_reveal(cm.Reveal(seen[-1][1], 100, "https://x/y")))

    async def block():
        return 1000

    async def time_of(b):
        return b * 12.0

    chain._channel, chain.block, chain.block_time_of = channel, block, time_of
    ask = lambda: asyncio.run(chain.revealed_at("k", 0, H, 100, 600))  # noqa: E731
    assert ask() == 103 * 12
    reveals[:] = [(103, "cd" * 32), (900, H)]
    assert ask() == 900 * 12
    reveals[:] = [(103, "cd" * 32)]
    assert ask() is None
    assert json.loads(cm.encode_hash(H))["h"] == H
