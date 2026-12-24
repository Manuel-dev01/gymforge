"""Dump the pool as a Hugging Face dataset of tasks (parquet), ready to upload.

    data/train-00000.parquet    prompt, reference answer, seed and meta
    data/sealed-00000.parquet   prompts alone, for evaluation
    README.md                   dataset card
    ../<name>.sealed-key.jsonl  seeds and answers of the sealed split: do NOT upload

Packages are public, so whoever knows a seed can regenerate its task and solve() it.
Train seeds follow from the package and are therefore reproducible. Sealed seeds come
from a secret, and neither they nor ``meta`` are published. The card carries the hash
of the key file, so that the key can be opened later and shown to be the original.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

from gymforge.ep.spec import Package, generate_op, solve_op, verify_op
from gymforge.export.episode import EpisodeError, Episodes, content_id
from gymforge.sandbox.base import Runner

SPLITS = ("train", "sealed")
_LICENSES = {"MIT": "mit", "Apache-2.0": "apache-2.0", "CC0-1.0": "cc0-1.0"}


def seeds_for(split: str, ep: str, level: int, n: int, secret: bytes = b"") -> list[int]:
    head = b"gymforge-dataset\0" + split.encode() + b"\0" + secret + ep.encode() + bytes([level])
    return [int.from_bytes(hashlib.sha256(head + i.to_bytes(4, "big")).digest()[:8], "big") for i in range(n)]


def rows_of(
    package: Package, runner: Runner, split: str, per_level: int, secret: bytes = b"",
    exclude: Iterable[str] = (),
) -> list[dict[str, Any]]:
    """Complete rows, answers included. Every reference is checked by the EP's own verifier.

    Drops repeated prompts, and those in ``exclude``: easy levels have few distinct tasks.
    """
    episodes, manifest, ep = Episodes(package, runner), package.manifest, content_id(package)
    plan = [(lv, s) for lv in range(manifest.levels) for s in seeds_for(split, ep, lv, per_level, secret)]

    def ok(results, what):
        for (level, seed), r in zip(plan, results):
            if not r.ok:
                raise EpisodeError(f"{manifest.name}: {what} failed at seed {seed} level {level}: {r.error}")
        return [r.value for r in results]

    tasks = ok(episodes.run([generate_op(s, lv) for lv, s in plan]), "generate")
    answers = ok(episodes.run([solve_op(t) for t in tasks]), "solve")
    scores = ok(episodes.run([verify_op(t, a) for t, a in zip(tasks, answers)]), "verify")
    out, seen = [], set(exclude)
    for (level, seed), task, answer, score in zip(plan, tasks, answers, scores):
        if score < 0.5:
            raise EpisodeError(f"{manifest.name}: the reference fails at seed {seed} level {level}")
        if task["prompt"] in seen:
            continue
        seen.add(task["prompt"])
        out.append({
            "id": hashlib.sha256(f"{ep}/{level}/{seed}/{secret.hex()}".encode()).hexdigest()[:16],
            "env": manifest.name, "env_version": manifest.version, "package_sha256": ep,
            "skill_tags": list(manifest.skill_tags), "level": level, "levels": manifest.levels,
            "answer_mode": manifest.answer_mode, "license": manifest.license,
            "prompt": task["prompt"], "answer": answer, "seed": str(seed), "meta": json.dumps(task["meta"]),
        })
    return out


SECRET_COLUMNS = ("answer", "seed", "meta")


def _schema(split: str):
    import pyarrow as pa

    text, small = pa.string(), pa.int32()
    columns = [("id", text), ("env", text), ("env_version", text), ("package_sha256", text),
               ("skill_tags", pa.list_(text)), ("level", small), ("levels", small), ("answer_mode", text),
               ("license", text), ("prompt", text)]
    if split == "train":
        columns += [(c, text) for c in SECRET_COLUMNS]  # a seed does not fit into a signed 64-bit integer
    return pa.schema(columns)


def _card(name: str, counts: dict[str, int], envs: list[Package], key_hash: str) -> str:
    skills = sorted({t for p in envs for t in p.manifest.skill_tags})
    licenses = sorted({p.manifest.license for p in envs})
    size = "n<1K" if sum(counts.values()) < 1000 else "1K<n<10K" if sum(counts.values()) < 10_000 else "10K<n<100K"
    table = "\n".join(
        f"| {p.manifest.name} | {p.manifest.levels} | {', '.join(p.manifest.skill_tags)} | {p.manifest.license} |"
        for p in envs
    )
    return f"""---
pretty_name: {name}
license: {_LICENSES.get(licenses[0], "other") if len(licenses) == 1 else "other"}
language: [en]
task_categories: [text-generation, question-answering]
tags: [reinforcement-learning, rl-environments, reasoning, synthetic, bittensor]
size_categories: [{size}]
configs:
  - config_name: default
    data_files:
      - {{split: train, path: data/train-*.parquet}}
      - {{split: sealed, path: data/sealed-*.parquet}}
---

# {name}

{sum(counts.values())} tasks from {len(envs)} verifiable environments of [Gymforge](https://github.com/Manuel-dev01/gymforge),
a Bittensor subnet that pays miners for building environments and other miners for breaking them.
Every environment passed the subnet's checks for determinism, soundness and novelty. Every task was
generated by code, and its reference answer accepted by the environment's own verifier.

| split | tasks | columns |
|---|---|---|
| train | {counts["train"]} | prompt, reference answer, seed, meta |
| sealed | {counts["sealed"]} | prompt only |

- `level` runs from 0 (easiest) to `levels - 1`.
- `answer_mode` "unique" has one right answer; for "verifier" the reference is one of several.
- Score a response with the environment's `verify(task, response)`, not by comparing strings.
- `package_sha256` identifies the environment's code; `seed` and `level` regenerate a train task from it.

**The sealed split** has no answers and no seeds, because a seed is enough to recompute the answer.
SHA-256 of its key file: `{key_hash}`.

Skills: {", ".join(skills)}.

| environment | levels | skills | license |
|---|---|---|---|
{table}
"""


def dump(
    packages: list[Package], out: Path, runner: Runner, *, name: str = "Gymforge-1k",
    train_per_level: int = 3, sealed_per_level: int = 1, secret: bytes | None = None,
) -> dict[str, int]:
    """Write the dataset to ``out`` and its key next to it. Returns rows per split."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    if not packages:
        raise ValueError("no packages to export")
    packages = sorted(packages, key=lambda p: (p.manifest.name, content_id(p)))
    secret = secrets.token_bytes(32) if secret is None else secret

    def both(package: Package) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        train = rows_of(package, runner, "train", train_per_level)
        return train, rows_of(package, runner, "sealed", sealed_per_level, secret, [r["prompt"] for r in train])

    with ThreadPoolExecutor(3) as pool:
        made = list(pool.map(both, packages))
    rows = {split: [r for pair in made for r in pair[i]] for i, split in enumerate(SPLITS)}

    (out / "data").mkdir(parents=True, exist_ok=True)
    for split in SPLITS:
        table = pa.Table.from_pylist(
            [{c: r[c] for c in _schema(split).names} for r in rows[split]], schema=_schema(split)
        )
        pq.write_table(table, out / "data" / f"{split}-00000.parquet")
    key = "".join(json.dumps({c: r[c] for c in ("id", *SECRET_COLUMNS)}, sort_keys=True) + "\n" for r in rows["sealed"])
    out.with_name(f"{out.name}.sealed-key.jsonl").write_text(key, encoding="utf-8", newline="\n")
    counts = {s: len(rows[s]) for s in SPLITS}
    card = _card(name, counts, packages, hashlib.sha256(key.encode()).hexdigest())
    (out / "README.md").write_text(card, encoding="utf-8", newline="\n")
    return counts
