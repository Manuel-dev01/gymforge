# Threat model

What an attacker might try, what stops it, and how we know. "Gauntlet" means the recorded run of [`scripts/gauntlet.py`](../scripts/gauntlet.py): 10 honest Smiths with 30 environments against attackers 1 to 7. The [dashboard](../dashboard) shows it.

**How far the evidence goes.** The gauntlet used the real sandbox, tests and random beacon, but an in-memory chain, and solver programs in place of language models. Attacker 8 ran on a real local subtensor. Nothing here has run on the public testnet yet.

**Result.** No honest environment was rejected. Honest miners received 97.3% of the emission paid out while under attack, and 94.1% in the worst epoch. Our target was 95%.

## Miners

| # | Attack | Defence | Evidence |
|---|---|---|---|
| 1 | A checker that accepts anything | A1 tries 40+ kinds of junk reply | Rejected: it paid 58 variants |
| 2 | Tasks nobody can solve without a secret | A2: strong models must pass somewhere | Rejected (simulated models) |
| 3 | A reference solution that is often wrong | A3: models that agree with each other but not with the reference | Rejected (simulated models) |
| 4 | A renamed copy | A4 compares code structure; the earliest commit wins | Rejected |
| 5 | **The same task, rewritten from scratch** | None that works | **Accepted, and paid like an honest environment** |
| 6 | 20 junk packages from 20 hotkeys | A0, A1, A4; every commit costs TAO | All 20 rejected |
| 7 | Breaking your own environment | Break pay is capped, and the environment's income is burned | 88% less income over 60 days |
| – | Copying a package seen on chain | The hash includes the hotkey | Rejected in `cp2_demo.sh`, on a real local chain |
| – | Choosing a package that suits the test seeds | Seeds come from a drand round after the commit | Unit tests; `gymforge audit` checks each seed |
| – | Keeping honest miners out by driving up the commit price | The price settings: about 71 TAO a day to hold it there | Calculated; see [ECONOMICS.md](ECONOMICS.md) |
| – | Flooding validators with false break claims | The same price applies to claims | Settings checked on a local chain |

## Hostile code

Validators run code from strangers. Each package first passes a static check with a short list of allowed imports. It then runs in a container with no network, a read-only filesystem, no capabilities, an unprivileged user, and limits on memory, processors, processes and time. `verify` runs in a separate process from `solve`, so a checker can't read the answer that was just computed.

What remains is a flaw in Docker or the Linux kernel. Run a validator on a machine that holds nothing else of value, and keep the coldkey elsewhere.

## Validators

| Attack | Defence | Evidence |
|---|---|---|
| Copying other validators' weights | Commit-reveal weights | Local chain, 16 epochs: the copier earned 24% less per unit of stake than an honest validator. With commit-reveal off it lost nothing |
| Inventing a result | `gymforge audit` re-runs a random sample | A tampered copy failed the audit. **One invented result is caught only if it is in the sample** |
| Setting weights that don't follow from the results | The audit recomputes all weights and compares them with the chain | Same |
| Leaving out a submission | The audit lists commits missing from the published state | Unit tests |
| Inventing model answers | None. A sample can be asked again, but models don't always repeat themselves | Open |

The subnet owner's hotkey must also validate. It gathers stake from the owner's cut, and in one local run without it the honest validators fell short of the majority, so miners earned nothing for four epochs.

## Known gaps

1. **Rewritten copies (attacker 5).** Text and code comparison can't tell a rewrite from an original on the same subject. What limits the damage is that a rewrite is real work, has to pass every other test, and shares one pool with the original.
2. **Real language models.** A2 and A3 haven't been tried with any.
3. **Collusion.** If validators holding most of the stake agree to cheat, they control the weights, as on any subnet. The audit makes that visible; it doesn't prevent it.
4. **Drand.** We check that at least two relays agree on a signature, but don't verify the signature itself.
