"""In-memory chain with the same commit/reveal rules, for tests and offline demos."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from gymforge.chain import commitments as cm
from gymforge.chain.client import REVEAL_S, ChainFailure, NeuronInfo, Submission


def mock_wallet(name: str) -> Any:
    return SimpleNamespace(name=name, hotkey=SimpleNamespace(ss58_address=f"mock-{name}"))


class MockChain:
    def __init__(self, netuid: int = 0, genesis_time: float = 1_790_000_000.0, block_s: float = 12):
        self.netuid, self._genesis, self._block_s = netuid, genesis_time, block_s
        self._block = 1
        self._neurons: list[str] = []
        self._history: dict[tuple[str, int, int], list[tuple[int, str]]] = {}
        self._weights: dict[int, dict[int, dict[int, float]]] = {0: {}, 1: {}}
        self.epoch_blocks = 0  # no epochs

    async def __aenter__(self) -> "MockChain":
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    def _tick(self) -> int:
        self._block += 1
        return self._block

    def _uid(self, hotkey: str) -> int:
        if hotkey not in self._neurons:
            raise ChainFailure(f"{hotkey} is not registered")
        return self._neurons.index(hotkey)

    async def ensure_registered(self, wallet: Any) -> int:
        hotkey = wallet.hotkey.ss58_address
        if hotkey not in self._neurons:
            self._neurons.append(hotkey)
            self._tick()
        return self._uid(hotkey)

    async def block(self) -> int:
        return self._block

    async def epoch(self) -> tuple[int, int] | None:
        if not self.epoch_blocks:
            return None
        start = self._block - self._block % self.epoch_blocks
        return start, start + self.epoch_blocks

    async def block_time_of(self, block: int) -> float:
        return self._genesis + block * self._block_s

    async def neurons(self) -> list[NeuronInfo]:
        return [NeuronInfo(i, h, h, i == 0) for i, h in enumerate(self._neurons)]

    async def owner_uid(self) -> int | None:
        return 0 if self._neurons else None

    async def _commit(self, wallet: Any, mechid: int, channel: int, data: str) -> int:
        hotkey = wallet.hotkey.ss58_address
        self._uid(hotkey)
        block = self._tick()
        self._history.setdefault((hotkey, mechid, channel), []).append((block, data))
        return block

    async def commit_hash(self, wallet: Any, ep_hash: str, mechid: int = cm.SMITH_MECH) -> int:
        return await self._commit(wallet, mechid, cm.HASH_CHANNEL, cm.encode_hash(ep_hash))

    async def publish(self, wallet: Any, reveal: cm.Reveal, mechid: int = cm.SMITH_MECH) -> int:
        return await self._commit(wallet, mechid, cm.URL_CHANNEL, cm.encode_reveal(reveal))

    async def committed(self, hotkey: str, mechid: int, block: int) -> str | None:
        data = dict(self._history.get((hotkey, mechid, cm.HASH_CHANNEL), [])).get(block)
        return None if data is None else cm.decode_hash(data)

    async def revealed_at(
        self, hotkey: str, mechid: int, ep_hash: str, commit_block: int, reveal_s: float
    ) -> float | None:
        blocks = [
            at for at, data in self._history.get((hotkey, mechid, cm.URL_CHANNEL), [])
            if at > commit_block and cm.decode_reveal(data).ep_hash == ep_hash
        ]
        return await self.block_time_of(blocks[0]) if blocks else None

    async def submissions(
        self, skip: set[str] = frozenset(), mechid: int = cm.SMITH_MECH, reveal_s: float = REVEAL_S
    ) -> list[Submission]:
        out = []
        for uid, hotkey in enumerate(self._neurons):
            reveals = self._history.get((hotkey, mechid, cm.URL_CHANNEL))
            if not reveals:
                continue
            at, data = reveals[-1]
            reveal = cm.decode_reveal(data)
            if (
                reveal.ep_hash in skip
                or at <= reveal.commit_block
                or await self.committed(hotkey, mechid, reveal.commit_block) != reveal.ep_hash
            ):
                continue
            when = await self.block_time_of(reveal.commit_block)
            seen = await self.revealed_at(hotkey, mechid, reveal.ep_hash, reveal.commit_block, reveal_s)
            out.append(
                Submission(uid, hotkey, reveal.ep_hash, reveal.url, reveal.commit_block, when, seen)
            )
        return sorted(out, key=lambda s: (s.commit_block, s.ep_hash))

    async def set_weights(self, wallet: Any, mechid: int, weights: dict[int, float]) -> str:
        total = sum(weights.values())
        if total <= 0:
            raise ChainFailure("all weights are zero")
        self._weights[mechid][self._uid(wallet.hotkey.ss58_address)] = {
            u: w / total for u, w in weights.items() if w > 0
        }
        return f"{self._tick()}-0"

    async def weights(self, mechid: int) -> dict[int, dict[int, float]]:
        return self._weights[mechid]
