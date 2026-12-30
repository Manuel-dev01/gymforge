# Can a small language model spot a rewritten task?

**No.** Attacker 5 takes an existing environment, tells the same task as another story, writes new code, and gets paid as if the work were new. We tested whether sentence embeddings can catch that.

- **Data:** the 32 honest environments (496 pairs) and 15 rewrites of them. We wrote the rewrites ourselves: a knapsack becomes a foundation that hands out grants, for example.
- **Model:** `all-MiniLM-L6-v2` (90 MB, Apache-2.0, revision `1110a243fdf4`), as ONNX on a CPU.
- **Rule, set before the first run:** use it only if one threshold catches at least 80% of the rewrites and no honest pair.

| Text compared | Rewrites caught without flagging an honest pair | Honest pairs flagged if we want to catch half |
|---|---|---|
| Whole prompts | 0 of 15 | 48 of 496 |
| Only the fixed text | 0 of 15 | 51 of 496 |
| Only the last line | 0 of 15 | 106 of 496 |
| Mean of the three | 0 of 15 | 60 of 496 |

Adding a paragraph of padding to the rewrites changes nothing at a strict threshold: still 0 of 15.

**Why it fails:** embeddings measure what a text is about, not which problem it poses. Two honest arithmetic tasks look more alike (0.62) than a knapsack and its rewrite (0.26). For only 3 to 5 of the 15 rewrites was the original even the nearest environment.

**Limits:** one small model, and 15 rewrites by the same author. A larger embedding model may do better, but it would have to reverse the order of most of these numbers.

```bash
python experiments/semantic_novelty/collect.py              # writes prompts.json
python experiments/semantic_novelty/measure.py MODEL_DIR    # needs onnxruntime 1.32, tokenizers 1.0, numpy
```
