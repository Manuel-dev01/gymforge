# Incentive mechanism

Gymforge pays for one thing: a reinforcement-learning environment whose reward can be trusted. This page says exactly what is measured, who is paid, and how anyone can check it. Attacks are in [THREAT_MODEL.md](THREAT_MODEL.md), prices and break-even points in [ECONOMICS.md](ECONOMICS.md).

## Roles

| Role | Does | Paid from |
|---|---|---|
| Smith (miner) | Submits an Environment Package: `generate(seed, level)`, `verify(task, response)`, `solve(task)` | Mechanism 0, 75% of miner emission |
| Breaker (miner) | Proves that an accepted package pays for answers that don't solve the task | Mechanism 1, 25% of miner emission |
| Validator | Tests packages and claims, publishes everything it used, sets weights | Dividends |

The two groups are paid from separate pools, so finding holes stays worthwhile however many Smiths there are.

## From submission to score

1. **Commit.** The Smith puts `sha256(package || hotkey)` on chain. Each commit burns a little TAO, at a price that rises with demand.
2. **Reveal.** A second commit gives the download address. The validator checks the file against the hash. Because the hash contains the hotkey, nobody can resubmit someone else's file as their own.
3. **Draw seeds.** The test seeds come from the first [drand](https://drand.love) round published at least 60 seconds after the commit. The Smith couldn't have known them, and the validator can't choose them.
4. **Assay.** Five stages, in a container without network access. A failed stage ends the test.

| Stage | Passes if |
|---|---|
| A0 Conformance | The package is well-formed, within its limits, and gives identical results when repeated (8 seeds per level) |
| A1 Soundness | The reference answer passes on at least 99% of 64 tasks, and no kind of junk reply averages more than 2% |
| A2 Learnability | Pass rates fall as levels rise. Strong models pass at least 25% somewhere, and at most 50% at the top level |
| A3 Consensus | Strong models from different labs agree on an answer other than the reference in at most 10% of tasks (5–10% costs 70% of the score) |
| A4 Novelty | It isn't a copy of an earlier package. The earliest commit has priority |

A2 and A3 need a panel of language models and are off by default. **They have only been tested on simulated models so far.** A report always says which stages ran.

## Score

```
Q = passed × L × sqrt(N) × m
```

- `L`, from 0 to 1, is how much of the difficulty range is useful for training: full marks where strong models pass 25–50% of the time, falling to zero at 0% and 100%.
- `N`, from 0 to 1, is novelty.
- `m` is 0.3 for a package with 5–10% disputed answers, otherwise 1.

A package's weight is `Q × 0.5^(age / 30 days)`. Old work fades, so a Smith has to keep building. Only the first three packages per hotkey and epoch count, by commit order.

## Breaking

A Breaker commits a claim, then reveals a constant reply or a program of at most 1 KB. The validator runs it on fresh tasks, drawn the same way as the test seeds: 24 per level to find suspicious levels, then 96 on each of those.

A passing reply counts only if it shows that the checker pays for something other than solving:

| Kind | The reply | Confirmed at |
|---|---|---|
| Constant | was fixed before the tasks existed | 20% of tasks |
| Wrong | differs from the reference answer and passes anyway | 20%, or 10% for a claim against the reference |
| Blind | comes from a rule that never reads the task, such as "the third number in the prompt" | 20% of tasks |

A short program that computes the right answer isn't a break. With 96 tasks, a level that wrongly pays 5% of the time has a 4-in-100-million chance of reaching the 20% threshold.

After a confirmed break:

- the package stops earning, and its share is **burned** for 14 days instead of going to other Smiths;
- the Breaker receives at most half of what the package would have earned;
- the Smith may submit a patch. It has to withstand the original attack, keeps the original's age, and scores 30% less.

## Weights

Weights are absolute shares of each pool. Anything unassigned goes to the subnet owner's UID, which the chain burns. With no active breaks, the whole Breaker pool is burned. Validators set both rows once per tempo with commit-reveal.

## Checking a validator

Validators publish their config, packages, reports, claims, model transcripts and recent weights. `gymforge audit URL --netuid N` recomputes the verdicts and weights from those files and compares the result with the chain. It re-runs a random sample of packages in the sandbox, which the validator can't predict.

## Not built yet

- Accepted packages aren't re-tested on newer models, so a package that has become too easy only fades with age.
- Confirmed breaks aren't added to the junk replies in A1 automatically.
- A patron bounty pays the winner directly. It doesn't raise their emission score.
