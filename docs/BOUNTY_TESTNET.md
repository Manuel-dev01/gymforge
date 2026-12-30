# A patron bounty on the testnet

On 30 December 2026 one bounty ran from start to finish on the Bittensor EVM testnet (chain ID 945), judged by the validators of subnet 787.

**This is a demonstration.** We controlled every account: patron, validators and Smith. It shows that the parts work together, not that somebody wants to buy environments.

| What | Value |
|---|---|
| Contract | `0x1cCd338B218192735F7dB89b13282dE1670877E1` ([source](../contracts/src/PatronBounty.sol)) |
| Voters | 3, one per validator; 2 have to agree |
| Fee | 5% |
| Asked for | Skill `physics`, score of at least 0.60 |
| Locked | 0.5 test TAO |
| Winner | [`resistor-network`](../examples/forged/README.md), written by a language model for $0.13 |
| Paid | 0.475 to the Smith, 0.025 kept as the fee |

## What happened

| Block | Step | Transaction |
|---|---|---|
| 8772999 | Contract deployed | `0x3fcd4f25442e8dace0f43bd53774c27f709b286a5d803fd663ab7e6249ad51be` |
| 8773008 | Patron posts bounty 0 | `0xfb4c2f5caf89f3594639d0297929c95b84646f451ce7e1c249f4f9cfe995f70f` |
| 8773057 | Smith commits the package on subnet 787, and reveals it 36 seconds later | package `cb1c67165195b0d68450608f86f158787eada746d24d4b2f748602ff7a12ad66` |
| | All three validators accept it, each with a score of 0.966 | |
| 8773160 | Validator 1 votes | `0xa04f90abe84a2d217a59f834ac430c01b4b3c9fb4ba8957f1f5013869fafb250` |
| 8773170 | Validator 2 votes, which awards the bounty | `0x8f457bd360f6ebdf1f04eb48c91fc91e40d4bdfb8a52f8a05d436724334e89dc` |
| 8773174 | Smith is paid | `0x7f4c5ec02659b85dbb9496c8f349dc35cd3ad5983de5768531a465ae9ccbf014` |

Before the package was judged, `gymforge bounty check` refused to approve a vote at all three validators. Afterwards it approved: right skill tag, high enough score, newer than the bounty, and a payout address signed by the hotkey that had committed the package.

The validators ran without the language model panel, so the score covers cheating tests and novelty, not measured difficulty. Voting isn't automatic: somebody has to run the check and send each vote.

## Check it yourself

```bash
scripts/bounty.sh show 0x1cCd338B218192735F7dB89b13282dE1670877E1 0
```

The fourth value is the status; 3 means paid.
