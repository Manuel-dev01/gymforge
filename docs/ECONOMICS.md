# Economics

What taking part costs, why cheating costs more, and where money could come from besides emission. The rules themselves are in [MECHANISM.md](MECHANISM.md).

## The price of a submission

Every package and every break claim burns a little TAO. The price is shared by everyone: each commit raises it, and it halves every 360 blocks (72 minutes) down to a floor.

| Setting | Value |
|---|---|
| Floor | 0.01 TAO |
| Raise per commit | **5%** |
| Halves every | 360 blocks |
| Ceiling | 10 TAO |
| Most our miners pay | 0.25 TAO; above that they wait |

The raise per commit matters most. We first planned 26%, the chain's default for registrations:

| Raise per commit | Steady commits a day | In a row before miners wait | 20 junk packages | Locking miners out |
|---|---|---|---|---|
| 2% | 700 | 163 | 0.24 TAO | 175 TAO a day |
| **5%** | **284** | **66** | **0.33 TAO** | **71 TAO a day** |
| 10% | 145 | 34 | 0.57 TAO | 36 TAO a day |
| 26% | 60 | 14 | 3.87 TAO | 15 TAO a day |

- *Steady commits a day*: everyone together can commit this often without the price climbing. At 26%, sixty packages a day would have been the limit for the whole subnet.
- *Locking miners out*: what it costs to hold the price above 0.25 TAO, `steady commits × 0.25`. A gentle raise makes this dearer, because the attacker has to commit more often.
- The drawback is cheaper junk. That is acceptable, because junk is cheap to reject.

`python -m gymforge.chain.pricing` prints this table. On a local chain, the price after each of 14 commits (7 per channel) matched the formula.

### Transaction fees come on top

On testnet each commitment also paid the chain's own fee, measured on 29 December 2026: 0.0144 TAO, whatever its length. A package needs two, the hash and the reveal, so at the floor price it costs a miner **about 0.039 TAO** in all, not 0.01. The fees don't fall when the price does, so they also put a higher minimum under junk. The tables above count only our own price.

### Is the floor high enough?

It has to cover what a package costs the validators.

| Cost to one validator, per package | |
|---|---|
| Stages A0, A1 and code comparison | 3–10 s of computing for the packages we measured; cut off at 5 minutes |
| Language models (A2, A3), if it gets that far | About $0.50, or $1.05 if every prompt has the maximum size |

The second line holds **ceilings we calculated, not bills we paid**: 64 tasks, five models, 400 tokens per prompt for the first figure, every reply at its full 2,048 tokens, at OpenRouter's list prices on 25 December 2026. Our [first trial](PANEL_TRIAL.md) suggests that thinking models need a higher limit, which would raise both figures.

At $169 per TAO, 0.01 TAO is about $1.70, which covers three validators at the first figure, but only one at the second. Most junk never reaches the paid stage: in the gauntlet, all 20 junk packages were rejected by A0, A1 or the code comparison.

## Breaking your own environment

A Smith could plant a hole, then claim the Breaker's reward from a second account. This table is computed by the settlement code: one such author among 30 honest packages, over 60 days. 100% is what the author would have earned by staying quiet.

| Author does | As Smith | As Breaker | Total |
|---|---|---|---|
| Nothing | 100% | 0% | **100%** |
| Breaks it on day 1 | 2% | 12% | **13%** |
| Breaks it on day 1, patches it on day 2 | 59% | 12% | **71%** |
| Breaks it on day 14 | 23% | 12% | **35%** |

It always loses because the Breaker gets at most half of what the package would have earned, for 14 days, and the package's own income is burned in the meantime. The bound holds whatever the size of the pool.

One case remains: an author who expects someone else to find the hole soon does better by reporting it first. We are fine with that. It is early disclosure, and still pays less than sound work.

## Many accounts

Splitting work over several hotkeys gains nothing per package: the score depends on the package, and plain or disguised copies of your own work are rejected. A real rewrite isn't (see attacker 5 in the [threat model](THREAT_MODEL.md)), so a Smith can be paid twice for one idea. More accounts do raise the limit of three packages per epoch, at the price of one registration each. Three quarters of that price is locked as collateral. Our testnet settings also allow registration by proof of work, so there an attacker can pay with computing instead.

## Where money could come from

Bittensor emission follows demand for the subnet's token, so a subnet needs a product that someone wants.

| Source | Status |
|---|---|
| **Patron bounties**: a buyer locks TAO for an environment with a given skill and score. The Smith gets 95%, the treasury 5%, meant for buying back the subnet token | Contract built and tested; not deployed. No buyback code yet |
| **Early or exclusive access**: buyers get environments before they are public | Idea |
| **Sealed exams**: fresh tasks for subnets and labs that compare models, revealed after the deadline | The dataset export already makes a sealed split. No service yet |

**The market.** Epoch AI interviewed 18 people at environment start-ups and AI labs. Typical prices were [$200 to $2,000 per task](https://epoch.ai/gradient-updates/state-of-rl-envs), and exclusive deals cost four to five times as much. Those are mostly complex, hand-made software tasks. Ours are generated reasoning puzzles, so we can't assume those prices. What carries over is the need for checkers that can't be cheated.

**We have no paying customers yet.**
