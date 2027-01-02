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
2. **Reveal.** A second commit gives the download address. The validator checks the file against the hash. Because the hash contains the hotkey, nobody can resubmit someone else's file as their own. **The reveal must be on chain within 10 minutes of the commit.** A later one is rejected.
3. **Draw seeds.** The test seeds come from the first [drand](https://drand.love) round published at least 11 minutes after the commit, so after the reveal deadline. The Smith can't know the tasks before revealing, and the validator can't choose them.
4. **Assay.** Five stages, in a container without network access. A failed stage ends the test, and so does using more than 5 minutes of sandbox time. The packages of ours that we measured take 3 to 10 seconds.

| Stage | Passes if |
|---|---|
| A0 Conformance | The package is well-formed, within its limits, declares that each task has one right answer, and gives identical results when repeated (8 seeds per level) |
| A1 Soundness | The reference answer passes on at least 99% of 64 tasks, and no kind of junk reply averages more than 2% |
| A2 Learnability | Pass rates fall as levels rise. Strong models pass at least 25% somewhere, and at the top level not significantly more than 50% (11 of 16 can still pass) |
| A3 Consensus | Strong models from different labs agree on an answer other than the reference in at most 10% of tasks (5–10% costs 70% of the score) |
| A4 Novelty | It isn't a copy of an earlier package (the earliest commit has priority), earlier solvers don't solve its tasks, its data isn't hidden, and attacks that already broke other packages don't break it |

**Earlier solvers.** The validator gives the data of 32 of the new package's tasks to the `solve()` of each earlier one whose data has a fitting structure. Fields may have other names, another order or other containers. The old solver gets an empty prompt, and no field that holds the answer. If it gets at least half of the tasks right, the new package is refused as a copy. Between 10% and 50%, its novelty is at most the unsolved share. A Smith's own broken package doesn't count, so that it can be repaired. [How well this works](../experiments/cross_solve).

**No hidden data.** `meta` must hold the data of the task as the prompt shows it. A package is refused if most of the data in `meta` isn't in the prompt (a seed, for example, or encoded text), or if most of the prompt's numbers aren't in `meta` in one piece. Both are measured in characters. Names of options and the answer don't count.

The attacks tried in A4 are the latest 64 different ones, constants and programs, whose claims were committed before the package. Each is judged like a new claim against the package, by the rules under [Breaking](#breaking). A program that happens to solve the package's task therefore doesn't count against it. If such a claim is revealed or confirmed late, packages committed after it are checked again, and one already accepted can still be rejected. The report lists every attack tried.

A2 and A3 need a panel of language models and are off by default. On real models they have [run on three honest environments](PANEL_FULL.md), and all three passed. Dishonest ones have only been tested on simulated models. A report always says which stages ran.

## Score

```
Q = passed × L × sqrt(N) × m
```

- `L`, from 0 to 1, is how much of the difficulty range is useful for training: full marks where strong models pass 25–50% of the time, falling to zero at 0% and 100%.
- `N`, from 0 to 1, is novelty.
- `m` is 0.3 for a package with 5–10% disputed answers, otherwise 1.

A package's weight is `Q × 0.5^(age / 30 days) × (1 − saturation)`. Pay is a share of the pool, so old work loses ground to newer work. If nobody adds anything, the shares stay as they are. Only the first three accepted packages per hotkey and epoch count, by commit order; rejected ones don't use up a place.

## Re-testing

Models improve, so a package can become too easy. With a panel, every accepted package is tested again once every 10 epochs. Its turn follows from its hash, so about a tenth of the pool is due in each epoch. The strong models get 32 fresh tasks at the top level, drawn from the drand round after the epoch's first block.

Saturation is 0 while they pass at most 50% of those tasks, and rises to 1 at 90%. From there on the package earns nothing. The latest result counts, so a package comes back if a later re-test finds it hard again. If the models can't be reached, the re-test stays pending and the previous result holds.

Without a panel nothing is re-tested. This has only run on simulated models so far.

## When the rules change

All validators move to a new config version together. Every package that could still be paid is tested again under the new rules, on its original seeds, and loses its place if it fails. Until then its old verdict counts. Verdicts on broken and refused packages stand, so a Breaker is still paid for a break made under the old rules. The state names the old rules and the last block under them, and the audit accepts an old verdict only if those rules were official, the package was committed before that block, and it is no longer paid.

## Breaking

Only tasks with one right answer can be paid. If several answers are right, nobody can prove that an accepted one is wrong, so a broken checker would be safe from Breakers. Config 0.4.0 still allowed this.


A Breaker commits a claim, then reveals a constant reply or a program of at most 1 KB. The 10-minute reveal deadline applies here too, so a Breaker can't sit on a claim until somebody else finds the hole. The validator runs the claim on fresh tasks, drawn the same way as the test seeds: 24 per level to find suspicious levels, then 96 on each of those.

A passing reply counts only if it shows that the checker pays for something other than solving:

| Kind | The reply | Confirmed at |
|---|---|---|
| Constant | was fixed before the tasks existed | 20% of tasks |
| Wrong | differs from the reference answer and passes anyway | 20%, or 10% for a claim against the reference |
| Blind | comes from a rule that never reads the task, such as "the third number in the prompt" | 20% of tasks |

A short program that computes the right answer isn't a break. With 96 tasks, a level that wrongly pays 5% of the time has a 5-in-100-million chance of reaching the 20% threshold.

After a confirmed break:

- the package stops earning, and its share is **burned** for 14 days instead of going to other Smiths;
- only the first claim is paid, by commit order;
- the Breaker receives at most half of what the package would have earned;
- the Smith may submit a patch. It has to withstand the original attack, keeps the original's age, and scores 30% less.

## Weights

Weights are absolute shares of each pool. Anything unassigned goes to the subnet owner's UID, which the chain burns by default. With no active breaks, the whole Breaker pool is burned. Validators renew both rows about every 100 blocks, with commit-reveal. A step starts no new test after 10 minutes, so a long queue can't hold the weights up.

## Checking a validator

Validators publish their config, packages, reports, claims, model transcripts and recent weights. `gymforge audit URL --netuid N` recomputes the verdicts and weights from those files and compares the result with the chain. It re-runs a random sample of packages, claims and re-tests in the sandbox, which the validator can't predict. It also reports a known attack that wasn't tried on a package, and a re-test that was wrong, out of turn or left out.

## Not built yet

- A Smith could fake difficulty by mixing easy tasks with ones no model can solve. We have no test for that; it needs real models to calibrate.
- A few thresholds still live in code rather than in the versioned config, for example those of the novelty test.
- Packages aren't checked against attacks found after they were committed. A Breaker has to claim those.
- Known attacks are tried with the Breaker rules (20% of the tasks at some level), not with A1's stricter 2% limit, because that limit would reject packages whose task a known program simply solves.
- There is no schedule for upgrading the model panel. After an upgrade, the audit can't re-run tests made with the old one.
- A patron bounty pays the winner directly. It doesn't raise their emission score.
