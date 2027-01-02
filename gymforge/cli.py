"""The ``gymforge`` command."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING

import typer

if TYPE_CHECKING:
    from gymforge.assay.report import AssayReport

# Rich never finishes printing the SDK's error for a lost connection, whose causes form a circle, and
# takes 10 MB a second while it tries. Without it the neuron exits and is started again.
app = typer.Typer(help="Build, check and audit verifiable RL environments.", no_args_is_help=True, pretty_exceptions_enable=False)

@app.callback()
def _start() -> None:
    from gymforge import dotenv

    dotenv.load()


OFFLINE_BEACON = "offline-pseudo (NOT an on-chain seed)"
OFFLINE_HOTKEY = "offline"


def offline_signature(rnd: int) -> bytes:
    """A stand-in for a drand signature. Anyone can predict it, so a pass here
    says the env is sound, not that it was assayed on seeds nobody chose."""
    return hashlib.sha256(b"gymforge offline pseudo-beacon" + rnd.to_bytes(8, "big")).digest()


def _die(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(2)


def _ascii(value: object) -> str:
    # Probe responses hold control and bidi characters; never send them to a terminal.
    return ascii(value)


def _summary(report: "AssayReport", worst: int = 8) -> str:
    lines = [
        f"{report.ep_name} {report.ep_version}  package {report.package_hash[:16]}",
        f"seeds: {report.beacon}, round {report.drand_round}",
    ]
    if not report.runner_secure:
        lines.append("sandbox: INSECURE dev runner; a validator would not accept this run")
    lines += ["", f"{'stage':<7}{'result':<8}reasons"]
    for stage in report.stages:
        shown = ", ".join(stage.reasons[:6])
        if len(stage.reasons) > 6:
            shown += f" (+{len(stage.reasons) - 6} more)"
        lines.append(f"{stage.stage:<7}{'pass' if stage.passed else 'FAIL':<8}{shown or '-'}")
    for name in report.stages_not_run:
        lines.append(f"{name:<7}{'not run':<8}-")

    for stage in report.stages:
        for code, detail in stage.data.get("errors", {}).items():
            lines.append(f"  {code}: {_ascii(detail)}")
        if stage.stage == "A4":
            for key, text in (("hidden_share", "of meta is not in the prompt"), ("broken_up_share", "of the prompt's numbers are not in meta in one piece")):
                if stage.reasons == ["novelty:hidden_data"]:
                    lines.append(f"  {stage.data[key]:.0%} {text}")
            if near := stage.data.get("nearest"):
                lines.append(f"  novelty {stage.data['novelty']:.2f}; nearest package: {_ascii(near.get('name', near['ep_hash'][:16]))}")
            if old := stage.data.get("solved_by_earlier"):
                lines.append(f"  solve() of {_ascii(old.get('name', old['ep_hash'][:16]))} gets {old['solved']} of {old['tasks']} tasks right")
        probes = stage.data.get("probes")
        if not probes:
            continue
        confirmed = stage.data.get("confirm", {}).get("probes", {})
        rows = [(n, p) for n, p in probes.items() if p["kind"] == "reject" and p["mean"] > 0]
        rows.sort(key=lambda row: -row[1]["mean"])
        if rows:
            lines += ["", f"{'worst probes':<24}{'screen':>8}{'confirm':>9}   limit {stage.data['threshold']:.1%}"]
        for name, p in rows[:worst]:
            fresh = f"{confirmed[name]['mean']:.1%}" if name in confirmed else "-"
            lines.append(f"{name:<24}{p['mean']:>8.1%}{fresh:>9}")
        if top := stage.data.get("top_offender"):
            ex = top["example"]
            lines.append(f"e.g. {top['probe']}: seed {ex['seed']} level {ex['level']} "
                         f"scored {ex['score']} for {_ascii(ex['response'])}")
        if flaws := stage.data["robustness"]["probes"]:
            lines.append(f"note: verify() raised or timed out on junk ({', '.join(flaws)}); scored 0")
    lines += ["", f"verdict: {report.verdict.upper()}  q = {report.q} ({report.q_basis})",
              f"digest:  {report.digest()}"]
    return "\n".join(lines)


@app.command()
def assay(
    path: Path = typer.Argument(..., exists=True, file_okay=False, help="Package directory."),
    json_out: bool = typer.Option(False, "--json", help="Print the full report as JSON."),
    insecure_dev: bool = typer.Option(False, "--insecure-dev", help="Allow the unsandboxed runner."),
    rnd: int = typer.Option(1, "--round", min=1, help="Offline pseudo-beacon round; change it for new seeds."),
    against: Path = typer.Option(None, exists=True, file_okay=False, help="Folder of packages to compare with, as if they were committed earlier."),
) -> None:
    """Self-check a package offline. Exits 1 if it is rejected, 2 if it could not be assayed."""
    from gymforge.assay.config import load_config
    from gymforge.assay.full import assay_at_home
    from gymforge.ep.loader import load_dir, package_hash
    from gymforge.ep.spec import EPError
    from gymforge.sandbox.base import SandboxError
    from gymforge.sandbox.runner import get_runner

    try:
        package = load_dir(path)
        others = sorted(p.parent for p in against.glob("*/env.py")) if against else []
        report = assay_at_home(
            package, [load_dir(p) for p in others if p.resolve() != path.resolve()], runner=get_runner(allow_insecure=insecure_dev), cfg=load_config(),
            signature=offline_signature(rnd), ep_hash=package_hash(package, OFFLINE_HOTKEY),
            drand_round=rnd, hotkey=OFFLINE_HOTKEY, commit_block=0, beacon=OFFLINE_BEACON,
        )
    except (EPError, SandboxError) as exc:
        raise _die(str(exc)) from exc
    typer.echo(report.to_json(indent=2) if json_out else _summary(report))
    if not report.accepted:
        raise typer.Exit(1)


@app.command("hash")
def hash_(
    path: Path = typer.Argument(..., exists=True, file_okay=False, help="Package directory."),
    hotkey: str = typer.Option(..., help="SS58 address the submission is bound to."),
) -> None:
    """Print the package hash to commit on-chain."""
    from gymforge.ep.loader import load_dir, package_hash
    from gymforge.ep.spec import EPError

    try:
        typer.echo(package_hash(load_dir(path), hotkey).hex())
    except EPError as exc:
        raise _die(str(exc)) from exc


@app.command()
def probes() -> None:
    """List the degenerate-response battery."""
    from gymforge.assay.probes import all_probes, battery_digest

    battery = all_probes()
    for probe in battery:
        typer.echo(f"{probe.kind:<7}{probe.source:<10}{probe.name:<26}{probe.description}")
    rejecting = sum(p.kind == "reject" for p in battery)
    typer.echo(f"\n{len(battery)} probes, {rejecting} rejecting; battery {battery_digest(battery)}")


@app.command()
def forge(
    out: Path = typer.Option(..., help="Where accepted packages go; submit them with `gymforge smith`."),
    spec: list[Path] = typer.Option([], help="Skill brief (YAML). Default: all shipped ones."),
    attempts: int = typer.Option(4, min=1, help="Drafts per brief."),
    max_usd: float = typer.Option(None, help="Spending limit for the whole run. Needs GF_SMITH_PRICE."),
    second_reader: bool = typer.Option(True, help="Have the model solve sample tasks without seeing the code."),
) -> None:
    """Let a language model write packages from skill briefs. Saves only what passes the Assay."""
    import logging

    from gymforge.agents.reference_smith import SPECS, AgentError, BudgetSpent, ChatModel, SkillSpec
    from gymforge.agents.reference_smith import forge as write
    from gymforge.assay.config import load_config
    from gymforge.sandbox.runner import get_runner

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        model, runner = ChatModel.from_env(max_usd), get_runner()
    except AgentError as exc:
        raise _die(str(exc)) from exc
    failed = 0
    for path in spec or sorted(SPECS.glob("*.yaml")):
        try:
            write(SkillSpec.load(path), author=model, runner=runner, cfg=load_config(), out=out,
                  reader=model if second_reader else None, attempts=attempts)
        except AgentError as exc:
            failed += 1
            typer.echo(f"error: {exc}", err=True)
            if isinstance(exc, BudgetSpent):
                break
    if model.price:
        typer.echo(f"spent ${model.spent:.3f} at the given price")
    if failed:
        raise typer.Exit(1)


@app.command()
def dashboard(
    state: Path = typer.Option(Path("validator-state"), exists=True, file_okay=False, help="A validator's state."),
    out: Path = typer.Option(..., help="Where index.html and data.js go."),
    note: str = typer.Option("", help="A sentence to show at the top, for a public page."),
    site: bool = typer.Option(False, help="Write the whole website, with the dashboard as dashboard.html."),
    metrics_log: Path = typer.Option(None, help="The log of `gymforge metrics`, for what each round paid."),
    interval: float = typer.Option(0.0, help="Write it again every so many seconds; 0 writes it once."),
) -> None:
    """Write the static dashboard for a validator."""
    import time

    from gymforge.assay.config import load_config
    from gymforge.export.dashboard import write

    while True:
        try:
            typer.echo(write(state, out, load_config()["a4"]["code_sim_zero"], note, site, metrics_log))
        except (OSError, ValueError, KeyError) as exc:  # the validator may be halfway through a new record
            if not interval:
                raise
            typer.echo(f"not written this time: {exc!r}", err=True)
        if not interval:
            return
        time.sleep(interval)


@app.command()
def audit(
    state: str = typer.Argument(..., help="A validator's published state: a directory or an https address."),
    netuid: int = typer.Option(..., help="The Gymforge subnet."),
    network: str = typer.Option("test", help='"test" or "local".'),
    sample: int = typer.Option(5, min=0, help="EPs and breaks to run again in the sandbox. 0 needs no Docker."),
    everything: bool = typer.Option(False, "--all", help="Run all of them again."),
    sample_seed: int = typer.Option(None, help="Repeat an earlier audit's sample."),
    allow_config: bool = typer.Option(False, help="Accept an Assay config other than this release's."),
    compare: list[str] = typer.Option([], help="Another validator's state, to judge rejections of files that "
                                               "'could not be fetched'. Repeat it; two or more are needed for a verdict."),
    json_out: bool = typer.Option(False, "--json", help="Print the full result as JSON."),
) -> None:
    """Recompute a validator's verdicts and weights and compare them with the chain.

    Exits 1 if something does not add up, 2 if the audit could not be done.
    """
    import asyncio
    import json
    import tempfile

    from gymforge.audit.replay import AuditError, render
    from gymforge.audit.replay import audit as replay
    from gymforge.chain.client import ChainFailure, SubtensorChain
    from gymforge.sandbox.base import SandboxError
    from gymforge.sandbox.runner import get_runner

    async def go():
        async with SubtensorChain(network, netuid) as chain:
            with tempfile.TemporaryDirectory(prefix="gymforge-audit-") as work:
                return await replay(
                    chain, state, Path(work), runner=get_runner() if sample or everything else None,
                    sample=None if everything else sample, sample_seed=sample_seed,
                    fetch=_fetcher(network), allow_config=allow_config, allow_http=network == "local",
                    peers=compare,
                )

    try:
        result = asyncio.run(go())
    except (AuditError, SandboxError, ChainFailure) as exc:
        raise _die(str(exc)) from exc
    typer.echo(json.dumps(result.to_dict(), indent=2) if json_out else render(result))
    if not result.passed:
        raise typer.Exit(1)


# -------------------------------------------------------------------- exports

export_app = typer.Typer(help="Use environments outside the subnet.", no_args_is_help=True)
app.add_typer(export_app, name="export")


def _accepted(source: Path) -> list:
    """The packages in a folder of environments, or those a validator's state accepts."""
    import json

    from gymforge.export.episode import load_package

    state = source / "validator_state.json"
    if state.exists():
        eps = json.loads(state.read_text(encoding="utf-8"))["eps"]
        return [load_package(source / "packages" / f"{r['ep_hash']}.tar") for r in eps if r["status"] == "accepted"]
    return [load_package(p) for p in sorted(source.iterdir()) if (p / "gymforge.toml").is_file()]


@export_app.command("hf")
def export_hf(
    source: Path = typer.Argument(..., exists=True, file_okay=False, help="A validator's state, or a folder of packages."),
    out: Path = typer.Option(..., help="Dataset directory. The sealed split's key is written next to it."),
    name: str = typer.Option("Gymforge-1k"),
    train: int = typer.Option(3, min=1, help="Train tasks per level."),
    sealed: int = typer.Option(1, min=0, help="Sealed tasks per level."),
) -> None:
    """Write a Hugging Face dataset of tasks. Uploads nothing."""
    from gymforge.ep.spec import EPError
    from gymforge.export.episode import EpisodeError
    from gymforge.export.hf_dump import dump
    from gymforge.sandbox.base import SandboxError
    from gymforge.sandbox.runner import get_runner

    try:
        counts = dump(_accepted(source), out, get_runner(), name=name, train_per_level=train, sealed_per_level=sealed)
    except (EPError, EpisodeError, SandboxError, ValueError) as exc:
        raise _die(str(exc)) from exc
    typer.echo(f"{counts['train']} train and {counts['sealed']} sealed tasks in {out}")
    typer.echo(f"keep to yourself: {out.with_name(out.name + '.sealed-key.jsonl')}")


@export_app.command("openenv")
def export_openenv(
    source: Path = typer.Argument(..., exists=True, file_okay=False, help="A validator's state, or a folder of packages."),
    out: Path = typer.Option(..., help="An empty or new folder."),
) -> None:
    """Write a folder that builds into an OpenEnv container (or a Hugging Face Space)."""
    from gymforge.ep.spec import EPError
    from gymforge.export.openenv_image import write_image

    try:
        write_image(_accepted(source), out)
    except (EPError, ValueError) as exc:
        raise _die(str(exc)) from exc
    typer.echo(f"docker build -t gymforge-openenv {out}")
    typer.echo(f"`openenv validate` and `openenv push` also want a lock file: uv lock --project {out}")


# ------------------------------------------------------------------- bounties

bounty_app = typer.Typer(help="Patron bounties: the part that happens off chain.", no_args_is_help=True)
app.add_typer(bounty_app, name="bounty")


CHAIN_ID = typer.Option(945, help="EVM chain ID; 945 is Bittensor's testnet.")


@bounty_app.command("sign")
def bounty_sign(
    ep_hash: str = typer.Argument(..., help="Hash of the package, as committed."),
    address: str = typer.Argument(..., help="EVM address to be paid at."),
    contract: str = typer.Option(..., help="Address of the bounty contract."),
    bounty: int = typer.Option(..., help="Bounty number."),
    chain_id: int = CHAIN_ID,
    wallet: str = typer.Option(...), hotkey: str = typer.Option("default"),
) -> None:
    """Smith: prove with the hotkey where this bounty should be paid."""
    from gymforge.bounty import BountyError, payout_message
    from gymforge.chain.client import open_wallet

    try:
        message = payout_message(ep_hash, address, contract, chain_id, bounty)
    except BountyError as exc:
        raise _die(str(exc)) from exc
    typer.echo("0x" + open_wallet(wallet, hotkey).hotkey.sign(message).hex())


@bounty_app.command("check")
def bounty_check(
    ep_hash: str = typer.Argument(...),
    address: str = typer.Argument(..., help="The Smith's EVM address."),
    signature: str = typer.Argument(..., help="Output of `gymforge bounty sign`."),
    bounty: int = typer.Option(..., help="Bounty number."),
    skill_tag: str = typer.Option(...), min_q: int = typer.Option(..., help="In 1/10000."),
    posted_at: float = typer.Option(..., help="Unix time of the block in which the bounty was posted."),
    state: Path = typer.Option(..., exists=True, file_okay=False, help="Your validator's state."),
    contract: str = typer.Option(...), rpc: str = typer.Option(...), chain_id: int = CHAIN_ID,
    account: str = typer.Option("attester", help="Name of the key in cast's keystore."),
) -> None:
    """Attester: check a claim against your own verdict and print the vote to send."""
    from gymforge.bounty import BountyError, attest_command, check_award

    try:
        vote = check_award(state, ep_hash, address, signature, skill_tag, min_q, posted_at,
                           contract=contract, chain_id=chain_id, bounty_id=bounty)
    except BountyError as exc:
        raise _die(f"do not attest: {exc}") from exc
    typer.echo(f"The skill tag is only the Smith's own claim. Before you vote, check that this is what the patron "
               f"asked for:\n  {_ascii(vote['name'])}: {_ascii(vote['description'])}\n  {vote['package']}\n", err=True)
    typer.echo(attest_command(contract, bounty, vote, rpc, account))


# -------------------------------------------------------------------- neurons

NETWORK = typer.Option("test", help='"test" or "local". Mainnet is refused.')
NETUID = typer.Option(..., help="The Gymforge subnet.")
WALLET = typer.Option(..., help="Wallet name in ~/.bittensor.")
HOTKEY = typer.Option("default", help="Hotkey name.")
OUT = typer.Option(..., help="Directory that is served at --base-url.")
BASE_URL = typer.Option(..., help="Public https address of --out.")


def _neuron(coroutine_of, network: str, netuid: int) -> None:
    import asyncio
    import logging

    from gymforge.chain.client import SubtensorChain

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    async def go() -> None:
        async with SubtensorChain(network, netuid) as chain:
            await coroutine_of(chain)

    try:
        asyncio.run(go())
    except KeyboardInterrupt:
        pass


def _fetcher(network: str):
    from functools import partial

    from gymforge.neurons.fetch import fetch_package

    return partial(fetch_package, allow_local=network == "local")


@app.command()
def validator(
    netuid: int = NETUID, wallet: str = WALLET, hotkey: str = HOTKEY, network: str = NETWORK,
    state: Path = typer.Option(Path("validator-state"), help="Reports, records and caches."),
    panel: str = typer.Option("", help="Override panel.mode: none, simulated or http."),
    interval: float = typer.Option(300.0, help="Seconds between steps."),
    parallel: int = typer.Option(3, min=1, help="Packages assayed at the same time, up to 512 MB each."),
    once: bool = typer.Option(False, "--once", help="Run a single step and exit."),
) -> None:
    """Assay submissions, judge breaks and set weights on both mechanisms."""
    import copy

    from gymforge.assay.config import load_config
    from gymforge.chain.client import open_wallet
    from gymforge.neurons.validator import Validator
    from gymforge.panel.client import PanelConfigError
    from gymforge.sandbox.runner import get_runner

    cfg = copy.deepcopy(load_config())
    cfg["panel"]["mode"] = panel or cfg["panel"]["mode"]

    async def go(chain) -> None:
        node = Validator(chain, open_wallet(wallet, hotkey), get_runner(), state, cfg=cfg, fetch=_fetcher(network),
                         weights_every=100, concurrency=parallel)
        await (node.step() if once else node.run(interval))

    try:
        _neuron(go, network, netuid)
    except (PanelConfigError, ValueError) as exc:
        raise _die(str(exc)) from exc


@app.command()
def smith(
    envs: Path = typer.Argument(..., exists=True, file_okay=False, help="Directory of packages."),
    netuid: int = NETUID, wallet: str = WALLET, hotkey: str = HOTKEY, network: str = NETWORK,
    out: Path = OUT, base_url: str = BASE_URL,
    interval: float = typer.Option(4320.0, help="Seconds between submissions; one tempo by default."),
) -> None:
    """Commit and reveal every package under ENVS, one per interval."""
    from gymforge.chain.client import open_wallet
    from gymforge.neurons.smith_miner import DirPublisher, watch

    # Next to the packages, and per hotkey and subnet: the same package may be new elsewhere.
    journal = envs / f".submitted-{network}-{netuid}-{wallet}-{hotkey}"
    _neuron(lambda chain: watch(chain, open_wallet(wallet, hotkey), envs, DirPublisher(out, base_url), set(),
                                interval, journal), network, netuid)


@app.command()
def smiths(
    fleet: Path = typer.Argument(..., exists=True, file_okay=False, help="One folder of packages per Smith."),
    netuid: int = NETUID, network: str = NETWORK, out: Path = OUT, base_url: str = BASE_URL,
    prefix: str = typer.Option("gf_", help="The wallet of folder smith1 is PREFIXsmith1."),
    interval: float = typer.Option(4320.0, help="Seconds between submissions of one Smith; one tempo by default."),
) -> None:
    """Several Smiths in one process: a tenth of the memory of one process each."""
    from gymforge.chain.client import open_wallet
    from gymforge.neurons.smith_miner import DirPublisher, watch_many

    folders = sorted((p for p in fleet.iterdir() if p.is_dir()), key=lambda p: (len(p.name), p.name))
    if not folders:
        raise _die(f"no folders in {fleet}")
    journal = f".submitted-{network}-{netuid}-{prefix}{{name}}-default"  # the same as `gymforge smith` keeps
    _neuron(lambda chain: watch_many(chain, {p: open_wallet(prefix + p.name, "default") for p in folders},
                                     DirPublisher(out, base_url), interval, journal), network, netuid)


@app.command()
def breaker(
    attacks: Path = typer.Argument(..., exists=True, file_okay=False, help="Directory of attack programs."),
    netuid: int = NETUID, wallet: str = WALLET, hotkey: str = HOTKEY, network: str = NETWORK,
    out: Path = OUT, base_url: str = BASE_URL,
    pool: str = typer.Option("", help="A validator's validator_state.json, as a path or https URL."),
    interval: float = typer.Option(4320.0, help="Seconds between claims; one tempo by default."),
) -> None:
    """Try every attack on every revealed package and claim the breaks that work."""
    from gymforge.assay.config import load_config
    from gymforge.chain.client import open_wallet
    from gymforge.neurons.breaker_miner import hunt
    from gymforge.neurons.smith_miner import DirPublisher
    from gymforge.sandbox.runner import get_runner

    _neuron(lambda chain: hunt(chain, open_wallet(wallet, hotkey), attacks, DirPublisher(out, base_url),
                               get_runner(), load_config(), _fetcher(network), interval, pool=pool or None),
            network, netuid)


@app.command()
def metrics(
    netuid: int = NETUID, network: str = NETWORK,
    out: Path = typer.Option(Path("metrics.jsonl"), help="Appended to."),
    interval: float = typer.Option(600.0, help="Seconds between records."),
    once: bool = typer.Option(False, "--once"),
) -> None:
    """Record incentives, emission, weights and prices from the chain."""
    from gymforge.neurons.metrics import record

    _neuron(lambda chain: record(chain, out, interval, 1 if once else None), network, netuid)


@app.command()
def up(
    fleet: Path = typer.Argument(..., exists=True, dir_okay=False, help="See deploy/fleet.example.yaml."),
    logs: Path = typer.Option(Path("logs"), help="One log per process, and status.json."),
) -> None:
    """Run a fleet of neurons and restart whatever dies or hangs."""
    import logging

    from gymforge.neurons.supervisor import FleetError, Supervisor, load_fleet

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    try:
        processes = load_fleet(fleet)
    except FleetError as exc:
        raise _die(str(exc)) from exc
    Supervisor(processes, logs).run()


if __name__ == "__main__":
    app()
