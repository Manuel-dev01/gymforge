"""Commitment payloads a Smith posts on mechanism 0.

Channel 1 carries the hash alone; channel 2 reveals where the package lives and
names the channel-1 block, so the claim "I committed h at block b" stays
checkable after channel 1 has been overwritten by the Smith's next EP.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

SMITH_MECH, BREAKER_MECH = 0, 1
HASH_CHANNEL, URL_CHANNEL = 1, 2
PAYLOAD_VERSION = 0
MAX_PAYLOAD_BYTES = 512  # runtime limit for a plaintext channel commitment

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


class PayloadError(ValueError):
    pass


@dataclass(frozen=True)
class Reveal:
    ep_hash: str
    commit_block: int
    url: str


def _dump(obj: dict) -> str:
    text = json.dumps(obj, separators=(",", ":"), sort_keys=True)
    if len(text.encode()) > MAX_PAYLOAD_BYTES:
        raise PayloadError("payload exceeds 512 bytes")
    return text


def _load(text: str) -> dict:
    if not isinstance(text, str) or len(text.encode("utf-8", "replace")) > MAX_PAYLOAD_BYTES:
        raise PayloadError("missing or oversized payload")
    try:
        obj = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise PayloadError("not JSON") from exc
    if not isinstance(obj, dict) or type(obj.get("v")) is not int or obj["v"] != PAYLOAD_VERSION:
        raise PayloadError("unknown payload version")
    if not isinstance(obj.get("h"), str) or not _HEX64.match(obj["h"]):
        raise PayloadError("bad hash")
    return obj


def encode_hash(ep_hash: str) -> str:
    text = _dump({"v": PAYLOAD_VERSION, "h": ep_hash})
    decode_hash(text)
    return text


def decode_hash(text: str) -> str:
    return _load(text)["h"]


def encode_reveal(reveal: Reveal) -> str:
    text = _dump(
        {"v": PAYLOAD_VERSION, "h": reveal.ep_hash, "b": reveal.commit_block, "url": reveal.url}
    )
    decode_reveal(text)
    return text


def decode_reveal(text: str) -> Reveal:
    obj = _load(text)
    if type(obj.get("b")) is not int or obj["b"] < 0:
        raise PayloadError("bad commit block")
    if not isinstance(obj.get("url"), str) or not obj["url"].startswith(("https://", "http://")):
        raise PayloadError("bad url")
    return Reveal(obj["h"], obj["b"], obj["url"])
