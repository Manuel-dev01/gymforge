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
