"""Evaluation seeds nobody can choose: derived from a drand quicknet round.

    r        = first quicknet round published strictly after commit_time + delay
    seeds[i] = be_u64(sha256(signature(r) || ep_hash || be_u64(i))[:8])

``ep_hash`` is the 32 raw bytes. The EP hash is committed before round r exists,
so authors cannot tune to the seeds and validators cannot cherry-pick them.
"""

from __future__ import annotations

import hashlib
import math
import time

import httpx

QUICKNET_HASH = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"
QUICKNET_GENESIS = 1692803367
QUICKNET_PERIOD = 3
RELAYS = ("https://api.drand.sh", "https://api2.drand.sh", "https://drand.cloudflare.com")


class DrandUnavailable(RuntimeError):
    pass


def round_time(rnd: int) -> int:
    return QUICKNET_GENESIS + (rnd - 1) * QUICKNET_PERIOD


def evaluation_round(commit_time_s: float, delay_s: float = 60) -> int:
    """First round whose publication time is strictly after commit + delay."""
    return max(1, math.floor((commit_time_s + delay_s - QUICKNET_GENESIS) / QUICKNET_PERIOD) + 2)


def derive_seeds(signature: bytes, ep_hash: bytes, n: int, start: int = 0) -> list[int]:
    if len(ep_hash) != 32:
        raise ValueError("ep_hash must be 32 raw bytes")
    return [
        int.from_bytes(
            hashlib.sha256(signature + ep_hash + i.to_bytes(8, "big")).digest()[:8], "big"
        )
        for i in range(start, start + n)
    ]


def _ask(relay: str, rnd: int) -> bytes:
    try:
        resp = httpx.get(f"{relay}/{QUICKNET_HASH}/public/{rnd}", timeout=8)
        if resp.status_code != 200:
            raise DrandUnavailable(f"{relay}: HTTP {resp.status_code}")
        body = resp.json()
        sig = bytes.fromhex(body["signature"])
        if body["round"] == rnd and hashlib.sha256(sig).hexdigest() == body["randomness"]:
            return sig
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise DrandUnavailable(f"{relay}: {type(exc).__name__}") from exc
    raise DrandUnavailable(f"{relay}: inconsistent beacon")


def agreed_signature(rnd: int, quorum: int = 2) -> bytes:
    """Round ``rnd``'s signature as told by at least ``quorum`` relays, none disagreeing. For past rounds."""
    answers, errors = [], []
    for relay in RELAYS:
        try:
            answers.append(_ask(relay, rnd))
        except DrandUnavailable as exc:
            errors.append(str(exc))
    if len(answers) < quorum or len(set(answers)) != 1:
        raise DrandUnavailable(f"round {rnd}: {len(answers)} answers, {len(set(answers))} different; {errors}")
    return answers[0]


def fetch_signature(rnd: int, timeout_s: float = 45) -> bytes:
    """Fetch round ``rnd``'s signature, waiting for publication if necessary.

    The relay's (randomness == sha256(signature)) identity is checked. The BLS
    signature itself is not verified here: relays are cross-checked by audit.
    """
    deadline = time.time() + max(0.0, round_time(rnd) - time.time()) + timeout_s
    last = "no attempt"
    while time.time() < deadline:
        wait = round_time(rnd) + 0.5 - time.time()
        if wait > 0:
            time.sleep(wait)
        for relay in RELAYS:
            try:
                return _ask(relay, rnd)
            except DrandUnavailable as exc:
                last = str(exc)
        time.sleep(1)
    raise DrandUnavailable(f"round {rnd}: {last}")
