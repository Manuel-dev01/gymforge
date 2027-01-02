# Gymforge

**A Bittensor subnet that produces verified reinforcement-learning environments for LLMs.**

*Miners build the gyms. Breakers try to cheat them. Only what survives gets paid.*

> Hackathon build, 2026 Bittensor Global Hackathon, Track 1. Everything here was written during the hackathon. **Testnet NetUID: 787**, registered on 25 December 2026 at block 8741403. Three validators, ten miners and a Breaker joined on 29 December, all run by our team. In the first round all three validators gave the same nine packages the same scores, rejected a tenth that was revealed too late, and the nine miners were paid at block 8767616. [Watch it live](https://gymforge.boxd.sh). Everything measured below comes from local chains and simulations unless it says otherwise.

## The problem

Labs train LLMs with reinforcement learning, and that needs environments: a task generator plus a checker that decides whether an answer earned the reward. Good ones are scarce, and many can be cheated. If a checker accepts an empty string or a list of guesses, the model learns the cheat instead of the skill.

## The idea

- **Smiths** (75% of miner emission) submit *Environment Packages*: `generate`, `verify` and `solve` in one Python file.
- **Validators** put every package through the **Assay**, a series of automatic tests. Test seeds come from public randomness published after the package is committed, so nobody can tune to them.
- **Breakers** (25%) earn by proving that an accepted environment can be cheated. The broken environment stops earning, and its share is burned.

| Stage | Question | Status |
|---|---|---|
| A0 Conformance | Is it well-formed, safe and deterministic? | Live in the validator |
| A1 Soundness | Does the reference answer pass, and do 40+ kinds of junk answer fail? | Live in the validator |
| A2 Learnability | Does difficulty rise, within reach of real models? | In the validator, off by default. [Tried on five real models](docs/PANEL_FULL.md) |
| A3 Consensus | Do strong models agree on a different answer from the reference? | In the validator, off by default. [Tried on five real models](docs/PANEL_FULL.md) |
| A4 Novelty | Is it new, or a copy of an earlier package? | Live in the validator. Earlier solvers are tried on the new tasks. Known gap: a rewrite that stores its data in another way |
| Breakers | Can anyone cheat it? | Live in the validator, paid on mechanism 1 |

A2 and A3 need a panel of language models (`gymforge validator --panel http`). Until the panel is set up, reports state that these two stages did not run.

## Try it

You need Docker, Python 3.12 and [uv](https://docs.astral.sh/uv/). The demo with a real chain needs Linux or WSL2.

```bash
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -e ".[chain,envs,dev]"     # do not install bittensor-cli: btcli ships with bittensor 11

gymforge assay envs/arithmetic-chains     # an honest environment
gymforge assay adversaries/always_true    # a cheat: rejected, with the probes that caught it

scripts/cp2_demo.sh                       # full loop on a local subtensor
scripts/cp2_demo.sh --offline             # same loop with a mock chain
```

`cp2_demo.sh` creates a subnet with the settings planned for testnet. Five honest Smiths and four attackers submit packages, the validator assays them, a Breaker finds the hole that the Assay missed, and the script reads the resulting weights back from the chain. It takes about five minutes on a laptop, after the first run has pulled the images. From a real run:

```
  smith1   arithmetic-chains     accepted  score 1.00
  smith2   graph-shortest-path   accepted  score 0.94
  smith3   modular-arithmetic    accepted  score 0.97
  smith4   string-transform      accepted  score 0.94
  smith5   interval-scheduling   accepted  score 0.93
  adv1     discount-ledger       rejected  A1:probe:empty, A1:probe:space, A1:probe:newlines (+55 more)
  adv2     arithmetic-chains     rejected  duplicate_of:fa9c418d4b1dc7ee
  adv3     network-min-cost      rejected  A4:novelty:code_copy
  adv4     stock-ledger          accepted  score 0.95

  breaker1 claims a cheap_program break of stock-ledger
  validator: confirmed, works on 100% of fresh tasks (wrong_answer_accepted)
  adv4     stock-ledger          broken

PASS 5 honest Smiths and the Breaker are paid; 4 attackers get 0%
```

## How a submission works

```
Smith                          Chain (mechanism 0)                Validator
  | hash(package + hotkey) ----> channel 1  (burn price rises with spam)
  | upload package
  | hash, block, URL ----------> channel 2 ----------------------> fetch, check hash
  |                              drand, 11 min after commit ----> evaluation seeds
  |                                                                A0 to A4 in Docker
  |                              weights <------------------------ normalised score
```

- **Copying fails.** The hash includes the Smith's hotkey and goes on chain before the package is public, so an identical package committed later is rejected.
- **Nobody can peek.** The reveal must be on chain within 10 minutes of the commit. The random seeds for the test only appear after that.
- **Scores can be recomputed.** Each report records the package hash, drand round, seed ranges and config digest. The same inputs give the same report digest.
- **Submitted code is treated as hostile.** It passes a static check, then runs in a container with no network, a read-only filesystem, no capabilities and tight limits. `verify` runs in a separate process from `solve`.

## Breaking an environment

A Breaker submits a constant answer, or a program of at most 1 KB, that passes the checker without being right. Claims are committed before they are revealed, and judged on fresh random tasks.

- **Solving is not breaking.** A short program that computes the right answer earns nothing.
- **Breaking your own environment loses money.** Break pay is capped at half of what the environment would have earned, and that income is burned.
- **Patches are welcome.** The author can submit a fixed version. It must withstand the original attack, and earns 30% less.

## Under attack

`scripts/gauntlet.py` puts 30 honest environments and seven attackers on one subnet. `scripts/weight_copier.py` adds the eighth on a local subtensor.

| # | Attacker | Result | Stopped by |
|---|---|---|---|
| 1 | Checker that accepts anything | Stopped | A1: it paid 59 kinds of junk reply |
| 2 | Tasks nobody can solve without a secret | Stopped, **with the model panel on** | A2: strong models never pass |
| 3 | Reference solver that is often wrong | Stopped, **with the model panel on** | A3: the models agree on another answer |
| 4 | Renamed copy of an honest environment | Stopped | A4: same code structure |
| 5 | Same task, rewritten from scratch | Stopped **since config 0.6.0, if its data has a similar structure** | A4: the original's solver solves its tasks |
| 6 | Flood of 20 junk packages from 20 hotkeys | Stopped | A0, A1 and A4: all 20 rejected |
| 7 | Author who breaks their own environment | Stopped | Payout cap: 88% less income over 60 days |
| 8 | Validator that copies weights | Loses 24% when the miners change every two epochs | Commit-reveal: with it off, the copier loses nothing. Nor does it while weights stand still |

No honest environment was rejected. In the latest recording, honest miners received 98.5% of the emission paid out while under attack, and 96.4% in the worst epoch. Our target is 95%. In the two recordings before it, attacker 5 was accepted and paid, and the worst epochs had 94.1% and 95.2%. We built the new test with attacker 5 in view, and [another rewrite still gets past it](experiments/cross_solve).

What this does and doesn't show: the sandbox, the Assay and the random beacon are the real ones. The language models are simulated by [solver programs](tests/prompt_solvers.py) that read only the prompt. They aren't told which packages are dishonest, but they aren't language models. Attackers 1 to 7 ran on an in-memory chain.

## Documents

- [Mechanism](docs/MECHANISM.md): what is measured, who is paid, and the formulas
- [Threat model](docs/THREAT_MODEL.md): each attack, its defence, and the evidence
- [Economics](docs/ECONOMICS.md): prices, break-even points, and possible revenue
- [Architecture](docs/ARCHITECTURE.md): parts and data flow
- [Attacks on the testnet](docs/ATTACKS_TESTNET.md): six attacks on our own live subnet, and how to audit the verdicts
- Defences against copied and rewritten tasks: [trying the original's solver](experiments/cross_solve), which we use, and two that failed: [text embeddings](experiments/semantic_novelty) and [asking a language model](experiments/llm_novelty)
- [A bounty on the testnet](docs/BOUNTY_TESTNET.md): one bounty from posting to payout, with every transaction
- [The panel on real models](docs/PANEL_FULL.md): five models on three environments. Before that, a [first check](docs/PANEL_TRIAL.md) with two models on six

## Run a neuron

```bash
gymforge validator --netuid N --wallet W --state DIR
gymforge smith envs/ --netuid N --wallet W --out DIR --base-url https://...
gymforge breaker attacks/ --netuid N --wallet W --out DIR --base-url https://... --pool validator_state.json
```

These default to the Bittensor testnet; add `--network local` for a localnet. Mainnet is refused.

`gymforge up fleet.yaml` runs a whole fleet on one machine and restarts what crashes or hangs, and `gymforge metrics` records incentives, weights and prices from the chain. See the [runbook](deploy/RUNBOOK.md).

## Audit a validator

Validators publish everything they base a decision on. Anyone can recompute it:

```bash
gymforge audit https://.../validators/val1 --netuid N            # 5 random packages re-run in the sandbox
gymforge audit https://.../validators/val1 --netuid N --all      # everything
gymforge audit https://.../validators/val1 --netuid N --sample 0 # no Docker needed
```

The audit checks each commitment on chain, each random seed against several drand relays, and each package against its hash. It decides novelty again for every package, settles the weights again, and compares them with the row on chain. It also reports submissions and re-tests that the validator left out. An invented Assay result is caught only if its package is in the random sample, which the validator can't predict.

It can't show that a language model really gave the answers a validator published. Whether a download link worked at the time can only be judged by comparing validators: add `--compare URL` for each of two or more others.

## Write an environment

```python
# env.py, next to a gymforge.toml manifest
def generate(seed: int, level: int) -> dict: ...    # {"prompt": str, "meta": dict}
def verify(task: dict, response: str) -> float: ...  # 0.0 to 1.0
def solve(task: dict) -> str: ...                    # reference answer, never shown to models
```

`meta` must hold the data of the task as the prompt shows it: no seed, nothing encoded, every number in one piece. `solve` should work from `meta` alone. Then your own solver can expose copies of your work.

See the 30 packages in [`envs/`](envs) for examples. Before you submit, run `gymforge assay <dir> --against envs`, which also looks for a copy of one of them.

Or let a model write it. `gymforge forge` turns a [skill brief](gymforge/agents/skill_specs) into a package with any OpenAI-compatible model, runs the Assay in the sandbox, feeds the findings back, and saves only what passes. Set `GF_SMITH_BASE_URL`, `GF_SMITH_API_KEY` and `GF_SMITH_MODEL` first.

```bash
gymforge forge --out my-envs --max-usd 1      # the limit needs GF_SMITH_PRICE
```

[`examples/forged`](examples/forged) holds the first package that a real model wrote this way, for $0.13.

## Use the environments

```bash
gymforge export openenv STATE --out DIR   # a folder that builds into an OpenEnv server
gymforge export hf STATE --out DIR        # a Hugging Face dataset of tasks (parquet)
```

`STATE` is a validator's state, which exports what it accepted, or a folder such as `envs`. The dataset has a `sealed` split without answers or seeds, because a seed is enough to regenerate the answer. Nothing is uploaded.

The same environments also load as a taskset in Prime Intellect's [`verifiers`](https://github.com/PrimeIntellect-ai/verifiers) 0.5 (Linux or macOS), whose own check confirms each reference answer:

```bash
pip install -e '.[verifiers]'
vf-validate gymforge-taskset --taskset.packages envs --runtime.type subprocess
```

## Patron bounties

[`PatronBounty.sol`](contracts/src/PatronBounty.sol) lets anyone lock TAO for an environment with a given skill and minimum score. A majority of a fixed group of validators names the winner, the Smith is paid, and 5% goes to the treasury. A bounty nobody wins returns to the patron. Nobody can pause, change or drain the contract. It is deployed on the Bittensor EVM testnet at `0x1cCd338B218192735F7dB89b13282dE1670877E1`, where [one demonstration bounty has been paid](docs/BOUNTY_TESTNET.md). `scripts/bounty.sh demo` plays a whole bounty on a local EVM chain.

## Website and dashboard

[gymforge.boxd.sh](https://gymforge.boxd.sh) is plain HTML and JavaScript without a build step. It reads one file, `data.js`, that is written from a validator's public state every five minutes. Bounties are read straight from the contract.

```bash
gymforge dashboard --state DIR --out site          # one static page: pool, emission, novelty map, difficulty, breaks
gymforge dashboard --state DIR --out site --site   # the whole website, with that page as dashboard.html
```

The source is in [`gymforge/export/site`](gymforge/export/site). `python scripts/site_samples.py` rewrites the sample tasks after a change to `envs/`. [`dashboard/`](dashboard) holds the page for the recorded gauntlet. Open `index.html` in a browser.

## Layout

| Path | Contents |
|---|---|
| `gymforge/ep` | Package format, loader, hashing, static check |
| `gymforge/sandbox` | Docker runner and in-container harness |
| `gymforge/assay` | Assay stages, probes, scoring, reports, versioned config |
| `gymforge/chain` | bittensor 11 client, commitments, drand seeds, mock chain |
| `gymforge/breakers` | Break claims and their verification |
| `gymforge/neurons` | Validator, Smith miner and Breaker miner |
| `gymforge/agents` | Reference Smith agent and its skill briefs |
| `gymforge/audit` | Recomputing a validator's verdicts and weights |
| `gymforge/export`, `gymforge_taskset` | Dashboard, OpenEnv server, Hugging Face dataset, `verifiers` taskset |
| `contracts` | Patron bounty contract and its Foundry tests |
| `deploy` | Fleet file, systemd unit, runbook |
| `envs`, `adversaries`, `attacks` | Honest environments, dishonest ones, and Breaker programs |

## Tests

```bash
pytest                                             # Docker tests need the daemon running
(cd contracts && forge test)                       # needs Foundry
GF_LOCALNET_NETUID=<n> pytest tests/test_localnet.py   # against scripts/localnet_setup.py
```

MIT licensed.
