# Can an older package's solver expose a copy?

**Mostly, and without accusing honest work.** A disguise can change the words, the code and the field names, but the task stays the same. So the original's `solve()` still gets the copy's tasks right. Since config 0.6.0 the validator tries the solver of every earlier package whose data has a fitting layout. How it works: [`cross_solve.py`](../../gymforge/assay/cross_solve.py).

## Scripted disguises

Each is a wrapper that could be put around any package by a program that doesn't know what the task is. All of them also scramble the code, break up words in the prompt and use other seeds. That alone got copies of all 31 environments past our older comparison of code and text.

| Besides scrambled words and code | Caught, of 31 | By |
|---|---|---|
| Nothing else | 31 | the original's solver |
| Fields renamed and reordered | 31 | the original's solver |
| Three made-up numbers added | 31 | the original's solver |
| Everything one level deeper | 30 | the original's solver |
| Lists stored as dictionaries | 30 | the original's solver |
| Tables stored as columns | **22** | the original's solver |
| Numbers split into digits | **19** | 18 by the rule against hidden data |
| One JSON text | 31 | the rule against hidden data |
| base64 | 31 | the rule against hidden data |
| Encoded as a list of numbers | 31 | the rule against hidden data |

**Together 287 of 310.** The rule against hidden data refuses a package if most of the data in `meta` isn't in the prompt, or if most of the prompt's numbers aren't in `meta` in one piece. The highest share of hidden data among the honest environments is 20%; the limit is 50%.

## Rewrites

`adversaries/behavioural_clone` is attacker 5: the same task as `graph-shortest-path`, with another story and new code. It was written long before this test. The original solves 32 of its 32 tasks.

A second rewrite, in `tests/test_a4.py`, is **missed**. It numbers the towns and doesn't store which two are meant, so the old solver can't be given its data.

## Honest environments

31 environments make 930 ordered pairs. In 208 the data could be handed over in some way. In one of them the older solver got anything right: `graph-shortest-path` solves 2 of 32 tasks of `resistor-network`, where a single chain of resistors is also a path. Up to 10% counts as luck, and from 50% the newer package is refused. In between it loses that share of its novelty.

## What we take from it

- It makes copying more work, but doesn't end it. Whoever stores the same task in a really different structure gets through, and a language model can do that in minutes.
- It only knows tasks that somebody submitted earlier, and only if `solve()` works from `meta`. A solver that reads the prompt can't be tried, because we hand over an empty one: otherwise an early package could watch for the words of tasks that others publish later.
- An early package could still carry solvers for tasks it expects from others, if their data looks like its own. That would hurt them without paying the author.

**Limits:** we wrote the disguises, the rewrites and the honest environments ourselves. Two disguises and two of the layouts were added after looking at earlier runs, so the test isn't blind. This run used the same harness as the validator, without Docker.

```bash
python experiments/cross_solve/measure.py    # needs Docker; --insecure runs without it
```
