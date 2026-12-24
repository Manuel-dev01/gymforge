"""End-to-end demo: Smiths commit and reveal EPs, a validator assays them and sets weights.

Default: a real subtensor localnet (scripts/localnet_up.sh). --offline swaps only
the chain for an in-memory mock; sandbox, Assay and drand beacon stay real.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import functools
import http.server
import json
import logging
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

from gymforge.assay.config import load_config  # noqa: E402
from gymforge.chain.client import NoValidatorPermit  # noqa: E402
from gymforge.chain.mock import MockChain, mock_wallet  # noqa: E402
from gymforge.neurons.fetch import fetch_package  # noqa: E402
from gymforge.neurons.smith_miner import DirPublisher, submit  # noqa: E402
from gymforge.neurons.validator import Validator  # noqa: E402
from gymforge.sandbox.runner import get_runner  # noqa: E402

HONEST = {
    "smith1": "arithmetic-chains",
    "smith2": "graph-shortest-path",
    "smith3": "modular-arithmetic",
    "smith4": "string-transform",
    "smith5": "interval-scheduling",
}
ATTACKS = {
    "adv1": ("adversaries/always_true", "verifier accepts anything"),
    "adv2": ("envs/arithmetic-chains", "byte-for-byte copy of smith1's EP"),
}
MINERS = [*HONEST, *ATTACKS]
SEED_DELAY_S = 6  # 60 s on testnet; shortened so the demo fits in a clip

BOLD, RED, GREEN, DIM, END = "\033[1m", "\033[31m", "\033[32m", "\033[2m", "\033[0m"


def title(text: str) -> None:
    print(f"\n{BOLD}== {text}{END}", flush=True)


def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, str]:
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", 0), functools.partial(Quiet, directory=str(directory))
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


async def play(chain, wallet_of, state: Path) -> bool:
    cfg = copy.deepcopy(load_config())
    cfg["seeds"]["delay_s"] = SEED_DELAY_S
    cfg["config_version"] += "+demo"
    runner = get_runner()
    server, base_url = serve(state / "public")
    try:
        title("Smiths commit a hash on chain, then reveal the package")
        for miner in MINERS:
            path = ROOT / (f"envs/{HONEST[miner]}" if miner in HONEST else ATTACKS[miner][0])
            reveal = await submit(chain, wallet_of(miner), path, DirPublisher(state / "public", base_url))
            note = "" if miner in HONEST else f"  {RED}<- attack: {ATTACKS[miner][1]}{END}"
            print(f"  {miner:<7} block {reveal.commit_block:<6} {reveal.ep_hash[:16]}  {path.name}{note}")

        title("Validator: fetch, check hash, derive seeds from drand, assay in Docker")
        validator = Validator(
            chain, wallet_of("val1"), runner, state, cfg=cfg,
            fetch=functools.partial(fetch_package, allow_local=True),
        )
        started = time.time()
        for _ in range(3):  # an infrastructure hiccup leaves an EP pending, not rejected
            await validator.step(set_weights=False)
            if all(r.status != "pending" for r in validator.records.values()):
                break
        while True:
            try:
                await validator.step()
                break
            except NoValidatorPermit as exc:
                print(f"  {DIM}waiting: {exc}{END}")
                await asyncio.sleep(3)
        took = time.time() - started
    finally:
        server.shutdown()

    uid_of = {n.hotkey: n.uid for n in await chain.neurons()}
    miner_of = {wallet_of(m).hotkey.ss58_address: m for m in MINERS}
    for rec in sorted(validator.records.values(), key=lambda r: r.commit_block):
        colour = GREEN if rec.status == "accepted" else RED
        reasons = ", ".join(rec.reasons[:3]) + (f" (+{len(rec.reasons) - 3} more)" if len(rec.reasons) > 3 else "")
        print(f"  {miner_of[rec.hotkey]:<7} {rec.name:<22} {colour}{rec.status:<9}{END} {reasons}")
    print(f"  {DIM}{len(validator.records)} EPs assayed in {took:.0f} s; reports in {state / 'reports'}{END}")

    title("Weights read back from the chain (mechanism 0)")
    row: dict[int, float] = {}
    for _ in range(20):
        row = (await chain.weights(0)).get(uid_of[wallet_of("val1").hotkey.ss58_address], {})
        if row:
            break
        await asyncio.sleep(1)
    by_miner = {m: row.get(uid_of[wallet_of(m).hotkey.ss58_address], 0.0) for m in MINERS}
    for miner, weight in by_miner.items():
        colour = GREEN if weight else RED
        print(f"  {miner:<7} {colour}{weight:6.1%}{END} {'#' * round(weight * 100)}")
    ok = all(by_miner[m] > 0 for m in HONEST) and not any(by_miner[m] for m in ATTACKS)
    honest = sum(by_miner[m] for m in HONEST)
    print(f"\n{BOLD}{GREEN if ok else RED}{'PASS' if ok else 'FAIL'}{END} honest Smiths hold {honest:.1%} of mechanism 0 weight")
    return ok


async def offline(state: Path) -> bool:
    title("OFFLINE: mock chain (sandbox, Assay and drand are real)")
    chain = MockChain(genesis_time=time.time() - 12)
    wallets = {name: mock_wallet(name) for name in ["owner", "val1", *MINERS]}
    for wallet in wallets.values():
        await chain.ensure_registered(wallet)
    chain._block_s = 0  # every commit happens "now"
    chain._genesis = time.time()
    return await play(chain, wallets.__getitem__, state)


async def localnet(state: Path, netuid: int | None) -> bool:
    import localnet_setup

    from gymforge.chain.client import SubtensorChain

    if netuid is None:
        title("Creating a subnet on localnet: 2 mechanisms (75/25), collateral, channel burn")
        netuid = await localnet_setup.main(MINERS, ["val1"], commit_reveal=False)
    print(f"  netuid {netuid}")
    async with SubtensorChain("local", netuid) as chain:
        return await play(chain, localnet_setup.wallet, state)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--offline", action="store_true", help="mock chain instead of localnet")
    ap.add_argument("--netuid", type=int, help="reuse a subnet made by localnet_setup.py")
    ap.add_argument("--state", type=Path)
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format=f"  {DIM}%(message)s{END}", stream=sys.stdout)
    for noisy in ("httpx", "httpcore", "websockets", "gymforge.smith"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    state = a.state or Path(tempfile.mkdtemp(prefix="gymforge-demo-"))
    ok = asyncio.run(offline(state) if a.offline else localnet(state, a.netuid))
    sys.exit(0 if ok else 1)
