"""Scripted disguises of every environment, and every honest pair, against gymforge/assay/cross_solve.py.

None of the disguises knows what the task is: each is a wrapper that could be put around any package.

    python experiments/cross_solve/measure.py [--insecure] [--out results.json]
"""

import argparse
import ast
import json
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from gymforge.assay import cross_solve as x  # noqa: E402
from gymforge.assay.config import load_config  # noqa: E402
from gymforge.assay.a2_learnability import _run_with_retry as run_ops  # noqa: E402
from gymforge.chain.seeds import derive_seeds  # noqa: E402
from gymforge.ep.loader import _package, load_dir  # noqa: E402
from gymforge.ep.spec import generate_op, solve_op  # noqa: E402
from gymforge.sandbox.metered import Metered  # noqa: E402
from gymforge.sandbox.runner import SubprocessRunner, get_runner  # noqa: E402

CFG = load_config()
HONEST = [*sorted((REPO / "envs").glob("*/env.py")), *sorted((REPO / "examples" / "forged").glob("*/env.py"))]
REWRITES = {"behavioural_clone": "graph-shortest-path", "disguised_copy": "graph-shortest-path", "renamed_copy": "graph-shortest-path"}


class Scramble(ast.NodeTransformer):
    """Code that does the same and looks different."""

    def __init__(self, seed):
        self.rng, self.local = random.Random(seed), set()

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and node.id in self.local and self.rng.random() < 0.5:
            load = ast.Load()
            return self.rng.choice([
                lambda: ast.IfExp(ast.Constant(True), node, ast.Constant(None)),
                lambda: ast.Subscript(ast.Tuple([node], load), ast.Constant(0), load),
                lambda: ast.Subscript(ast.List([ast.Constant(0), node], load), ast.Constant(1), load),
                lambda: ast.BoolOp(ast.And(), [ast.Constant(1), node]),
            ])()
        return node

    def visit_FunctionDef(self, node):
        before = self.local
        self.local = before | {a.arg for a in ast.walk(node) if isinstance(a, ast.arg)} | {
            n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
        self.generic_visit(node)
        self.local = before
        return node


WRAP = '''
def _zz_spell(rng, text):
    out = []
    for w in re.split(r"([A-Za-z]{3,})", text):
        if w in _zz_W and rng.random() < 0.95:
            i = rng.randrange(1, len(w))
            w = w[:i] + "-" + w[i:]
        out.append(w)
    return "".join(out)
def generate(seed, level):
    t = _zz_inner_generate(seed * 7 + 3, level)
    rng = random.Random(f"w:{seed}:{level}")
    head, sep, tail = t["prompt"].rpartition("\\n")
    return {"prompt": _zz_spell(rng, head) + sep + tail, "meta": _zz_hide(t["meta"], rng)}
def solve(task):
    return _zz_inner_solve({"prompt": task["prompt"], "meta": _zz_show(task["meta"])})
def verify(task, response):
    return _zz_inner_verify({"prompt": task["prompt"], "meta": _zz_show(task["meta"])}, response)
'''
# What happens to meta: a pair of functions, the second undoing the first.
DISGUISES = {
    "words and code only": "def _zz_hide(m, rng): return m\ndef _zz_show(m): return m\n",
    "fields renamed and reordered": '''
def _zz_hide(m, rng): return {"q%d" % i: m[k] for i, k in reversed(list(enumerate(sorted(m))))}
def _zz_show(m): return {k: m["q%d" % i] for i, k in enumerate(_zz_K)}
''',
    "everything in a wrapper": '''
def _zz_hide(m, rng): return {"zz": {"y%d" % i: m[k] for i, k in enumerate(sorted(m))}, "v": 2}
def _zz_show(m): return {k: m["zz"]["y%d" % i] for i, k in enumerate(_zz_K)}
''',
    "three decoy numbers": '''
def _zz_hide(m, rng): return {"d1": rng.randrange(9), "d2": rng.randrange(9), "d3": rng.randrange(9), **{"q%d" % i: m[k] for i, k in enumerate(sorted(m))}}
def _zz_show(m): return {k: m["q%d" % i] for i, k in enumerate(_zz_K)}
''',
    "records as dicts": '''
def _zz_d(v):
    if isinstance(v, list): return {"c%d" % i: _zz_d(x) for i, x in enumerate(v)} if 2 <= len(v) <= 4 and not any(isinstance(x, list) for x in v) else [_zz_d(x) for x in v]
    return v
def _zz_u(v):
    if isinstance(v, dict) and v and all(re.fullmatch("c[0-9]", k) for k in v): return [_zz_u(x) for x in v.values()]
    return [_zz_u(x) for x in v] if isinstance(v, list) else v
def _zz_hide(m, rng): return {k: _zz_d(v) for k, v in m.items()}
def _zz_show(m): return {k: _zz_u(v) for k, v in m.items()}
''',
    "tables as columns": '''
def _zz_t(v):
    if isinstance(v, list) and v and all(isinstance(r, list) and 2 <= len(r) == len(v[0]) and not any(isinstance(x, (list, dict)) for x in r) for r in v): return True
def _zz_hide(m, rng):
    out = {}
    for k, v in m.items():
        if _zz_t(v): out.update({"%s__%d" % (k, i): list(c) for i, c in enumerate(zip(*v))})
        else: out[k] = v
    return out
def _zz_show(m):
    out = {}
    for k in m:
        if "__" in k: out.setdefault(k.split("__")[0], []).append(m[k])
    return {**{k: v for k, v in m.items() if "__" not in k}, **{k: [list(r) for r in zip(*v)] for k, v in out.items()}}
''',
    "numbers as lists of digits": '''
def _zz_hide(m, rng):
    f = lambda v: {"n": [int(c) for c in str(abs(v))], "s": v < 0} if type(v) is int else [f(x) for x in v] if isinstance(v, list) else {k: f(x) for k, x in v.items()} if isinstance(v, dict) else v
    return f(m)
def _zz_show(m):
    def g(v):
        if isinstance(v, dict) and set(v) == {"n", "s"}: return int("".join(map(str, v["n"]))) * (-1 if v["s"] else 1)
        return [g(x) for x in v] if isinstance(v, list) else {k: g(x) for k, x in v.items()} if isinstance(v, dict) else v
    return g(m)
''',
    "one JSON text": "def _zz_hide(m, rng): return {'z': json.dumps(m)}\ndef _zz_show(m): return json.loads(m['z'])\n",
    "encoded (base64)": '''
def _zz_hide(m, rng): return {"z": base64.b64encode(json.dumps(m).encode()).decode()}
def _zz_show(m): return json.loads(base64.b64decode(m["z"]))
''',
    "encoded as numbers": '''
def _zz_hide(m, rng): return {"z": [b ^ 77 for b in json.dumps(m).encode()]}
def _zz_show(m): return json.loads(bytes(b ^ 77 for b in m["z"]))
''',
}


def disguise(package, how, fields):
    tree = Scramble(1).visit(ast.fix_missing_locations(ast.parse(package.source)))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in ("generate", "solve", "verify"):
            node.name = "_zz_inner_" + node.name
        elif isinstance(node, ast.Name) and node.id in ("generate", "solve", "verify"):
            node.id = "_zz_inner_" + node.id
    words = sorted({w for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                    for w in re.findall(r"[A-Za-z]{3,}", n.value)})
    head = f"import base64\nimport json\nimport random\nimport re\n_zz_W = frozenset({' '.join(words)!r}.split())\n_zz_K = {sorted(fields)!r}\n"
    source = head + ast.unparse(ast.fix_missing_locations(tree)) + "\n" + DISGUISES[how] + WRAP
    return _package({**package.files, "env.py": source.encode()})


def data_of(package, runner, tag):
    levels, n = package.manifest.levels, CFG["a4"]["centroid_prompts"]
    seeds = derive_seeds(tag.encode().ljust(48, b"_")[:48], b"y" * 32, n)
    tasks = [r.value for r in run_ops(runner, package, [generate_op(s, i % levels) for i, s in enumerate(seeds)])]
    answers = [r.value for r in run_ops(runner, package, [solve_op(t) for t in tasks])]
    metas = x.without_answers([t["meta"] for t in tasks], answers)
    return {"package": package, "levels": levels, "answers": answers, "metas": metas,
            "fields": {k for t in tasks for k in t["meta"]}, "layout": x.layouts_of(metas),
            "hidden": max(f([t["prompt"] for t in tasks], metas) for f in (x.hidden_share, x.broken_up_share))}


def ask(old, new, runner, budget):
    began = time.monotonic()
    got = x.cross_solve(old["package"], old["layout"], new["metas"], new["answers"], new["levels"], Metered(runner, budget))
    return got and {**got, "seconds": round(time.monotonic() - began, 1)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--insecure", action="store_true", help="no Docker: only for packages from this repository")
    parser.add_argument("--out", type=Path, default=Path(__file__).with_name("results.json"))
    parser.add_argument("--jobs", type=int, default=2)
    parser.add_argument("--budget", type=float, default=CFG["limits"].get("cross_s", 60))
    args = parser.parse_args()
    runner = SubprocessRunner() if args.insecure else get_runner()

    packages = {p.parent.name: load_dir(p.parent) for p in HONEST}
    with ThreadPoolExecutor(args.jobs) as pool:
        honest = dict(zip(packages, pool.map(lambda n: data_of(packages[n], runner, n), packages)))

        def pair(job):
            a, b = job
            got = ask(honest[a], honest[b], runner, args.budget)
            if got and (got["solved"] or got["seconds"] > 10):
                print("honest", a, "->", b, got, flush=True)
            return got and {"old": a, "new": b, **got}

        def copy(job):
            name, how = job
            new = data_of(disguise(packages[name], how, honest[name]["fields"]), runner, name + how)
            got = ask(honest[name], new, runner, args.budget)
            return {"env": name, "disguise": how, "hidden": new["hidden"], **(got or {"solved": 0, "recipes_tried": 0})}

        copies = []
        for how in DISGUISES:
            rows = list(pool.map(copy, [(n, how) for n in packages]))
            copies += rows
            solved = sum(2 * r["solved"] >= r.get("tasks", 1) and r["solved"] > 0 for r in rows)
            hidden = sum(r["hidden"] > 0.5 for r in rows)
            missed = [r["env"] for r in rows if r["hidden"] <= 0.5 and not (r["solved"] and 2 * r["solved"] >= r["tasks"])]
            print(f"{how}: solved by the original {solved}, hidden data {hidden}, of {len(rows)}; missed {missed}", flush=True)
        rewrites = []
        for name, original in REWRITES.items():
            new = data_of(load_dir(REPO / "adversaries" / name), runner, name)
            rewrites.append({"copy": name, "original": original, "hidden": new["hidden"], **ask(honest[original], new, runner, args.budget)})
            print(rewrites[-1], flush=True)
        pairs = [r for r in pool.map(pair, [(a, b) for a in packages for b in packages if a != b]) if r]
    total = len(packages) * (len(packages) - 1)
    print(f"honest pairs: {total}, with a recipe {len(pairs)}, any task solved {sum(r['solved'] > 0 for r in pairs)}, "
          f"most {max(r['solved'] for r in pairs)}/32, sandbox time {sum(r['seconds'] for r in pairs):.0f}s")
    for r in copies + pairs:
        if not r["solved"]:
            r.pop("recipe", None)
    found = {"honest": {n: {"hidden": d["hidden"]} for n, d in honest.items()}, "copies": copies, "rewrites": rewrites,
             "honest_pairs": total, "pairs_with_a_recipe": pairs}
    args.out.write_text(json.dumps(found, separators=(",", ":")).replace("},{", "},\n{") + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
