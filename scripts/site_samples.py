"""Writes the sample tasks of the website: three per environment of ours, with their answers.

    python scripts/site_samples.py

It runs the environments directly, so it is only for packages in this repository. Run it again after changing one.
"""

import hashlib
import json
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from gymforge.export.episode import load_package  # noqa: E402

OUT = ROOT / "gymforge/export/site/assets/samples.js"
FOLDERS = [*sorted((ROOT / "envs").iterdir()), ROOT / "examples/forged/resistor-network",
           ROOT / "examples/regex-synthesis", ROOT / "adversaries/anagram_checker"]


def circuit(edges, a="A", b="B"):
    """Nested series ("s") and parallel ("p") groups between two points, or None if it is neither."""
    parts = [(e["u"], e["v"], e["ohms"]) for e in edges]

    def join(kind, x, y):
        flat = []
        for z in (x, y):
            flat += z[kind] if isinstance(z, dict) and kind in z else [z]
        return {kind: flat}

    while len(parts) > 1:
        for i, j in ((i, j) for i in range(len(parts)) for j in range(i)):
            (u, v, x), (p, q, y) = parts[j], parts[i]
            if {u, v} == {p, q}:
                new = (u, v, join("p", x, y))
            else:
                shared = ({u, v} & {p, q}) - {a, b}
                if not shared or sum(shared <= {m, n} for m, n, _ in parts) != 2:
                    continue
                mid = shared.pop()
                start, end = (u if v == mid else v), (q if p == mid else p)
                new = (start, end, join("s", x, y))
            parts = [e for k, e in enumerate(parts) if k not in (i, j)] + [new]
            break
        else:
            return None
    return parts[0][2]


def rows(tree):
    if not isinstance(tree, dict):
        return 1
    return sum(map(rows, tree["p"])) if "p" in tree else max(map(rows, tree["s"]))


def sample(folder):
    package, env = load_package(folder), runpy.run_path(str(folder / "env.py"))
    tasks = []
    for level in range(3):
        for seed in range(7, 400):
            task = env["generate"](seed, level)
            fig = circuit(task["meta"]["edges"]) if folder.name == "resistor-network" else None
            if folder.name != "resistor-network" or (fig and rows(fig) <= 3):  # a drawing that fits
                break
        answer = env["solve"](task)
        assert env["verify"](task, answer) == 1.0, folder
        row = {"level": level + 1, "prompt": task["prompt"], "answer": answer}
        if fig:
            row["circuit"] = fig
        if folder.name == "regex-synthesis":
            row["regex"] = {k: task["meta"][k] for k in ("match", "reject", "limit")}
        tasks.append(row)
    return hashlib.sha256(package.files["env.py"]).hexdigest()[:16], {"name": package.manifest.name, "src": folder.relative_to(ROOT).as_posix(), "tasks": tasks}


def main():
    data = dict(sample(f) for f in FOLDERS if (f / "env.py").exists())
    OUT.write_text("window.GF_SAMPLES=" + json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + ";\n",
                   encoding="utf-8", newline="\n")
    print(len(data), "environments,", OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
