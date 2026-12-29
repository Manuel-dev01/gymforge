# The evaluation panel on real language models

29 December 2026. The five models of [`models.yaml`](../gymforge/panel/models.yaml) ran the checks a validator runs, A2 (difficulty) and A3 (do strong models dispute our answers?), on three of our environments. Each model answered eight fresh tasks at each of eight levels, so 320 replies per environment. Replies could be up to 8,192 tokens long.

**All three passed both checks.** Of the 113 tasks on which both strong models gave an answer, they never agreed with each other against ours.

| Tasks passed, of 64 | race-order | stack-machine | interval-scheduling |
|---|---|---|---|
| llama-3.2-3b (weak) | 2 | 0 | 0 |
| llama-3.1-8b (weak) | 3 | 0 | 1 |
| qwen3-32b (middle) | 58 | 33 | 21 |
| deepseek-chat-v3.1 (strong) | 55 | 21 | 33 |
| glm-4.6 (strong) | 50 | 40 | 22 |
| Both strong models, easiest level | 88% | 81% | 94% |
| Both strong models, hardest level | 56% | 0% | 0% |
| Disputed answers | 0 of 50 | 0 of 41 | 0 of 22 |
| Cost at list price | $0.67 | $0.67 | $1.13 |

## What it changed

**The reply limit is now 8,192 tokens; it was 2,048.** The replies that were right would have fitted like this:

| Limit | 2,048 | 4,096 | 6,144 | 8,192 |
|---|---|---|---|---|
| Correct replies that fit | 58% | 82% | 93% | 100% |

The last figure is 100% by construction: we didn't try longer replies.

## What to keep in mind

- **A package costs one validator about $0.80**, not the $0.50 we had calculated.
- **It was slow.** The last two packages took 32 and 53 minutes, over a weak connection and with rate limits.
- **Many failures are replies that ran out of tokens, not wrong answers**: 79 of the 80 failures of `glm-4.6`, and 74 of the 80 of `qwen3-32b`. For these two we mostly measure how long a solution is. `deepseek-chat-v3.1` is different: 72 of its 83 failures were wrong answers.
- **The two weak models solve almost nothing**, so they tell us little beyond "weaker than the strong ones". Slightly better ones would be more useful.
- `race-order` passes with little room: the literal rule in our specification (`a2.decision: point`) would have rejected it as too easy at the top. The rule we use asks for statistical evidence.
- Package code ran without Docker here, because these are our own packages. Validators always use the sandbox.
- The validators on testnet still run without the panel.

To repeat it: `python scripts/panel_full.py --max-usd 3`. OpenRouter charged $2.53 for all of this, including interrupted runs.
