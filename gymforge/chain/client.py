"""Thin async wrapper over the bittensor 11.x SDK. The only module importing it.

Works around behaviour seen on the live runtime:
  * owner calls fail inside the admin freeze window before each epoch -> wait;
  * MEV-shielded registrations are sometimes dropped by the pool -> re-check, retry;
  * set_weights is rate limited per mechanism, counted from registration -> report
    how long to wait instead of failing the validator loop.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

from gymforge.chain import commitments as cm
from gymforge.chain.pricing import MAX_PRICE

log = logging.getLogger("gymforge.chain")

REVEAL_S = 600.0  # as in assay/config.yaml, for callers that have no config
BLOCK_S = 12  # blocks never come faster than this on testnet


class ChainFailure(RuntimeError):
    pass


@dataclass(frozen=True)
class NeuronInfo:
    uid: int
    hotkey: str
    coldkey: str
    validator_permit: bool
    incentive: float = 0.0
    registered_at: int = 0  # block; a UID is reused after its holder is deregistered


@dataclass(frozen=True)
class Submission:
    """A revealed EP whose hash commitment has been verified against the chain."""

    uid: int
    hotkey: str
    ep_hash: str
    url: str
    commit_block: int
    commit_time: float  # chain timestamp of commit_block, unix seconds
    reveal_time: float  # the same for the reveal; see Chain.revealed_at


def open_wallet(name: str, hotkey: str = "default") -> Any:
    import bittensor as bt

    return bt.Wallet(name, hotkey)


class Chain(Protocol):
    netuid: int

    async def block(self) -> int: ...
    async def block_time_of(self, block: int) -> float: ...
    async def neurons(self) -> list[NeuronInfo]: ...
    async def owner_uid(self) -> int | None: ...
    async def commit_hash(self, wallet: Any, ep_hash: str, mechid: int = 0) -> int: ...
    async def publish(self, wallet: Any, reveal: cm.Reveal, mechid: int = 0) -> int: ...
    async def submissions(
        self, skip: set[str] = frozenset(), mechid: int = 0, reveal_s: float = REVEAL_S
    ) -> list[Submission]: ...
    async def committed(self, hotkey: str, mechid: int, block: int) -> str | None: ...
    async def revealed_at(
        self, hotkey: str, mechid: int, ep_hash: str, commit_block: int, reveal_s: float
    ) -> float | None: ...
    async def epoch(self) -> tuple[int, int] | None: ...
    async def set_weights(self, wallet: Any, mechid: int, weights: dict[int, float]) -> str: ...
    async def weights(self, mechid: int) -> dict[int, dict[int, float]]: ...


class NoValidatorPermit(ChainFailure):
    """Permits are handed out at epoch boundaries, so a newly staked validator must wait."""


class CommitTooExpensive(ChainFailure):
    """Every commit raises the price of the next one; it halves with time. Try again later."""


def allowed_network(network: str) -> bool:
    """An allowlist, so that a new name or address of mainnet can't slip through."""
    if network in ("test", "local"):
        return True
    url = urlsplit(network)
    return url.scheme in ("ws", "wss") and url.hostname in (
        "localhost", "127.0.0.1", "::1", "test.finney.opentensor.ai")


class SubtensorChain:
    """Use as ``async with SubtensorChain("test", netuid) as chain``."""

    def __init__(self, network: str, netuid: int, max_burn_tao: str = f"{MAX_PRICE:g}"):
        if not allowed_network(network):
            raise ChainFailure(f"Gymforge runs on testnet and localnet only, not on {network!r}")
        self.network, self.netuid, self.max_burn_tao = network, netuid, max_burn_tao
        # A private localnet never reorgs in practice; elsewhere wait for finality.
        self._submit = {"wait_for_finalization": network != "local"}
        self._client: Any = None

    async def __aenter__(self) -> "SubtensorChain":
        import bittensor as bt

        self._bt = bt
        self._context = bt.Subtensor(self.network)
        self._client = await self._context.__aenter__()  # not the Subtensor itself
        return self

    async def __aexit__(self, *exc) -> None:
        await self._context.__aexit__(*exc)

    @property
    def raw(self) -> Any:
        return self._client

    # -- reads ---------------------------------------------------------------

    async def block(self) -> int:
        return await self._client.block()

    async def block_time_of(self, block: int) -> float:
        info = await self._client.block_info(block)
        if info is None:
            raise ChainFailure(f"block {block} is unavailable on this node")
        return info.timestamp.timestamp()

    async def neurons(self) -> list[NeuronInfo]:
        meta = await self._client.subnets.metagraph(netuid=self.netuid)
        return [
            NeuronInfo(n.uid, n.hotkey, n.coldkey, n.validator_permit, n.incentive, n.block_at_registration)
            for n in meta.neurons
        ]

    async def owner_uid(self) -> int | None:
        storage = self._bt.storage.SubtensorModule
        hotkey = await self._client.query(storage.SubnetOwnerHotkey, [self.netuid])
        return await self._client.read("uid", hotkey_ss58=hotkey, netuid=self.netuid)

    async def _channel(self, hotkey: str, channel: int, mechid: int, block: int | None = None):
        view = self._client if block is None else await self._client.at(block)
        return await view.identity.channel_commitment(
            netuid=self.netuid,
            mechid=mechid,
            channel=channel,
            hotkey_ss58=hotkey,
        )

    async def committed(self, hotkey: str, mechid: int, block: int) -> str | None:
        """The hash that ``hotkey`` committed in exactly this block, or None."""
        proof = await self._channel(hotkey, cm.HASH_CHANNEL, mechid)
        if proof is None or proof.block != block:
            # Overwritten by a later EP: look at the state right after the claim.
            proof = await self._channel(hotkey, cm.HASH_CHANNEL, mechid, block)
        return cm.decode_hash(proof.data) if proof is not None and proof.block == block else None

    async def revealed_at(
        self, hotkey: str, mechid: int, ep_hash: str, commit_block: int, reveal_s: float
    ) -> float | None:
        """When ``ep_hash`` was revealed, or None if the chain doesn't show it.

        The channel only holds the latest reveal. If that one is late, it may merely be
        a new address for a package that was revealed in time, so look at the state as
        it was at the deadline too.
        """
        deadline = commit_block + int(reveal_s // BLOCK_S)
        committed, late = await self.block_time_of(commit_block), None
        for at in (None, deadline):
            if at is not None and at >= await self.block():
                break
            record = await self._channel(hotkey, cm.URL_CHANNEL, mechid, at)
            try:
                if record is None or not record.data or cm.decode_reveal(record.data).ep_hash != ep_hash:
                    continue
            except cm.PayloadError:
                continue
            when = await self.block_time_of(record.block)
            if when - committed <= reveal_s:
                return when
            late = late or when
        return late

    async def submissions(
        self, skip: set[str] = frozenset(), mechid: int = cm.SMITH_MECH, reveal_s: float = REVEAL_S
    ) -> list[Submission]:
        """Every live reveal whose claimed hash commitment is really on chain."""
        out = []
        for n in await self.neurons():
            try:
                record = await self._channel(n.hotkey, cm.URL_CHANNEL, mechid)
                if record is None or not record.data:
                    continue
                reveal = cm.decode_reveal(record.data)
                if reveal.ep_hash in skip:
                    continue
                if (
                    await self.committed(n.hotkey, mechid, reveal.commit_block) != reveal.ep_hash
                    or record.block <= reveal.commit_block
                ):
                    raise cm.PayloadError("reveal does not match an earlier hash commitment")
                when = await self.block_time_of(reveal.commit_block)
                revealed = await self.revealed_at(n.hotkey, mechid, reveal.ep_hash, reveal.commit_block, reveal_s)
                if revealed is None:
                    continue  # overwritten while we were reading
            except cm.PayloadError as exc:
                log.warning("uid %s: ignoring submission: %s", n.uid, exc)
                continue
            except Exception as exc:  # one odd hotkey must not blind the validator
                log.warning("uid %s: cannot read submission: %r", n.uid, exc)
                continue
            out.append(
                Submission(n.uid, n.hotkey, reveal.ep_hash, reveal.url, reveal.commit_block, when, revealed)
            )
        return sorted(out, key=lambda s: (s.commit_block, s.ep_hash))

    async def weights(self, mechid: int) -> dict[int, dict[int, float]]:
        return await self._client.weights.weights(netuid=self.netuid, mechid=mechid)

    async def snapshot(self) -> dict[str, Any]:
        """One metrics record: who earns what, as decided by whom, and what taking part costs."""
        at = await self._client.at()
        block = at.block
        meta = await at.subnets.metagraph(netuid=self.netuid)
        prices = {}
        for mechid, name in ((cm.SMITH_MECH, "smith"), (cm.BREAKER_MECH, "breaker")):
            burn = await at.identity.commit_burn(netuid=self.netuid, mechid=mechid, channel=cm.HASH_CHANNEL)
            prices[name] = None if burn is None or burn["burn"] is None else float(burn["burn"].tao)
        return {
            "block": block,
            "time": await self.block_time_of(block),
            "netuid": self.netuid,
            "owner_uid": await self.owner_uid(),
            "register_tao": float((await at.subnets.burn(netuid=self.netuid)).tao),
            "commit_tao": prices,
            "neurons": [
                {
                    "uid": n.uid, "hotkey": n.hotkey, "permit": n.validator_permit,
                    "incentive": round(n.incentive, 6), "dividends": round(n.dividends, 6),
                    # A subnet's own token, not TAO.
                    "emission": round(float(n.emission.alpha), 6), "stake": round(float(n.total_stake.alpha), 6),
                    "last_update": n.last_update,
                }
                for n in meta.neurons
            ],
            "weights": {
                str(mechid): {
                    str(v): {str(u): round(w, 5) for u, w in row.items()}
                    for v, row in (await at.weights.weights(netuid=self.netuid, mechid=mechid)).items() if row
                }
                for mechid in (cm.SMITH_MECH, cm.BREAKER_MECH)
            },
        }

    # -- writes --------------------------------------------------------------

    async def execute(self, intent: Any, wallet: Any, what: str = "", **kwargs: Any) -> Any:
        """Run an intent, raising ChainFailure unless it succeeded on chain."""
        result = await self._client.execute(intent, wallet, **{**self._submit, **kwargs})
        if not result.success:
            raise ChainFailure(f"{what or type(intent).__name__}: {result.message}")
        log.info("%s ok (%s)", what or type(intent).__name__, result.extrinsic_id)
        return result

    async def _commit(self, wallet: Any, mechid: int, channel: int, data: str) -> int:
        intent = self._bt.SetChannelCommitment(
            netuid=self.netuid,
            mechid=mechid,
            channel=channel,
            data=data,
            max_burn_tao=self.max_burn_tao,
        )
        try:
            result = await self.execute(intent, wallet, f"commit m{mechid}/ch{channel}")
        except ChainFailure as exc:
            if "max_burn" in str(exc):
                raise CommitTooExpensive(f"commit costs more than {self.max_burn_tao} TAO right now") from exc
            raise
        return int(result.extrinsic_id.split("-")[0])

    async def _can_reveal_too(self, wallet: Any, mechid: int, data: str) -> None:
        """A commit without its reveal is money lost, and each of the two pays a fee."""
        intent = self._bt.SetChannelCommitment(
            netuid=self.netuid, mechid=mechid, channel=cm.HASH_CHANNEL, data=data, max_burn_tao=self.max_burn_tao)
        fee = float((await self._client.plan(intent, wallet)).fee.tao)
        burn = await self._client.identity.commit_burn(netuid=self.netuid, mechid=mechid, channel=cm.HASH_CHANNEL)
        price = 0.0 if burn is None or burn["burn"] is None else float(burn["burn"].tao)
        held = float((await self._client.balances.get(wallet.coldkeypub.ss58_address)).tao)
        need = price * 1.3 + fee * 2.02  # others may commit first and raise the price
        if held < need:
            raise ChainFailure(f"a commit and its reveal need about {need:.4f} TAO, the wallet has {held:.4f}")

    async def commit_hash(self, wallet: Any, ep_hash: str, mechid: int = cm.SMITH_MECH) -> int:
        await self._can_reveal_too(wallet, mechid, cm.encode_hash(ep_hash))
        return await self._commit(wallet, mechid, cm.HASH_CHANNEL, cm.encode_hash(ep_hash))

    async def publish(self, wallet: Any, reveal: cm.Reveal, mechid: int = cm.SMITH_MECH) -> int:
        return await self._commit(wallet, mechid, cm.URL_CHANNEL, cm.encode_reveal(reveal))

    async def epoch(self) -> tuple[int, int] | None:
        """First block of this epoch, and of the next one."""
        status = await self._client.read("epoch_status", netuid=self.netuid)
        return status["next_epoch_start_block"] - status["tempo"], status["next_epoch_start_block"]

    async def set_weights(self, wallet: Any, mechid: int, weights: dict[int, float]) -> str:
        """Submit weights; returns the extrinsic id. Waits out the rate limit."""
        intent = self._bt.SetWeights(netuid=self.netuid, mechid=mechid, weights=weights)
        for _ in range(4):
            try:
                result = await self.execute(intent, wallet, f"set weights mech {mechid}")
                return result.extrinsic_id
            except ChainFailure as exc:
                # The node only says "bad request" when the permit is missing.
                me = next((n for n in await self.neurons() if n.hotkey == wallet.hotkey.ss58_address), None)
                if me is not None and not me.validator_permit:
                    left = (await self._client.read("epoch_status", netuid=self.netuid))["blocks_remaining"]
                    raise NoValidatorPermit(f"no validator permit; next epoch in {left} blocks") from exc
                raise
            except self._bt.ChainError as exc:
                if getattr(exc, "code", None) != self._bt.ErrorCode.RATE_LIMITED:
                    raise ChainFailure(str(exc)) from exc
                log.info("weights rate limited, waiting: %s", exc)
                target = await self.block() + 25
                await self._client.wait_for_block(target)
        raise ChainFailure(f"mechanism {mechid} weights still rate limited")

    async def owner_execute(self, intent_or_call: Any, wallet: Any, what: str) -> Any:
        """Owner call that first waits until the admin freeze window has passed."""
        storage = self._bt.storage.SubtensorModule
        window = int(await self._client.query(storage.AdminFreezeWindow) or 0)
        for attempt in range(3):
            status = await self._client.read("epoch_status", netuid=self.netuid)
            if status["tempo"] <= window:
                raise ChainFailure(
                    f"tempo {status['tempo']} <= freeze window {window}: owner calls can never land"
                )
            # The call lands a few blocks after submission; keep a margin.
            if status["blocks_remaining"] <= window + 12:
                await self._client.wait_for_block(status["next_epoch_start_block"] + 2)
            if isinstance(intent_or_call, self._bt.Intent):
                result = await self._client.execute(intent_or_call, wallet, **self._submit)
            else:
                result = await self._client.submit_call(intent_or_call, wallet, **self._submit)
            if result.success:
                log.info("%s ok (%s)", what, result.extrinsic_id)
                return result
            if "weights window" not in result.message:
                break
        raise ChainFailure(f"{what}: {result.message}")

    async def ensure_registered(self, wallet: Any, retries: int = 8) -> int:
        hotkey = wallet.hotkey.ss58_address
        for attempt in range(retries):
            uid = await self._client.read("uid", hotkey_ss58=hotkey, netuid=self.netuid)
            if uid is not None:
                return uid
            try:
                result = await self._client.execute(
                    self._bt.BurnedRegister(netuid=self.netuid, rate_tolerance=0.5),
                    wallet,
                    **self._submit,
                )
                log.info("register %s: %s", hotkey[:8], result.message)
            except self._bt.ChainError as exc:  # e.g. no MEV-shield key for this slot
                log.info("register %s: %s", hotkey[:8], exc)
            # A dropped shield carrier reports failure though the inner call may land.
            await asyncio.sleep(1)
        uid = await self._client.read("uid", hotkey_ss58=hotkey, netuid=self.netuid)
        if uid is None:
            raise ChainFailure(f"could not register {hotkey}")
        return uid
