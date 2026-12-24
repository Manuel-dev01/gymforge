"""Content-addressed store of panel transcripts.

    key             = sha256(canonical_json({model, system, prompt, params}))
    transcript_hash = sha256(canonical_json({key, response}))

A peer holding the files can check a published manifest offline. That proves the
transcripts are the ones the report was scored on; it does NOT prove the model
really produced them. For that, re-query a random sample.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping

CACHEABLE = ("ok", "truncated", "refusal")
_RESPONSE_FIELDS = ("status", "text", "finish_reason", "usage")
_KEY_RE = re.compile(r"^[0-9a-f]{64}$")


def canonical_json(obj: Any) -> bytes:
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode("ascii")


def _sha(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj)).hexdigest()


def request_key(model: str, system: str, prompt: str, params: Mapping[str, Any]) -> str:
    return _sha({"model": model, "system": system, "prompt": prompt, "params": dict(params)})


def transcript_hash(key: str, response: Mapping[str, Any]) -> str:
    return _sha({"key": key, "response": {f: response[f] for f in _RESPONSE_FIELDS}})


def make_manifest(entries: Iterable[tuple[str, str, str]]) -> dict[str, Any]:
    """``entries`` are (key, model, transcript_hash). Order and repeats don't matter."""
    rows = [{"key": k, "model": m, "hash": h} for k, m, h in sorted(set(entries))]
    return {"v": 0, "transcripts": rows, "root": _sha(rows)}


class TranscriptCache:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def path(self, key: str) -> Path:
        if not _KEY_RE.match(key):  # keys also arrive from peers' manifests
            raise ValueError("malformed transcript key")
        return self.root / key[:2] / f"{key}.json"

    def get(self, key: str) -> dict[str, Any] | None:
        """The stored response, or None if absent or not matching its own hashes."""
        path = self.path(key)
        try:
            entry = json.loads(path.read_text(encoding="utf-8"))
            req, resp = entry["request"], entry["response"]
            if (
                resp["status"] in CACHEABLE
                and request_key(req["model"], req["system"], req["prompt"], req["params"]) == key
                and transcript_hash(key, resp) == entry["transcript_hash"]
            ):
                return resp
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return None

    def put(self, request: Mapping[str, Any], response: Mapping[str, Any]) -> str:
        if response["status"] not in CACHEABLE:
            raise ValueError(f"refusing to cache status {response['status']!r}")
        if response.get("simulated"):
            raise ValueError("refusing to cache a simulated transcript")
        request = {f: request[f] for f in ("model", "system", "prompt", "params")}
        key = request_key(**request)
        resp = {f: response[f] for f in _RESPONSE_FIELDS}
        entry = {"request": request, "response": resp, "transcript_hash": transcript_hash(key, resp)}
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(canonical_json(entry))
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
        except PermissionError:
            # Windows refuses the replace while another reader has the file open.
            os.unlink(tmp)
            if self.get(key) is None:
                raise
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return key

    def verify_manifest(self, manifest: Mapping[str, Any]) -> list[str]:
        """Problems found when checking a peer's manifest against our files; [] = all good."""
        rows, problems = manifest["transcripts"], []
        if _sha(rows) != manifest["root"]:
            problems.append("root_mismatch")
        for row in rows:
            try:
                resp = self.get(row["key"])
            except ValueError:
                problems.append("bad_key")
                continue
            if resp is None:
                problems.append(f"missing_or_corrupt:{row['key']}")
            elif transcript_hash(row["key"], resp) != row["hash"]:
                problems.append(f"hash_mismatch:{row['key']}")
        return problems
