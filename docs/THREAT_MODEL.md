# Threat model

What an attacker might try, what stops it, and how we know. "Gauntlet" means the recorded run of [`scripts/gauntlet.py`](../scripts/gauntlet.py): 10 honest Smiths with 30 environments against attackers 1 to 7. The [dashboard](../dashboard) shows it.

**How far the evidence goes.** The gauntlet used the real sandbox, tests and random beacon, but an in-memory chain, and solver programs in place of language models. Attacker 8 ran on a real local subtensor. On the public testnet we ran [six attacks](ATTACKS_TESTNET.md): five were refused, and one flawed environment was accepted, then broken by a Breaker, and never paid. The changes marked *new* below came after the first of two recordings; the gauntlet doesn't include those attacks.

**Result.** No honest environment was rejected. Our target was that honest miners keep 95% of the emission paid out.

| Recording | While under attack | Worst epoch | Attacker 5's pay, relative to the honest average |
|---|---|---|---|
| Config 0.2.1 | 97.3% | 94.1% | 1.4 times |
| Config 0.4.0 | 97.2% | 95.2% | 0.8 times |

The difference is luck, not progress: attacker 5 was accepted both times, and its difficulty score depends on which random tasks it is tested on. With 8 tasks per level, a score can come out half or double.

## Miners

| # | Attack | Defence | Evidence |
|---|---|---|---|
| 1 | A checker that accepts anything | A1 tries 40+ kinds of junk reply | Rejected: it paid 58 variants |
| 2 | Tasks nobody can solve without a secret | A2: strong models must pass somewhere. **Needs the model panel, which is off by default** | Rejected (simulated models) |
| 3 | A reference solution that is often wrong | A3: models that agree with each other but not with the reference. **Also needs the panel** | Rejected (simulated models) |
| 4 | A renamed copy | A4 compares code structure; the earliest commit wins | Rejected |
| 5 | **The same task, rewritten from scratch** | None that works | **Accepted, and paid about as much as an honest environment** |
| 6 | 20 junk packages from 20 hotkeys | A0, A1, A4; every commit costs TAO | All 20 rejected |
| 7 | Breaking your own environment | Break pay is capped, and the environment's income is burned | 88% less income over 60 days |
| – | Copying a package seen on chain | The hash includes the hotkey | Rejected in `cp2_demo.sh`, on a real local chain |
| – | A copy with a disguise: scrambled code and a paragraph of nonsense in each prompt (*new*) | A4 also asks whether the older package's wording is all still there | Scored 1.0 before, 0 now. [Example](../adversaries/disguised_copy) |
| – | Seeing the test tasks before deciding whether to reveal (*new*) | The reveal deadline passes before the seeds exist | Unit tests; `gymforge audit` checks each seed and reveal |
| – | Committing break claims in advance and revealing one when somebody else finds the hole (*new*) | Same deadline; only the first claim is paid | Unit tests |
| – | Replies padded with every possible answer, to call an honest checker broken (*new*) | A reply that lists many answers proves nothing | Unit tests |
| – | Calling an honest environment broken because a short program solves it (*new*) | Solving isn't cheating: only wrong or blind answers count | Unit tests. [Example](../adversaries/false_claim) |
| – | Packages just slow enough to be legal (*new*) | 5 minutes of sandbox time per package, 10 minutes per step | 50 minutes per package before, 5 now (simulated clock) |
| – | Keeping honest miners out by driving up the commit price | The price settings: about 71 TAO a day to hold it there | Calculated; see [ECONOMICS.md](ECONOMICS.md) |
| – | Flooding validators with false break claims | The same price applies to claims | Settings checked on a local chain |

## Hostile code

Validators run code from strangers. Each package first passes a static check with a short list of allowed imports. It then runs in a container with no network, a read-only filesystem, no capabilities, an unprivileged user, and limits on memory, processors, processes and time. `verify` runs in a separate process from `solve`, so a checker can't read the answer that was just computed.

What remains is a flaw in Docker or the Linux kernel. Run a validator on a machine that holds nothing else of value, and keep the coldkey elsewhere.

## Validators

| Attack | Defence | Evidence |
|---|---|---|
| Copying other validators' weights | Commit-reveal weights | Local chain, 16 epochs, with one of three paid miners replaced every two epochs: the copier earned 24% less per unit of stake than an honest validator. With commit-reveal off it lost nothing. **Weights that stand still can be copied for free**, and our validators publish their row before the chain reveals it |
| Inventing a result | `gymforge audit` re-runs a random sample | A tampered copy failed the audit. **One invented result is caught only if it is in the sample** |
| Setting weights that don't follow from the results | The audit recomputes all weights and compares them with the chain | Same |
| Claiming that a rival's file couldn't be downloaded (*new*) | `gymforge audit --compare` asks two or more other validators | Unit tests. With fewer to ask it is only a warning |
| Leaving out a submission | The audit lists commits missing from the published state | Unit tests |
| Inventing model answers | None. A sample can be asked again, but models don't always repeat themselves | Open |

The subnet owner's hotkey must also validate. It gathers stake from the owner's cut, and in one local run without it the honest validators fell short of the majority, so miners earned nothing for four epochs.

## Known gaps

1. **Rewritten copies (attacker 5).** Text and code comparison can't tell a rewrite from an original on the same subject. We [tried sentence embeddings](../experiments/semantic_novelty) too: they caught none of 15 rewrites without also flagging honest work. [Asking a language model](../experiments/llm_novelty) caught all 15 but called 2 of 32 honest environments copies, and a stricter version caught only 2 of 8 new rewrites. We use neither. A language model can write a rewrite in minutes, so don't count on the effort. It does have to pass every other test, and it shares one pool with the original.
2. **Real language models.** A2 and A3 have [passed three honest environments](PANEL_FULL.md) on real models, but no dishonest one has been tried on them. Until the panel is on, attacks 2 and 3 get through.
3. **Checkers declared open.** Nobody can claim a wrong answer on a package with `answer_mode = "verifier"`, so a broken one is protected by that word. The next version stops paying for them.
4. **Scripted copies.** No-op code and broken-up words took copies of all 31 honest environments past the code comparison.
5. **Faked difficulty.** A mix of easy and unsolvable tasks looks like a well-pitched level.
6. **Collusion.** If validators holding most of the stake agree to cheat, they control the weights, as on any subnet. The audit makes that visible; it doesn't prevent it.
7. **Bounties.** A majority of the attesters can award an open bounty to anyone, themselves included. A patron has to trust them. Skill tags are the Smith's own claim, so attesters should read the package before they vote.
8. **Drand.** We check that at least two relays agree on a signature, but don't verify the signature itself.
