# Architecture

```
 Smith                       Bittensor chain                    Validator
 ─────                       ───────────────                    ─────────
 write or generate a package
 commit hash ──────────────► mech 0, channel 1
 upload the file
 reveal address ───────────► mech 0, channel 2 ───────────────► fetch, check hash
                             drand, 11 min after the commit ──► test seeds
                                                                A0, A1 ── sandbox
 Breaker                                                        A2, A3 ── model panel
 ───────                                                        A4 ────── fingerprints
 attack accepted packages                                       │
 commit, then reveal ──────► mech 1, channels 1 and 2 ────────► check the claim ── sandbox
                                                                │
                             weights, both mechanisms ◄──────── settle
                                                                │
 Anyone: gymforge audit ◄── published state ◄───────────────────┘
         dashboard, dataset, OpenEnv server, verifiers taskset
```

## Parts

| Folder | Job |
|---|---|
| `gymforge/ep` | Package format, canonical archive and hash, static check |
| `gymforge/sandbox` | Runs package code in Docker |
| `gymforge/assay` | The five stages, scoring, settlement, versioned config |
| `gymforge/panel` | Talks to language models; caches answers |
| `gymforge/breakers` | Break claims and how they are judged |
| `gymforge/chain` | Everything that touches Bittensor or drand, and an in-memory chain for tests |
| `gymforge/neurons` | Validator, Smith, Breaker, supervisor, metrics |
| `gymforge/audit` | Recomputes a validator's work |
| `gymforge/export` | Dashboard, dataset, OpenEnv, verifiers |
| `gymforge/agents` | Has a language model write packages |
| `contracts` | Patron bounty contract for Bittensor's EVM |

## One validator step

1. Read reveals from both mechanisms, and keep those that match an earlier hash commitment.
2. Reject what was revealed late. Fetch each new package (https only, with size limits) and check its hash. A wrong or missing file is tried five times.
3. Take the seeds from drand, run the Assay, and save the report.
4. Judge break claims on fresh seeds.
5. Decide novelty for all packages again, in commit order, since a break can turn a copy into a patch. Let the solvers of earlier packages try each new one's tasks. Try each confirmed break on the packages committed after its claim.
6. Re-test the accepted packages whose turn it is, if there is a model panel.
7. Settle both pools, write the public state, and set weights once per epoch, in its last third.

After 10 minutes a step starts nothing new; the rest of the queue waits for the next step. State is saved at the end of every step. A package that has no verdict yet, for example after a crash, is tested again. If a model or drand is unreachable, the package stays pending rather than being rejected.

## Decisions worth knowing

- **Reproducible.** A report depends only on the package, the drand round, the model transcripts and the config. The same inputs give the same digest, which is what makes the audit possible.
- **The auditor is the validator's own code**, fed with published files, each checked first. There is no second implementation that could drift.
- **One module talks to the chain** (`chain/client.py`), and it accepts only the testnet and local nodes. The bounty commands also use the SDK, to check signatures.
- **The sandbox is Docker only.** A subprocess runner exists for development, prints a warning, and is never used to validate. The OpenEnv image does use it, because there the container itself is the sandbox.
- **Settings live in one place each**: `assay/config.yaml`, `panel/models.yaml` and `chain/pricing.py`, apart from a few thresholds that are constants in the code. Changing a threshold means a new config version, which reports record.

## Limits

- Packages are single-turn text tasks: one prompt, one reply.
- A validator tests three packages at a time, and judges break claims one by one.
- The language model panel has [run on real models](PANEL_FULL.md) for three environments, but not inside a running validator. The validators on testnet work without it.

To run a fleet, see the [runbook](../deploy/RUNBOOK.md).
