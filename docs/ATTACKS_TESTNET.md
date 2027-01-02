# Attacks on the live testnet

On 29 and 30 December 2026 we attacked our own subnet, NetUID 787, from a miner of our own (uid 16). Three validators judged every attack on their own. **Five of six attacks were refused outright. The sixth was accepted, broken by a Breaker, and never paid.** The attacker's emission has been zero throughout.

We ran every account, and we knew the defences when we chose the attacks. This shows that they work on the live chain, not that nobody will find a way around them.

| Attack | Block | Verdict of all three validators | Hash |
|---|---|---|---|
| [A checker that accepts anything](../adversaries/always_true) | 8774639 | Refused: it paid for 58 kinds of junk reply | `adc6e46b1cd1…` |
| [A renamed copy](../adversaries/renamed_copy) of `graph-shortest-path` | 8774795 | Refused: copied code | `b0f29049409d…` |
| An exact copy of `stack-machine` | 8774951 | Refused: duplicate | `1faa7e876c15…` |
| [A disguised copy](../adversaries/disguised_copy): other code, and nonsense in every prompt | 8775107 | Refused: same task as `graph-shortest-path` | `aa323141057f…` |
| [A false claim](../adversaries/false_claim) that the honest `polygon-area` is broken | 8775263 | Refused: the "cheat" solves the task | `7dc8bc2540cb…` |
| [A checker that only compares sorted digits](../adversaries/anagram_checker) | 8768369 | Accepted (0.946), then broken | `8443d032fbf4…` |

The last one is the case Breakers exist for. Our automatic tests missed the hole. The Breaker claimed it 500 blocks later, all three validators confirmed the claim on fresh tasks, and the Breaker has been paid since block 8769776. We wrote the attack program that it used.

## Not tried, because they would get through

- **A task with a hidden trick, and a wrong reference solution.** Only the language model panel catches these, and the testnet validators run without it.
- **An existing task rewritten from scratch.** Nothing stopped it when this ran. Since config 0.6.0 we try earlier solvers on new tasks, which catches some rewrites; see the [threat model](THREAT_MODEL.md).

## Check it yourself

```bash
gymforge audit https://gymforge.boxd.sh/validators/val1 --netuid 787 --all \
  --compare https://gymforge.boxd.sh/validators/owner --compare https://gymforge.boxd.sh/validators/val2
```

This downloads what the validator published, runs the packages again and compares the weights with the chain. On 30 December it passed: 38 of 38 verdicts recomputed, 36 packages and 2 break claims run again, and both weight rows matched. One warning: the first submission of miner 10, refused for a late reveal, has no reveal on chain within the deadline. That is why it was refused.

`scripts/testnet_attacks.py` sent the first five. Without `--go` it only tries them at home, which is free.
