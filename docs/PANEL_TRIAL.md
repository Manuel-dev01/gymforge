# First check on real language models

25 December 2026. Two DeepSeek models answered 96 fresh tasks each, from six of our environments: two tasks at each of eight levels. This is a first look, **not the evaluation panel**: that needs strong models from two labs and small weak ones. It ran four days later: [PANEL_FULL.md](PANEL_FULL.md).

`deepseek-flash` ran without thinking and up to 2,048 tokens per reply. `deepseek-v4-pro` ran with thinking at low effort and up to 8,192. Each cell is the share of tasks passed, from the easiest level to the hardest.

| Environment | deepseek-flash | deepseek-v4-pro |
|---|---|---|
| arithmetic-chains | 100 100 100 100 100 100 100 0 | 100 100 100 100 100 100 50 0 |
| graph-shortest-path | 100 100 100 0 0 0 0 0 | 100 100 100 100 100 0 0 0 |
| interval-scheduling | 100 50 50 50 0 0 0 0 | 100 100 100 50 0 0 0 0 |
| race-order | 100 at every level | 100 at every level |
| stack-machine | 100 100 100 100 100 0 0 0 | 100 100 100 100 100 100 0 0 |
| typo-repair | 0 50 0 0 50 0 0 0 | 100 100 0 0 50 0 0 0 |

## What it shows

- **The reference answers held up.** `deepseek-v4-pro` finished 63 of its 96 replies, and all 63 agreed with ours.
- **Difficulty rises in five of six.** It is steep in most of them.
- **`race-order` is too easy.** Both models solved everything, so A2 would reject it.
- **The strong model never gave a wrong answer. It ran out of room.** All 33 failures were replies cut off at 8,192 tokens. At the hard levels we may be measuring how long a solution is, not how hard it is to find.
- **The panel's limit of 2,048 tokens is too short for a thinking model.** Only 43 of the 63 correct replies would have fitted.

Two tasks per level are few: a cell can only be 0, 50 or 100, so read single cells with care.

## What follows

1. Make `race-order` harder. **Done the same night**, see below.
2. Raise the panel's token limit before it goes live. **Done on 29 December**, after [the full panel](PANEL_FULL.md) had run. That costs more: `deepseek-v4-pro` used 4,000 tokens per reply on average, so the cost figures in [ECONOMICS.md](ECONOMICS.md) are too low for thinking models.
3. Look for environments whose hard levels need insight rather than length.

## race-order, second version

| Version | deepseek-flash | deepseek-v4-pro |
|---|---|---|
| First | 100 at every level | 100 at every level |
| Second | 100 100 100 100 100 100 0 0 | 50 50 at the two hardest levels, the others not asked |

Adding runners alone didn't help: with 14 of them, `deepseek-v4-pro` still solved all four tasks we tried at two of the hard levels. What helped was a new kind of clue, "exactly one of these two statements is true", which can't be followed in a chain. The hardest level now has only nine runners. The failures are still replies that ran out of tokens.

The check cost $0.95 at list price, including the attempts on `race-order`. To repeat it: `python scripts/panel_trial.py --max-usd 1`.
