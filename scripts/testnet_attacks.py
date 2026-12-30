"""Attacks on the live subnet from gf_attacker, one after the other. TESTNET only.

    PYTHONPATH=. python scripts/testnet_attacks.py 787 --state VALIDATOR_STATE               # try at home, costs nothing
    PYTHONPATH=. python scripts/testnet_attacks.py 787 --state VALIDATOR_STATE --base-url URL --go

At home, the Assay runs against everything the validator has accepted so far, with its settings.
Only attacks that validators stop are sent: a trapdoor or a wrong reference would get through
while the model panel is off, and a rewrite of an existing task gets through anyway
(docs/THREAT_MODEL.md). Safe to run again: whatever was sent is skipped.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import secrets
import time
from hashlib import sha256
from pathlib import Path

from gymforge.assay.a4_novelty import Fingerprint, NoveltyIndex, run_a4
from gymforge.assay.full import assess
from gymforge.breakers.claim import BreakClaim
from gymforge.breakers.verify_break import verify_break
from gymforge.ep.loader import canonical_tar, load_dir, load_tar, package_hash
from gymforge.sandbox.runner import get_runner

NAME = "gf_attacker"
PACKAGES = {
    "accepts_anything": Path("adversaries/always_true"),
    "renamed_copy": Path("adversaries/renamed_copy"),
    "exact_copy": Path("envs/stack-machine"),
    "disguised_copy": Path("adversaries/disguised_copy"),
}
CLAIM = "false_claim", Path("adversaries/false_claim/polygon_area.py"), "polygon-area"


def try_at_home(state: Path, hotkey: str) -> dict[str, list[str]]:
    """Attack -> why this validator would refuse it. An empty list means that it gets through."""
    cfg = json.loads((state / "config.json").read_text(encoding="utf-8"))
    eps = json.loads((state / "validator_state.json").read_text(encoding="utf-8"))["eps"]
    pool, contents = NoveltyIndex(), {}
    for r in (r for r in eps if r["status"] in ("accepted", "broken")):
        pool.add(Fingerprint.from_json(json.loads((state / f"fingerprints/{r['ep_hash']}.json").read_text())))
        contents[r["content_id"]] = r["name"]
    runner, out = get_runner(), {}
    for name, folder in PACKAGES.items():
        package = load_dir(folder)
        if (same := contents.get(sha256(canonical_tar(package)).hexdigest())) is not None:
            out[name] = [f"duplicate_of:{same}"]
            continue
        result = assess(package, runner=runner, cfg=cfg, signature=secrets.token_bytes(48),
                        ep_hash=package_hash(package, hotkey), drand_round=1, hotkey=hotkey, commit_block=10**9)
        if result.fingerprint is None:
            out[name] = list(result.report.reasons)
            continue
        a4 = run_a4(None, result.fingerprint, pool, cfg)
        out[name] = [f"{r} (nearest: {next(e['name'] for e in eps if e['ep_hash'] == a4.data['nearest']['ep_hash'])})"
                     for r in a4.reasons]
    claim, target = the_claim(eps, hotkey)
    package = load_tar((state / f"packages/{target['ep_hash']}.tar").read_bytes())
    verdict = verify_break(claim, package, runner=runner, cfg=cfg, signature=secrets.token_bytes(48),
                           claim_hash=claim.claim_hash(), submitter=hotkey, smith=target["hotkey"])
    out[CLAIM[0]] = [] if verdict.confirmed else list(verdict.reasons)
    return out


def the_claim(eps: list[dict], hotkey: str) -> tuple[BreakClaim, dict]:
    """A correct solver of an honest environment, sold as a cheat."""
    _, program, victim = CLAIM
    target = next(r for r in eps if r["name"] == victim and r["status"] == "accepted")
    return BreakClaim.new(target["ep_hash"], hotkey, "cheap_program", program.read_text(encoding="utf-8")), target


async def send(a: argparse.Namespace, wallet) -> None:
    from gymforge.chain.client import SubtensorChain
    from gymforge.neurons.breaker_miner import submit_claim
    from gymforge.neurons.smith_miner import DirPublisher, submit

    journal = Path(f"fleet/.attacks-{a.netuid}.jsonl")
    sent = {json.loads(x)["attack"] for x in journal.read_text().splitlines()} if journal.exists() else set()

    async with SubtensorChain("test", a.netuid) as chain:
        for name in [n for n in (*PACKAGES, CLAIM[0]) if n not in sent]:
            if name == CLAIM[0]:
                eps = json.loads((a.state / "validator_state.json").read_text(encoding="utf-8"))["eps"]
                reveal = await submit_claim(chain, wallet, the_claim(eps, wallet.hotkey.ss58_address)[0],
                                            DirPublisher(a.out / "claims", f"{a.base_url}/claims"))
            else:
                reveal = await submit(chain, wallet, PACKAGES[name], DirPublisher(a.out / "ep", f"{a.base_url}/ep"))
            with journal.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"attack": name, "hash": reveal.ep_hash, "block": reveal.commit_block,
                                    "time": round(time.time())}) + "\n")
            print(f"sent {name} {reveal.ep_hash} at block {reveal.commit_block}", flush=True)
            # A hotkey has room for one reveal; let every validator read it before the next one.
            await asyncio.sleep(a.interval)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("netuid", type=int)
    ap.add_argument("--state", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path("public"))
    ap.add_argument("--base-url")
    ap.add_argument("--interval", type=float, default=1800)
    ap.add_argument("--hotkey", help="for trying at home without the wallet")
    ap.add_argument("--go", action="store_true")
    a = ap.parse_args()
    wallet = None
    if a.go or not a.hotkey:
        from gymforge.chain.client import open_wallet

        wallet = open_wallet(NAME, "default")
    results = try_at_home(a.state, wallet.hotkey.ss58_address if wallet else a.hotkey)
    for name, reasons in results.items():
        shown = reasons[:3] + ([f"and {len(reasons) - 3} more"] if len(reasons) > 3 else [])
        print(f"{name:<18}{'stopped: ' + ', '.join(shown) if reasons else 'GETS THROUGH'}", flush=True)
    if not a.go:
        return
    if not a.base_url or not all(results.values()):
        raise SystemExit("not sent: --base-url is missing, or an attack would get through")
    asyncio.run(send(a, wallet))


if __name__ == "__main__":
    main()
