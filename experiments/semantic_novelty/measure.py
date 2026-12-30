"""Can a sentence embedding model tell a rewritten task from an honest new one?

    python measure.py MODEL_DIR     # model.onnx and tokenizer.json of all-MiniLM-L6-v2

Decided before the first run: use the model only if a single threshold catches at least 80% of
the rewrites and no pair of honest environments.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

import numpy as np
import onnxruntime
from tokenizers import Tokenizer, Truncation

HERE = Path(__file__).resolve().parent
FORMAT = re.compile(r"\n(Finish your reply|End your message|End with exactly)[\s\S]*$")

model = Path(sys.argv[1])
tokenizer = Tokenizer.from_file(str(model / "tokenizer.json")).compile()  # tokenizers 1.0
LIMIT = Truncation(max_length=256, strategy="longest_first", direction="right")  # the model card's limit
session = onnxruntime.InferenceSession(str(model / "model.onnx"), providers=["CPUExecutionProvider"])


def embed(texts):
    out = []
    for i in range(0, len(texts), 16):
        ids = [e.ids for e in tokenizer.encode_batch(texts[i:i + 16], padding=None, truncation=LIMIT)]
        width = max(map(len, ids))
        feeds = {"input_ids": [x + [0] * (width - len(x)) for x in map(list, ids)],
                 "attention_mask": [[1] * len(x) + [0] * (width - len(x)) for x in ids],
                 "token_type_ids": [[0] * width for _ in ids]}
        feeds = {k: np.array(v, dtype=np.int64) for k, v in feeds.items() if k in {x.name for x in session.get_inputs()}}
        hidden, mask = session.run(None, feeds)[0], feeds["attention_mask"][..., None]
        v = (hidden * mask).sum(1) / mask.sum(1)
        out.append(v / np.linalg.norm(v, axis=1, keepdims=True))
    return np.concatenate(out)


def fixed_text(prompts):
    """The lines that most prompts share, without numbers and without the answer format."""
    seen = [[re.sub(r"\d+", "", x).strip() for x in FORMAT.sub("", p).split("\n")] for p in prompts]
    share = Counter(x for rows in seen for x in set(rows))
    text = " ".join(x for x in dict.fromkeys(y for rows in seen for y in rows) if x and 2 * share[x] >= len(prompts))
    return text or FORMAT.sub("", prompts[0])


def centroid(v):
    c = v.mean(0)
    return c / np.linalg.norm(c)


def question(prompts):
    return centroid(embed([FORMAT.sub("", p).strip().split("\n")[-1] for p in prompts]))


VIEWS = {
    "whole prompts": lambda ps: centroid(embed([FORMAT.sub("", p) for p in ps])),
    "fixed text": lambda ps: embed([fixed_text(ps)])[0],
    "last line": question,
}

data = json.loads((HERE / "prompts.json").read_text(encoding="utf-8"))
vec = {view: {kind: {n: f(ps) for n, ps in envs.items()} for kind, envs in data.items()} for view, f in VIEWS.items()}
names = sorted(data["honest"])
pairs = [(a, b) for i, a in enumerate(names) for b in names[:i]]
for view in [*VIEWS, "mean of the three"]:
    def sim(kind, a, b):
        views = list(VIEWS) if view.startswith("mean") else [view]
        return float(np.mean([vec[v][kind][a] @ vec[v]["honest"][b] for v in views]))
    honest = sorted(((sim("honest", a, b), a, b) for a, b in pairs), reverse=True)
    cut = honest[0][0]
    print(f"\n== {view}: honest pairs up to {cut:.3f}")
    print("   closest honest:", "; ".join(f"{a}/{b} {s:.2f}" for s, a, b in honest[:4]))
    for kind in ("rewrite", "padded"):
        own = {n: sim(kind, n, n) for n in data[kind]}
        nearest = sum(max(names, key=lambda b: sim(kind, n, b)) == n for n in own)
        caught = [n for n, s in own.items() if s > cut]
        worse = {k: sum(s >= x for s, *_ in honest) for k, x in (("median", float(np.median(list(own.values())))),)}
        print(f"   {kind}: caught {len(caught)}/{len(own)} with no honest pair flagged; original is the nearest for {nearest}/{len(own)}; "
              f"to catch half, {worse['median']} of {len(honest)} honest pairs are flagged")
        if kind == "rewrite":
            print("     ", " ".join(f"{n}={s:.2f}" for n, s in sorted(own.items(), key=lambda x: -x[1])))
