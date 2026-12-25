"""The off-chain half of contracts/src/PatronBounty.sol.

A Smith signs "pay this bounty for this package to this EVM address" with the hotkey that
committed the package. The message names the contract, so it is no use for another one. An attester checks that signature and their own validator's
verdict before voting, and gets the exact `cast` command to send. This module never
sees a private key of either chain apart from the Smith's hotkey signing its message.
"""

from __future__ import annotations

import json
import re
import shlex
from pathlib import Path
from typing import Any, Callable

from gymforge.ep.loader import load_tar

_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
_HEX64 = re.compile(r"[0-9a-f]{64}")


class BountyError(ValueError):
    pass


def payout_message(ep_hash: str, address: str, contract: str, chain_id: int, bounty_id: int) -> bytes:
    if not _HEX64.fullmatch(ep_hash):
        raise BountyError("the package hash must be 64 lowercase hex digits")
    if not _ADDRESS.fullmatch(address) or int(address, 16) == 0:
        raise BountyError("not an EVM address")
    if not _ADDRESS.fullmatch(contract):
        raise BountyError("the contract is not an EVM address")
    return (f"gymforge bounty payout: bounty {bounty_id} of contract {contract.lower()} on chain {chain_id}, "
            f"package {ep_hash} to {address.lower()}").encode()


def verify_hotkey(hotkey: str, message: bytes, signature: bytes) -> bool:
    from bittensor.sp_core import Keypair

    return bool(Keypair(ss58_address=hotkey).verify(message, signature))


def bps(q: float) -> int:
    """Rounded down: a score just below the patron's minimum doesn't reach it."""
    return min(10_000, int(q * 10_000 + 1e-6))


def check_award(
    state: Path, ep_hash: str, address: str, signature: str, skill_tag: str, min_q: int, posted_at: float,
    verify: Callable[[str, bytes, bytes], bool] = verify_hotkey,
    *, contract: str, chain_id: int, bounty_id: int,
) -> dict[str, Any]:
    """The vote an attester should cast, or BountyError with the reason not to."""
    message = payout_message(ep_hash, address, contract, chain_id, bounty_id)
    raw = json.loads((state / "validator_state.json").read_text(encoding="utf-8"))
    rec = next((r for r in raw["eps"] if r["ep_hash"] == ep_hash), None)
    if rec is None:
        raise BountyError("this validator has not assayed that package")
    if rec["status"] != "accepted":
        raise BountyError(f"the package is {rec['status']}")
    if rec["commit_time"] <= posted_at:
        raise BountyError("the package is older than the bounty")
    path = state / "packages" / f"{ep_hash}.tar"
    manifest = load_tar(path.read_bytes()).manifest
    tags = manifest.skill_tags
    if skill_tag not in tags:
        raise BountyError(f"the package has the skill tags {', '.join(tags)}")
    if bps(rec["q"]) < min_q:
        raise BountyError(f"score {bps(rec['q'])} is below {min_q}")
    try:
        signed = verify(rec["hotkey"], message, bytes.fromhex(signature.removeprefix("0x")))
    except ValueError as exc:
        raise BountyError("malformed signature") from exc
    if not signed:
        raise BountyError("the signature is not from the hotkey that committed the package")
    return {"ep_hash": ep_hash, "smith": address, "q": bps(rec["q"]), "name": rec["name"], "hotkey": rec["hotkey"],
            "description": manifest.description, "package": str(path)}


def tag_bytes32(tag: str) -> str:
    raw = tag.encode("ascii")
    if not 0 < len(raw) <= 32:
        raise BountyError("a skill tag has 1 to 32 characters")
    return "0x" + raw.ljust(32, b"\0").hex()


def attest_command(contract: str, bounty_id: int, vote: dict[str, Any], rpc: str, account: str) -> str:
    return shlex.join([
        "cast", "send", contract, "attest(uint256,bytes32,address,uint16)", str(bounty_id),
        "0x" + vote["ep_hash"], vote["smith"], str(vote["q"]), "--rpc-url", rpc, "--account", account,
    ])
