# Gymforge

**A Bittensor subnet that produces verified reinforcement-learning environments for LLMs.**

*Miners build the gyms. Breakers try to cheat them. Only what survives gets paid.*

> Hackathon build, 2026 Bittensor Global Hackathon, Track 1. Everything here was written during the hackathon. **Status: Checkpoint #2 prototype, running on a local subtensor. Testnet NetUID: not registered yet.**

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
| A2 Learnability | Does difficulty rise, within reach of real models? | In the validator, off by default: tested on simulated models only |
| A3 Consensus | Do strong models agree on a different answer from the reference? | In the validator, off by default: tested on simulated models only |
| A4 Novelty | Is it new, or a copy of an earlier package? | Live in the validator. Known gap: a full paraphrase is not caught |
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
  |                              drand round after the commit ---> evaluation seeds
  |                                                                A0 to A4 in Docker
  |                              weights <------------------------ normalised score
```

- **Copying fails.** The hash includes the Smith's hotkey and goes on chain before the package is public, so an identical package committed later is rejected.
- **Scores can be recomputed.** Each report records the package hash, drand round, seed ranges and config digest. The same inputs give the same report digest.
- **Submitted code is treated as hostile.** It passes a static check, then runs in a container with no network, a read-only filesystem, no capabilities and tight limits. `verify` runs in a separate process from `solve`.

## Breaking an environment

A Breaker submits a constant answer, or a program of at most 1 KB, that passes the checker without being right. Claims are committed before they are revealed, and judged on fresh random tasks.

- **Solving is not breaking.** A short program that computes the right answer earns nothing.
- **Breaking your own environment loses money.** Break pay is capped at half of what the environment would have earned, and that income is burned.
- **Patches are welcome.** The author can submit a fixed version. It must withstand the original attack, and earns 30% less.

## Run a neuron

```bash
gymforge validator --netuid N --wallet W --state DIR
gymforge smith envs/ --netuid N --wallet W --out DIR --base-url https://...
gymforge breaker attacks/ --netuid N --wallet W --out DIR --base-url https://... --pool validator_state.json
```

These default to the Bittensor testnet; add `--network local` for a localnet. Mainnet is refused.

## Write an environment

```python
# env.py, next to a gymforge.toml manifest
def generate(seed: int, level: int) -> dict: ...    # {"prompt": str, "meta": dict}
def verify(task: dict, response: str) -> float: ...  # 0.0 to 1.0
def solve(task: dict) -> str: ...                    # reference answer, never shown to models
```

See [`envs/`](envs) for examples, and run `gymforge assay <dir>` before you submit.

## Layout

| Path | Contents |
|---|---|
| `gymforge/ep` | Package format, loader, hashing, static check |
| `gymforge/sandbox` | Docker runner and in-container harness |
| `gymforge/assay` | Assay stages, probes, scoring, reports, versioned config |
| `gymforge/chain` | bittensor 11 client, commitments, drand seeds, mock chain |
| `gymforge/breakers` | Break claims and their verification |
| `gymforge/neurons` | Validator, Smith miner and Breaker miner |
| `envs`, `adversaries`, `attacks` | Honest environments, dishonest ones, and Breaker programs |

## Tests

```bash
pytest                                             # Docker tests need the daemon running
GF_LOCALNET_NETUID=<n> pytest tests/test_localnet.py   # against scripts/localnet_setup.py
```

MIT licensed.
