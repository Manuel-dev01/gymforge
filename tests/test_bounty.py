"""An attester votes only for a package that they accepted themselves."""

import json

import pytest

from gymforge import bounty as b
from gymforge.ep.loader import canonical_tar, load_dir

ENV = "envs/interval-scheduling"
HASH, ADDRESS = "ab" * 32, "0x" + "5A" * 20
WHERE = {"contract": "0x" + "C0" * 20, "chain_id": 945, "bounty_id": 4}


@pytest.fixture
def state(tmp_path, request):
    package = load_dir(request.config.rootpath / ENV)
    (tmp_path / "packages").mkdir()
    (tmp_path / "packages" / f"{HASH}.tar").write_bytes(canonical_tar(package))
    rec = {"ep_hash": HASH, "hotkey": "5Smith", "status": "accepted", "q": 0.81239, "commit_time": 2000.0, "name": "x"}
    (tmp_path / "validator_state.json").write_text(json.dumps({"eps": [rec]}))
    return tmp_path, rec, package.manifest.skill_tags[0]


def check(state, signer="5Smith", **changes):
    path, rec, tag = state
    options = {"ep_hash": HASH, "address": ADDRESS, "signature": "0x" + "11" * 64, "skill_tag": tag,
               "min_q": 8000, "posted_at": 1000.0, **WHERE} | changes

    def verify(hotkey, message, signature):
        return hotkey == signer and message == b.payout_message(HASH, ADDRESS, **WHERE)

    return b.check_award(path, verify=verify, **options)


def test_a_good_claim_becomes_a_vote(state):
    vote = check(state)
    assert vote["q"] == 8123 and vote["smith"] == ADDRESS
    command = b.attest_command("0xC", 4, vote, "http://rpc", "me")
    assert command.startswith("cast send 0xC 'attest(uint256,bytes32,address,uint16)' 4 0xabab")
    assert " 8123 " in command and "private" not in command


@pytest.mark.parametrize("changes, reason", [
    ({"ep_hash": "cd" * 32}, "not assayed"),
    ({"skill_tag": "poetry"}, "skill tags"),
    ({"min_q": 8124}, "below"),
    ({"posted_at": 2000.0}, "older"),
    ({"signature": "zz"}, "malformed"),
    ({"address": "0x" + "5b" * 20}, "signature"),
    ({"address": "0x" + "00" * 20}, "EVM address"),
    ({"signer": "5Thief"}, "signature"),
    ({"bounty_id": 5}, "signature"),  # signed for another bounty, contract or chain
    ({"contract": "0x" + "C1" * 20}, "signature"),
    ({"chain_id": 964}, "signature"),
    ({"contract": "nowhere"}, "contract"),
])
def test_what_an_attester_refuses(state, changes, reason):
    with pytest.raises(b.BountyError, match=reason):
        check(state, **changes)


def test_a_broken_package_wins_nothing(state):
    path, rec, _ = state
    (path / "validator_state.json").write_text(json.dumps({"eps": [rec | {"status": "broken"}]}))
    with pytest.raises(b.BountyError, match="broken"):
        check(state)


def test_scores_round_the_same_way_everywhere():
    assert [b.bps(q) for q in (0, 0.29, 0.99999, 1.0, 0.57)] == [0, 2900, 9999, 10_000, 5700]
    assert b.tag_bytes32("scheduling") == "0x" + b"scheduling".hex().ljust(64, "0")
    with pytest.raises(b.BountyError):
        b.tag_bytes32("x" * 33)


def test_a_real_hotkey_signature():
    sp_core = pytest.importorskip("bittensor.sp_core")
    key = sp_core.Keypair.create_from_uri("//Alice")
    message = b.payout_message(HASH, ADDRESS, **WHERE)
    assert b.verify_hotkey(key.ss58_address, message, key.sign(message))
    assert not b.verify_hotkey(key.ss58_address, b.payout_message(HASH, "0x" + "5b" * 20, **WHERE), key.sign(message))


