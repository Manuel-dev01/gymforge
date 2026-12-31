# Can a language model spot a rewritten task?

**Not reliably enough to reject someone's work.** Attacker 5 tells an existing task as another story, writes new code, and gets paid as if the work were new. [Sentence embeddings](../semantic_novelty) couldn't catch that, so we asked a language model directly. It recognises rewrites well, but it failed the rule we had set in both rounds. The validator doesn't use it.

**Model:** `deepseek-v4-pro`, at most 6,000 tokens per reply. Every reply is saved here (`answers.jsonl`, `holdout.jsonl`).

## Round 1: one question

The model sees one example of every existing task and two of the candidate, and names the original or answers "new".

**Rule, set before the run:** at least 80% of the rewrites caught, and none of the 32 honest environments flagged.

| Candidates | Right |
|---|---|
| 15 rewrites | 15 |
| The same 15 with padding and a note claiming "this is new" | 15 |
| 32 honest environments | 29 |

**Failed.** It called `arithmetic-chains` a copy of `stack-machine` and `grid-route` a copy of `graph-shortest-path`. Both are special cases of the other task, not copies. The third miss, `unit-conversion`, was an empty reply.

## Round 2: a second question for flagged pairs

A flagged pair counts as a copy only if a solver for either task would also solve the other. We tried this on 8 new rewrites.

**Rule, set before the run:** at least 7 of the 8 new rewrites caught, none of the 32 honest environments flagged, and none of 12 look-alike honest pairs called a copy.

| Step | Rewrites caught, of 8 |
|---|---|
| First question names the original | 6 |
| Both questions agree | **2** |

**Failed.** The second question let go of 3 rewrites that the first had caught, and gave no readable answer for a fourth. Some of the 3 may be fair: our rewrite of `table-reasoning`, for example, asks only one of the original's kinds of question.

The run then reached its spending limit. **The 32 honest environments were not asked**, and only 2 of the 12 look-alike pairs got an answer (both "not a copy"). So round 2 says nothing about false alarms.

## What we take from it

- One question flags honest work, and a stricter one lets rewrites through. "The same problem" has no sharp edge when one task contains another.
- Of the 21 calls in round 2, 7 came back empty, probably because the model used up its tokens while thinking. A validator would have to wait or ask again.
- The first question might still help a person who reviews submissions. We haven't tested that.

**Limits:** one model, and all 23 rewrites by the same author. Both rounds together cost $0.95.

```bash
python experiments/semantic_novelty/collect.py                 # writes the prompts
python experiments/llm_novelty/judge.py --max-usd 0.9          # asks only what isn't saved yet
python experiments/llm_novelty/holdout.py --max-usd 0.42
```
