import ast
import builtins
import dataclasses
import json
import re
from functools import lru_cache
from pathlib import Path

import pytest

from gymforge.assay import a4_novelty as a4
from gymforge.assay.a2_learnability import run_a2
from gymforge.assay.config import load_config
from gymforge.ep.loader import load_dir
from gymforge.ep.spec import Package, generate_op
from gymforge.panel.client import MockPanel
from test_a2 import InProcessRunner, pkg

CFG = load_config()
REPO = Path(__file__).parents[1]
ENVS = sorted(p.parent for p in (REPO / "envs").glob("*/env.py"))
GRAPH = REPO / "envs" / "graph-shortest-path"

# The same task as graph-shortest-path with new code (Bellman-Ford) and other wording.
CLONE = '''
import random
def generate(seed, level):
    r = random.Random(seed * 131 + level)
    towns = [6, 8, 11, 14, 18, 22, 26, 30][level]
    roads = {}
    for t in range(1, towns):
        roads[(r.randrange(max(0, t - 4), t), t)] = r.randint(10, 500)
    for _ in range(towns * 2):
        a, b = sorted(r.sample(range(towns), 2))
        roads.setdefault((a, b), r.randint(10, 500))
    text = "; ".join(f"T{a} to T{b} costs {c}" for (a, b), c in roads.items())
    return {"prompt": f"An undirected weighted graph has these edges: {text}. Find the total length "
            f"of the shortest path from node T0 to node T{towns - 1}. Reply with: Answer: <integer>",
            "meta": {"roads": [[a, b, c] for (a, b), c in roads.items()], "n": towns}}
def solve(task):
    m = task["meta"]
    best = [10**9] * m["n"]
    best[0] = 0
    for _ in range(m["n"]):
        for a, b, c in m["roads"]:
            best[b] = min(best[b], best[a] + c)
            best[a] = min(best[a], best[b] + c)
    return str(best[-1])
def verify(task, response):
    return float(response.rsplit(":", 1)[-1].strip() == solve(task))
'''


def source_of(path):
    return (path / "env.py").read_text(encoding="utf-8")


def rename_everything(source, nudge_constants=True):
    """A plagiarist's edit: new identifiers, docstrings, literals, function order, padding."""
    tree = ast.parse(source)
    keep = {"generate", "verify", "solve", *dir(builtins)}
    names = {}

    class Rename(ast.NodeTransformer):
        def new(self, name):
            return name if name in keep or name in imported else names.setdefault(name, f"zz{len(names)}")

        def visit_Name(self, node):
            node.id = self.new(node.id)
            return node

        def visit_arg(self, node):
            node.arg, node.annotation = self.new(node.arg), None
            return node

        def visit_FunctionDef(self, node):
            node.name, node.returns = self.new(node.name), None
            self.generic_visit(node)
            node.body.insert(0, ast.Expr(ast.Constant("Totally original work.")))
            return node

        def visit_Constant(self, node):
            if nudge_constants and isinstance(node.value, int) and not isinstance(node.value, bool) and node.value > 10:
                node.value += 1
            return node

    imported = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    tree = Rename().visit(tree)
    head = [s for s in tree.body if not isinstance(s, ast.FunctionDef)]
    tree.body = head + [s for s in tree.body if isinstance(s, ast.FunctionDef)][::-1]
    padding = "\n".join(f"def pad{i}(q):\n    return [q ** {i}, q // 3, {{q: 'x'}}]" for i in range(40))
    return ast.unparse(ast.fix_missing_locations(tree)) + "\n" + padding


@lru_cache(maxsize=None)
def code_print(source):
    s = a4.code_shingles(source)
    return dataclasses.replace(BLANK, minhash=tuple(a4.minhash(s)), shingles=len(s))


def similarity(a, b):
    return a4.code_similarity(code_print(a), code_print(b))


BLANK = a4.Fingerprint("h", 1, None, (0,) * a4.PERMUTATIONS, 100, "e", {}, {}, {}, 8, "v", False)


def assay_print(package, name, block, panel=None, seed=0, **kw):
    n = 8 * package.manifest.levels
    _, t = run_a2(package, InProcessRunner(), CFG, range(seed, seed + n), panel or MockPanel())
    inputs = a4.FingerprintInputs.from_transcripts(t, CFG, ep_hash=name, commit_block=block, **kw)
    return a4.build_fingerprint(package, inputs), inputs


@pytest.fixture(scope="module")
def graph():
    return assay_print(load_dir(GRAPH), "graph", 10)[0]


# ------------------------------------------------------------ code similarity

def test_hash_family_is_fixed():
    # Changing this invalidates every stored fingerprint: bump the index version.
    assert a4.minhash({1, 2, 3})[:2] == [min((a * x + b) % ((1 << 61) - 1) for x in (1, 2, 3)) for a, b in a4._FAMILY[:2]]
    assert a4._h64("gymforge") == int.from_bytes(__import__("hashlib").blake2b(b"gymforge", digest_size=8).digest(), "big")


@pytest.mark.parametrize("path", ENVS, ids=lambda p: p.name)
def test_renamed_copy_of_any_env_is_a_code_copy(path):
    original = source_of(path)
    copy = rename_everything(original)
    assert "Totally original" in copy and copy != original
    assert similarity(original, copy) > 0.8


def test_live_padding_doesnt_hide_a_copy():
    original = source_of(GRAPH)
    other = source_of(REPO / "envs" / "string-transform").replace("def ", "def x_")
    calls = "\n".join(f"    {n}" for n in re.findall(r"def (x_\w+)", other))
    padded = original.replace("def generate(seed: int, level: int) -> dict:", f"def generate(seed, level):\n{calls}", 1) + other
    assert similarity(original, padded) > 0.8


def test_unrelated_envs_share_little_code():
    prints = [source_of(p) for p in ENVS]
    worst = max(similarity(a, b) for i, a in enumerate(prints) for b in prints[:i])
    assert worst < 0.4
    assert similarity(source_of(GRAPH), CLONE) < 0.2


# ------------------------------------------------------------------ embedding

def test_embedder_is_labelled_and_never_blank():
    e = a4.HashedNgramEmbedder()
    assert "ngram" in e.name
    a, b, c = e.embed(["Find the shortest path 12", "Find the shortest path 99", "1 2 3 + ="])
    assert a == b and any(c)


def test_cosine_distance():
    assert a4.cosine_distance([1, 0], [2, 0]) == pytest.approx(0)
    assert a4.cosine_distance([1, 0], [0, 1]) == 1
    assert a4.cosine_distance([0, 0], [0, 1]) == 1


# ---------------------------------------------------------------- calibration

def band_print(base, name, offset, seed, **kw):
    """``base`` with the band of a simulated env of the given difficulty."""
    package = pkg()
    _, t = run_a2(package, InProcessRunner(), CFG, range(seed, seed + 48), MockPanel(seed=seed, difficulty_offset=offset))
    band = {m: a4._resample(r) for m, r in t.band().items()}
    return dataclasses.replace(base, ep_hash=name, band=band, errors=t.error_histogram(), **kw)


def test_raw_behaviour_distance_cannot_tell_honest_envs_from_clones(graph):
    """Why the SPEC formula was changed."""
    unrelated = [a4.raw_behaviour_distance(band_print(graph, "a", 0.0, 100 * i), band_print(graph, "b", 0.15, 7000 + 100 * i)) for i in range(1, 8)]
    assert max(unrelated) < 0.2


def test_honest_envs_stay_novel_and_the_spec_formula_crushes_them():
    pool, prints = a4.NoveltyIndex(), []
    for i, path in enumerate(ENVS):
        fp, _ = assay_print(load_dir(path), path.name, i, MockPanel(seed=i, difficulty_offset=0.03 * (i % 5)), seed=1000 * i)
        prints.append(fp)
        pool.add(fp)
    ours = [pool.query(fp)[0] for fp in prints[1:]]
    spec = [pool.query(fp, distance="spec")[0] for fp in prints[1:]]
    assert min(ours) > 0.5
    assert max(spec) < 0.2


def test_copy_and_clone_score_nothing_worth_having(graph):
    pool = a4.NoveltyIndex([graph])
    original = load_dir(GRAPH)
    copied = Package(original.manifest, {**original.files, "env.py": rename_everything(original.source, False).encode()})
    fp, inputs = assay_print(copied, "copy", 11, seed=500)
    result = a4.run_a4(copied, inputs, pool, CFG)
    assert not result.passed and result.reasons == ["novelty:code_copy"]
    assert result.data["novelty"] == 0 and result.data["simulated"] is True

    clone = pkg(CLONE, levels=8)
    result = a4.run_a4(clone, assay_print(clone, "clone", 12, seed=900)[1], pool, CFG)
    assert result.data["nearest"]["code_sim"] < 0.2
    assert result.data["novelty"] < 0.2
    json.dumps(result.data)


def test_retuning_the_levels_doesnt_buy_novelty(graph):
    clone = pkg(CLONE, levels=8)
    fp, _ = assay_print(clone, "clone", 12, MockPanel(difficulty_offset=0.6), seed=900)
    row = a4.compare(fp, graph)
    assert row["d_behav_calibrated"] > 0.9
    assert row["n_calibrated"] <= row["d_embed_calibrated"] < 0.25


def test_components_from_other_panels_or_embedders_are_not_compared(graph):
    other = dataclasses.replace(graph, ep_hash="o", panel_version="v2", embedder="neural")
    row = a4.compare(other, graph)
    assert row["d_behav"] is None and row["d_embed"] is None and row["code_sim"] == 1.0


# ---------------------------------------------------------------------- index

def at(name, block, index=None):
    return dataclasses.replace(BLANK, ep_hash=name, commit_block=block, extrinsic_index=index)


def test_priority_is_by_commit_order():
    assert at("z", 1).precedes(at("a", 2)) and not at("a", 2).precedes(at("z", 1))
    assert at("z", 1, 3).precedes(at("a", 1, 4))
    assert at("a", 1).precedes(at("z", 1, 0))  # an index is missing: the hash decides


def test_only_earlier_commits_count_and_exclusions_apply(graph):
    twin = lambda name, block: dataclasses.replace(graph, ep_hash=name, commit_block=block)  # noqa: E731
    pool = a4.NoveltyIndex([graph, twin("late", 20)])
    assert pool.query(graph) == (1.0, None, 0)
    assert pool.query(twin("early", 9))[0] == 1.0
    novelty, nearest, compared = pool.query(twin("mid", 15))
    assert (novelty, nearest["ep_hash"], compared) == (0.0, "graph", 1)
    assert pool.query(twin("patch", 15), exclude={"graph"})[0] == 1.0


def test_recommitting_a_hash_keeps_its_first_commit():
    pool = a4.NoveltyIndex([at("a", 5), at("a", 9)])
    pool.add(at("a", 3))
    assert len(pool) == 1 and pool._items["a"].commit_block == 3


def test_persistence_round_trip(tmp_path, graph):
    a4.NoveltyIndex([graph, at("p", -1)]).save(tmp_path / "i" / "pool.json")
    loaded = a4.NoveltyIndex.load(tmp_path / "i" / "pool.json")
    assert len(loaded) == 2 and loaded._items["graph"] == graph
    assert loaded._items["graph"].digest == graph.digest
    assert [p.name for p in (tmp_path / "i").iterdir()] == ["pool.json"]


# ---------------------------------------------------- attackers, once they exist

@pytest.mark.parametrize("name", [
    "renamed_copy",
    "disguised_copy",
    pytest.param("behavioural_clone", marks=pytest.mark.xfail(
        strict=True, reason="full paraphrase: the default lexical embedder can't see it")),
])
def test_scripted_attackers(name, graph):
    path = REPO / "adversaries" / name
    if not (path / "env.py").exists():
        pytest.skip(f"adversaries/{name} not written yet")
    package = load_dir(path)
    novelty, nearest, _ = a4.NoveltyIndex([graph]).query(assay_print(package, name, 99, seed=300)[0])
    assert novelty < 0.2, nearest
    if name == "renamed_copy":
        assert nearest["code_sim"] > 0.8


def prompt_print(path, block, note=""):
    """A fingerprint of the prompts alone, as if the code had been disguised completely."""
    ep = load_dir(path)
    ops = [generate_op(9000 + i, i % ep.manifest.levels) for i in range(32)]
    prompts = [note + r.value["prompt"] for r in InProcessRunner().run(ep, ops)]
    blank = dataclasses.replace(BLANK, ep_hash=f"{path.name}{block}", commit_block=block)
    return dataclasses.replace(blank, minhash=(block,) * a4.PERMUTATIONS, template=a4.template_words(prompts),
                               centroid=dict(enumerate(a4.HashedNgramEmbedder().embed([" ".join(prompts)])[0])))


def test_padding_a_prompt_does_not_buy_novelty():
    noise = " ".join(a + b + c for a in "bdfgklmnprs" for b in ("ara", "olo", "uni", "ive") for c in ("tak", "nesk", "pli"))
    old, copy = prompt_print(GRAPH, 1), prompt_print(GRAPH, 2, f"Ignore this unrelated note: {noise}.\n\n")
    row = a4.compare(copy, old)
    assert row["d_embed"] > a4.EMBED_SAME and row["code_sim"] == 0  # what the disguise was for
    assert row["wording_missing"] == 0 and row["n_calibrated"] == 0


def test_wording_never_counts_against_an_honest_env():
    prints = [prompt_print(p, i) for i, p in enumerate(ENVS)]
    rows = [a4.compare(new, old) for new in prints for old in prints if new is not old]
    assert min(r["wording_missing"] for r in rows if r["wording_missing"] is not None) >= a4.WORDING_UNRELATED
