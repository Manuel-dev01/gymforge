"""End-to-end demo: Smiths submit EPs, a validator assays and pays them, a Breaker breaks one.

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
from gymforge.neurons.breaker_miner import hunt  # noqa: E402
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
    "adv3": ("adversaries/renamed_copy", "smith2's EP with everything renamed"),
    "adv4": ("adversaries/anagram_checker", "accepts any reordering of the right digits"),
}
BREAKER = "breaker1"
SMITHS = [*HONEST, *ATTACKS]
MINERS = [*SMITHS, BREAKER]
SEED_DELAY_S = 6  # 660 s on testnet; shortened so the demo fits in a clip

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


def show(validator: Validator, miner_of: dict[str, str], only: str = "") -> None:
    for rec in sorted(validator.records.values(), key=lambda r: r.commit_block):
        if only and rec.status != only:
            continue
        colour = GREEN if rec.status == "accepted" else RED
        detail = ", ".join(rec.reasons[:3]) + (f" (+{len(rec.reasons) - 3} more)" if len(rec.reasons) > 3 else "")
        if rec.status == "accepted":
            detail = f"score {rec.q:.2f}"
        print(f"  {miner_of[rec.hotkey]:<9}{rec.name:<22}{colour}{rec.status:<9}{END} {detail}")


async def assess_and_pay(validator: Validator) -> None:
    for _ in range(3):  # an infrastructure hiccup leaves an item pending, not rejected
        await validator.step(set_weights=False)
        if all(r.status != "pending" for r in [*validator.records.values(), *validator.breaks.values()]):
            break
    while True:
        try:
            await validator.step()
            return
        except NoValidatorPermit as exc:
            print(f"  {DIM}waiting: {exc}{END}")
            await asyncio.sleep(3)


async def play(chain, wallet_of, state: Path) -> bool:
    cfg = copy.deepcopy(load_config())
    cfg["seeds"]["delay_s"] = SEED_DELAY_S
    cfg["config_version"] += "+demo"
    runner = get_runner()
    fetch = functools.partial(fetch_package, allow_local=True)
    miner_of = {wallet_of(m).hotkey.ss58_address: m for m in MINERS}
    server, base_url = serve(state / "public")
    publisher = DirPublisher(state / "public", base_url)
    try:
        title("Smiths commit a hash on chain, then reveal the package")
        for miner in SMITHS:
            path = ROOT / (f"envs/{HONEST[miner]}" if miner in HONEST else ATTACKS[miner][0])
            reveal = await submit(chain, wallet_of(miner), path, publisher)
            note = "" if miner in HONEST else f"  {RED}<- attack: {ATTACKS[miner][1]}{END}"
            print(f"  {miner:<9}block {reveal.commit_block:<6} {reveal.ep_hash[:16]}  {path.name}{note}")

        title("Validator: seeds from drand, then soundness and novelty tests in Docker")
        validator = Validator(chain, wallet_of("val1"), runner, state, cfg=cfg, fetch=fetch)
        started = time.time()
        await assess_and_pay(validator)
        show(validator, miner_of)
        print(f"  {DIM}{len(validator.records)} EPs in {time.time() - started:.0f} s; reports in {state / 'reports'}{END}")

        title("Breaker: attack every accepted EP, then claim the break on mechanism 1")
        claims = await hunt(chain, wallet_of(BREAKER), ROOT / "attacks", publisher, runner, cfg, fetch, 0,
                            rounds=1, pool=state / "validator_state.json")
        for claim in claims:
            print(f"  {BREAKER} claims a {claim.claim_type} break of {validator.records[claim.ep_hash].name}")
        await assess_and_pay(validator)
        for rec in validator.breaks.values():
            print(f"  validator: {rec.status}, works on {rec.pass_rate:.0%} of fresh tasks ({', '.join(rec.reasons)})")
        show(validator, miner_of, only="broken")
    finally:
        server.shutdown()

    title("Weights read back from the chain")
    me = wallet_of("val1").hotkey.ss58_address
    uid_of = {n.hotkey: n.uid for n in await chain.neurons()}
    owner = await chain.owner_uid()
    rows: list[dict[int, float]] = []
    for mechid, name in ((0, "Smiths, 75% of miner emission"), (1, "Breakers, 25%")):
        for _ in range(20):
            row = (await chain.weights(mechid)).get(uid_of[me], {})
            if row:
                break
            await asyncio.sleep(1)
        rows.append(row)
        print(f"  mechanism {mechid} ({name})")
        lines = {m: row.get(uid_of[wallet_of(m).hotkey.ss58_address], 0.0) for m in (SMITHS if mechid == 0 else [BREAKER])}
        for label, weight in {**lines, "burned": row.get(owner, 0.0)}.items():
            colour = DIM if label == "burned" else GREEN if weight else RED
            print(f"    {label:<9}{colour}{weight:6.1%}{END} {'#' * round(weight * 100)}")
    got = lambda mechid, m: rows[mechid].get(uid_of[wallet_of(m).hotkey.ss58_address], 0.0)  # noqa: E731
    ok = all(got(0, m) > 0 for m in HONEST) and not any(got(0, m) for m in ATTACKS) and got(1, BREAKER) > 0
    print(f"\n{BOLD}{GREEN if ok else RED}{'PASS' if ok else 'FAIL'}{END} "
          f"5 honest Smiths and the Breaker are paid; {len(ATTACKS)} attackers get {sum(got(0, m) for m in ATTACKS):.0%}")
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
