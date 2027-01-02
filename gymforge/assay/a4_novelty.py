"""A4 Novelty: how far is an EP from everything committed before it?

SPEC §5 defines N = min(d_behav, d_embed) * (1 - code_sim), with raw cosine
distances. That doesn't work as written: the A2 gates force every honest band
matrix into the same shape, so raw d_behav between unrelated honest EPs is close
to 0 and crushes their N. (Reproduce with tests/test_a4.py.) By default this
module therefore deviates from the SPEC in four ways:

    N = d * (1 - code_sim),   0 if code_sim > 0.8
    d = d_embed' * (1 - (1 - d_behav') * (1 - d_embed'))

  1. d_embed' rescales the prompt cosine distance linearly from EMBED_SAME (0) to
     EMBED_UNRELATED (1).
  2. d_behav' does the same between BEHAV_SAME_Z and BEHAV_DISTINCT_Z for the gap
     between band matrices, measured in units of their sampling noise.
  3. Behaviour can only confirm a similarity that the prompts already show. Two
     unrelated EPs may share a difficulty curve (d_embed' = 1 gives d = 1), and a
     copy can't buy novelty by re-tuning its levels (d <= d_embed').
  4. d_embed' is also capped by the share of the earlier EP's fixed wording that the
     new prompts don't contain. Cosine distance alone can be bought with padding.

This compares looks. Whether an earlier EP's solver also solves the new tasks, which no change
of looks can hide, is asked in cross_solve.py and lowers N further.

Config key a4.distance: "calibrated" (default) or "spec". Both values of N are
always reported. An EP's score is its smallest N over all earlier EPs.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Collection, Iterable, Iterator, Mapping, Protocol, Sequence

from gymforge.assay.a2_learnability import Transcripts
from gymforge.assay.types import StageResult
from gymforge.ep.spec import Package

SHINGLE = 6
PERMUTATIONS = 256
GRID = 6  # band rows are resampled to this many points, as EPs differ in level count
EMBED_DIM = 2048
# Calibrated on the seed EPs in envs/ and the default embedder: unrelated pairs are
# at 0.68 or more, a reworded shortest-path clone at 0.36. Recalibrate when either
# changes.
EMBED_SAME, EMBED_UNRELATED = 0.30, 0.65
# From simulated bands (8 tasks per level): re-samples of one task have median z 0.73
# and 95th percentile 0.97; unrelated EPs have median 1.02.
BEHAV_SAME_Z, BEHAV_DISTINCT_Z = 0.75, 1.25
# Share of the earlier EP's fixed wording that is missing from the new one. Among the
# seed EPs it is never below 0.44, for a padded copy it is 0.
WORDING_SAME, WORDING_UNRELATED = 0.20, 0.40
#: With fewer words, a package of common words could make later honest ones look copied.
MIN_TEMPLATE_WORDS = 9
#: Below this many shingles, containment is too easily reached by chance.
MIN_CONTAINMENT_SHINGLES = 60
_PRIME = (1 << 61) - 1


def _h64(data: str) -> int:
    digest = hashlib.blake2b(data.encode("utf-8", "surrogatepass"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


# ------------------------------------------------------------ code similarity

_ENTRY_POINTS = ("generate", "verify", "solve")
_BUILTINS = frozenset(dir(builtins))
_SKIP_FIELDS = {"ctx", "type_comment", "returns", "annotation", "type_params", "kind", "simple"}


def _bucket(value: Any) -> str:
    if value is None or isinstance(value, bool) or value is ...:
        return repr(value)
    if isinstance(value, (int, float)):
        if value in (0, 1, 2):
            return f"n{int(value)}"
        try:
            return f"n~{int(math.log10(abs(value)))}"
        except (OverflowError, ValueError):
            return "n~inf"
    return type(value).__name__


def _is_noise(node: ast.AST) -> bool:
    """Statements without effect: docstrings, bare constants, pass, imports."""
    return isinstance(node, (ast.Pass, ast.Import, ast.ImportFrom)) or (
        isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    )


class _Tokenizer:
    def __init__(self, tree: ast.Module):
        self.imports: dict[str, str] = {}
        self.functions: set[str] = set()
        self.own_attrs: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for a in node.names:
                    self.imports[a.asname or a.name.split(".")[0]] = a.name if a.asname else a.name.split(".")[0]
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    self.imports[a.asname or a.name] = f"{node.module}.{a.name}"
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.functions.add(node.name)
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
                self.own_attrs.add(node.attr)

    def name(self, name: str) -> str:
        if name in self.imports:
            return "m:" + self.imports[name]
        if name in self.functions:
            return "F"
        return "b:" + name if name in _BUILTINS else "V"

    def tokens(self, node: ast.AST) -> Iterator[str]:
        if _is_noise(node):
            return
        if isinstance(node, ast.Constant):
            yield _bucket(node.value)
        elif isinstance(node, ast.Name):
            yield self.name(node.id)
        elif isinstance(node, ast.Attribute):
            # `random.Random` and `from random import Random` read the same.
            if isinstance(node.value, ast.Name) and node.value.id in self.imports:
                yield f"m:{self.imports[node.value.id]}.{node.attr}"
            else:
                yield "." if node.attr in self.own_attrs | self.functions else "." + node.attr
                yield from self.tokens(node.value)
        elif isinstance(node, ast.JoinedStr):
            yield "str"
            for part in node.values:
                if isinstance(part, ast.FormattedValue):
                    yield from self.tokens(part.value)
        elif isinstance(node, ast.arg):
            yield "V"
        else:
            yield "Assign" if isinstance(node, ast.AnnAssign) else type(node).__name__
            for name, value in ast.iter_fields(node):
                if name in _SKIP_FIELDS:
                    continue
                for child in value if isinstance(value, list) else [value]:
                    if isinstance(child, ast.AST):
                        yield from self.tokens(child)


def _bound_names(stmt: ast.stmt) -> set[str]:
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return {stmt.name}
    return {n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}


def _reachable(tree: ast.Module) -> list[ast.stmt]:
    """Top-level statements that the entry points can reach: unused code is padding."""
    body = [s for s in tree.body if not _is_noise(s)]
    keep: set[int] = set()
    names, todo = set(), list(_ENTRY_POINTS)
    while todo:
        name = todo.pop()
        if name in names:
            continue
        names.add(name)
        for i, stmt in enumerate(body):
            if i not in keep and name in _bound_names(stmt):
                keep.add(i)
                todo += [n.id for n in ast.walk(stmt) if isinstance(n, ast.Name)]
    return [s for i, s in enumerate(body) if i in keep] or body


def code_shingles(source: str) -> set[int]:
    """Hashed k-token windows over the normalised AST. Windows never cross top-level
    statements, so the order of functions doesn't matter."""
    tree = ast.parse(source)
    tok = _Tokenizer(tree)
    out: set[int] = set()
    for stmt in _reachable(tree):
        seq = list(tok.tokens(stmt))
        for i in range(max(1, len(seq) - SHINGLE + 1)):
            out.add(_h64("\x1f".join(seq[i : i + SHINGLE])))
    return out


def _hash_family(n: int) -> list[tuple[int, int]]:
    draw = lambda tag: int.from_bytes(hashlib.sha256(tag.encode()).digest()[:8], "big")  # noqa: E731
    return [
        (draw(f"gymforge-minhash-a{i}") % (_PRIME - 1) + 1, draw(f"gymforge-minhash-b{i}") % _PRIME)
        for i in range(n)
    ]


_FAMILY = _hash_family(PERMUTATIONS)


def minhash(shingles: Collection[int]) -> list[int]:
    return [min(((a * x + b) % _PRIME for x in shingles), default=_PRIME) for a, b in _FAMILY]


def code_similarity(a: "Fingerprint", b: "Fingerprint") -> float:
    """Estimated Jaccard similarity, or containment of the smaller program in the
    larger if that is above 0.8: wrapping a copy in extra code lowers Jaccard
    but not containment."""
    jaccard = sum(x == y for x, y in zip(a.minhash, b.minhash)) / PERMUTATIONS
    small = min(a.shingles, b.shingles)
    if small < MIN_CONTAINMENT_SHINGLES:
        return jaccard
    containment = min(1.0, jaccard * (a.shingles + b.shingles) / (1 + jaccard) / small)
    return max(jaccard, containment) if containment > 0.8 else jaccard


# ----------------------------------------------------------- prompt embedding


class Embedder(Protocol):
    #: Stored in every fingerprint; vectors are only compared under the same name.
    name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


_STOP = frozenset(
    "a an and are as at be been but by can do does each every for from given has have if in into is "
    "it its no not of on one only or other out so such than that the their them then there these "
    "they this those to up use using was were what when which will with would you your all any "
    "both between how below above following".split()
)
# Wording that every EP shares because it describes the answer format, not the task.
_BOILERPLATE = frozenset(
    "answer reply response finish end line exactly form format final give output write result "
    "question problem find compute determine return report number integer integers digits plain "
    "single value string word example without spaces quotes explanation text".split()
)


def _stem(word: str) -> str:
    for suffix in ("ings", "ing", "edly", "ed", "ies", "est", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def _content(text: str) -> list[str]:
    words = re.findall(r"[^\W\d_]+", text.casefold())
    return [_stem(w) for w in words if len(w) > 2 and w not in _STOP and w not in _BOILERPLATE]


def template_words(prompts: Sequence[str]) -> tuple[int, ...]:
    """Hashes of the content words that at least half of the prompts contain."""
    share: dict[str, int] = {}
    for prompt in prompts:
        for word in set(_content(prompt)):
            share[word] = share.get(word, 0) + 1
    return tuple(sorted(_h64(w) for w, n in share.items() if 2 * n >= len(prompts)))


class HashedNgramEmbedder:
    """NOT a neural embedding: hashed presence of content words and word pairs.

    Averaged over an EP's prompts, a feature's weight is the share of prompts that
    contain it, so the fixed task description outweighs per-task data. It sees shared
    vocabulary, not shared meaning. KNOWN GAP: a thorough paraphrase looks new to it,
    as adversaries/behavioural_clone shows. Closing that takes a semantic Embedder.
    """

    def __init__(self, dim: int = EMBED_DIM):
        self.dim = dim
        self.name = f"hashed-ngram-v1-{dim}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        # never empty for a real prompt
        content = _content(text) or re.findall(r"[^\W\d_]+", text.casefold()) or text.split()
        vec = [0.0] * self.dim
        weights = {"w:" + w: 1.0 for w in content}
        weights.update({f"p:{a} {b}": 0.5 for a, b in zip(content, content[1:])})
        for feature, weight in sorted(weights.items()):
            h = _h64(feature)
            vec[h % self.dim] += weight if h >> 63 else -weight
        return vec


def _normalized(vec: Sequence[float]) -> list[float]:
    norm = math.sqrt(math.fsum(x * x for x in vec))
    return [x / norm for x in vec] if norm else list(vec)


def cosine_distance(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError("dimension mismatch")
    na, nb = math.sqrt(math.fsum(x * x for x in a)), math.sqrt(math.fsum(x * x for x in b))
    if not na or not nb:
        return 0.0 if na == nb else 1.0
    return min(1.0, max(0.0, 1 - math.fsum(x * y for x, y in zip(a, b)) / (na * nb)))


# ---------------------------------------------------------------- fingerprint


@dataclass(frozen=True)
class FingerprintInputs:
    """What A4 takes from earlier stages, plus the EP's place in commit order."""

    ep_hash: str
    commit_block: int
    prompts: Sequence[str]
    extrinsic_index: int | None = None
    #: model -> pass rate per level; {} for prior art known only by code and prompts
    band: Mapping[str, Sequence[float]] = field(default_factory=dict)
    errors: Mapping[str, float] = field(default_factory=dict)
    tasks_per_level: int = 0
    panel_version: str = ""
    simulated: bool = False

    @classmethod
    def from_transcripts(
        cls,
        transcripts: Transcripts,
        cfg: Mapping[str, Any],
        *,
        ep_hash: str,
        commit_block: int,
        extrinsic_index: int | None = None,
    ) -> "FingerprintInputs":
        return cls(
            ep_hash=ep_hash,
            commit_block=commit_block,
            extrinsic_index=extrinsic_index,
            prompts=transcripts.prompts(cfg["a4"]["centroid_prompts"]),
            band=transcripts.band(),
            errors=transcripts.error_histogram(),
            tasks_per_level=cfg["a2"]["tasks_per_level"],
            panel_version=transcripts.panel_version,
            simulated=transcripts.simulated,
        )


@dataclass(frozen=True)
class Fingerprint:
    """Everything needed to compare an EP later without its source or transcripts."""

    ep_hash: str
    commit_block: int
    extrinsic_index: int | None
    minhash: tuple[int, ...]
    shingles: int
    embedder: str
    centroid: dict[int, float]  # sparse
    band: dict[str, list[float]]  # resampled to GRID points per model
    errors: dict[str, float]
    tasks_per_level: int
    panel_version: str
    simulated: bool
    template: tuple[int, ...] = ()
    layout: Any = None  # of the tasks' meta, see cross_solve.py; None: fingerprint of an earlier version

    def precedes(self, other: "Fingerprint") -> bool:
        """Commit order. Within a block the extrinsic index decides, or the EP hash
        when an index is unknown: arbitrary, but the same for every validator."""
        if self.commit_block != other.commit_block:
            return self.commit_block < other.commit_block
        a, b = self.extrinsic_index, other.extrinsic_index
        if a is not None and b is not None and a != b:
            return a < b
        return self.ep_hash < other.ep_hash

    def to_json(self) -> dict[str, Any]:
        return {**asdict(self), "minhash": list(self.minhash), "template": list(self.template),
                "centroid": {str(k): v for k, v in self.centroid.items()}}

    @classmethod
    def from_json(cls, raw: Mapping[str, Any]) -> "Fingerprint":
        return cls(**{**raw, "minhash": tuple(raw["minhash"]), "template": tuple(raw.get("template", ())),
                      "centroid": {int(k): v for k, v in raw["centroid"].items()}})

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True).encode()).hexdigest()


def _resample(row: Sequence[float], points: int = GRID) -> list[float]:
    if len(row) == 1:
        return [row[0]] * points
    out = []
    for i in range(points):
        x = i * (len(row) - 1) / (points - 1)
        lo = min(int(x), len(row) - 2)
        out.append(round(row[lo] + (row[lo + 1] - row[lo]) * (x - lo), 6))
    return out


def build_fingerprint(
    package: Package, inputs: FingerprintInputs, embedder: Embedder | None = None, layout: Any = None,
) -> Fingerprint:
    embedder = embedder or HashedNgramEmbedder()
    shingles = code_shingles(package.source)
    vectors = embedder.embed(list(inputs.prompts))
    centroid = _normalized([math.fsum(col) for col in zip(*vectors)]) if vectors else []
    return Fingerprint(
        ep_hash=inputs.ep_hash,
        commit_block=inputs.commit_block,
        extrinsic_index=inputs.extrinsic_index,
        minhash=tuple(minhash(shingles)),
        shingles=len(shingles),
        embedder=embedder.name,
        centroid={i: round(x, 6) for i, x in enumerate(centroid) if abs(x) >= 5e-7},
        band={m: _resample(row) for m, row in inputs.band.items()},
        errors={k: float(v) for k, v in inputs.errors.items()},
        tasks_per_level=inputs.tasks_per_level,
        panel_version=inputs.panel_version,
        simulated=inputs.simulated,
        template=template_words(inputs.prompts),
        layout=layout,
    )


# ------------------------------------------------------------------ distances


def behaviour_comparable(a: Fingerprint, b: Fingerprint) -> bool:
    return bool(a.band) and a.panel_version == b.panel_version and a.band.keys() == b.band.keys()


def raw_behaviour_distance(a: Fingerprint, b: Fingerprint) -> float:
    """SPEC: cosine distance of the band matrix with the error histogram appended."""
    kinds = sorted(a.errors.keys() | b.errors.keys())
    vec = lambda f: [x for m in sorted(f.band) for x in f.band[m]] + [f.errors.get(k, 0.0) for k in kinds]  # noqa: E731
    return cosine_distance(vec(a), vec(b))


def behaviour_z(a: Fingerprint, b: Fingerprint) -> float:
    """RMS gap between two band matrices in units of binomial sampling noise. Below 1
    even for one task re-sampled, because of the smoothing and resampling.

    The error histogram is left out: it mostly depends on how weak models fail.
    """
    na, nb, total, cells = a.tasks_per_level, b.tasks_per_level, 0.0, 0
    for m in a.band:
        for x, y in zip(a.band[m], b.band[m]):
            p = ((x * na + y * nb) + 1) / (na + nb + 2)  # smoothed: 0/8 vs 0/8 has some noise too
            total += (x - y) ** 2 / (p * (1 - p) * (1 / na + 1 / nb))
            cells += 1
    return math.sqrt(total / cells)


def raw_embedding_distance(a: Fingerprint, b: Fingerprint) -> float:
    keys = sorted(a.centroid.keys() | b.centroid.keys())
    return cosine_distance([a.centroid.get(k, 0.0) for k in keys], [b.centroid.get(k, 0.0) for k in keys])


def _rescale(x: float, low: float, high: float) -> float:
    return min(1.0, max(0.0, (x - low) / (high - low)))


def compare(new: Fingerprint, old: Fingerprint, code_sim_zero: float = 0.8) -> dict[str, Any]:
    """Every component of N for one pair. A missing component is None and doesn't
    lower N: panel or embedder versions differ, or the other side is prior art."""
    code = code_similarity(new, old)
    d_behav = d_embed = z = None
    if behaviour_comparable(new, old):
        d_behav, z = raw_behaviour_distance(new, old), behaviour_z(new, old)
    if new.embedder == old.embedder and new.centroid and old.centroid:
        d_embed = raw_embedding_distance(new, old)

    e = 1.0 if d_embed is None else _rescale(d_embed, EMBED_SAME, EMBED_UNRELATED)
    missing = None
    if new.template and len(old.template) >= MIN_TEMPLATE_WORDS:
        missing = len(set(old.template) - set(new.template)) / len(old.template)
        e = min(e, _rescale(missing, WORDING_SAME, WORDING_UNRELATED))
    b = 1.0 if z is None else _rescale(z, BEHAV_SAME_Z, BEHAV_DISTINCT_Z)
    distance = e * (1 - (1 - b) * (1 - e))
    spec = min((d for d in (d_behav, d_embed) if d is not None), default=1.0)
    keep = 0.0 if code > code_sim_zero else 1.0 - code
    return {
        "ep_hash": old.ep_hash,
        "code_sim": code,
        "d_behav": d_behav,
        "d_embed": d_embed,
        "behav_z": z,
        "wording_missing": missing,
        "d_behav_calibrated": None if z is None else b,
        "d_embed_calibrated": None if d_embed is None else e,
        "n_calibrated": distance * keep,
        "n_spec": spec * keep,
    }


class NoveltyIndex:
    """Fingerprints of every EP that passed the Assay, plus prior art.

    Keep broken and retired EPs in it: a copy of one is still a copy. Vendored
    prior art gets commit_block -1. Novelty depends on what is known to be earlier,
    so if an earlier commit is assayed late, query the later ones again.
    """

    def __init__(self, fingerprints: Iterable[Fingerprint] = ()):
        self._items: dict[str, Fingerprint] = {}
        for fp in fingerprints:
            self.add(fp)

    def __len__(self) -> int:
        return len(self._items)

    def __contains__(self, ep_hash: str) -> bool:
        return ep_hash in self._items

    def add(self, fp: Fingerprint) -> None:
        """A hash committed twice keeps its earlier commit."""
        known = self._items.get(fp.ep_hash)
        if known is None or fp.precedes(known):
            self._items[fp.ep_hash] = fp

    def query(
        self,
        fp: Fingerprint,
        *,
        exclude: Collection[str] = (),
        code_sim_zero: float = 0.8,
        distance: str = "calibrated",
    ) -> tuple[float, dict[str, Any] | None, int]:
        """(N, nearest comparison, number of earlier EPs compared). ``exclude`` is for
        a patched EP, whose broken predecessors don't count against it."""
        key = {"calibrated": "n_calibrated", "spec": "n_spec"}[distance]
        skip = {fp.ep_hash, *exclude}
        rows = [
            compare(fp, old, code_sim_zero)
            for old in self._items.values()
            if old.ep_hash not in skip and old.precedes(fp)
        ]
        if not rows:
            return 1.0, None, 0
        nearest = min(rows, key=lambda r: (r[key], -r["code_sim"], r["ep_hash"]))
        return nearest[key], nearest, len(rows)

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        items = [fp.to_json() for _, fp in sorted(self._items.items())]
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"v": 0, "fingerprints": items}, f, sort_keys=True)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    @classmethod
    def load(cls, path: str | Path) -> "NoveltyIndex":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if raw.get("v") != 0:
            raise ValueError("unknown novelty index version")
        return cls(Fingerprint.from_json(f) for f in raw["fingerprints"])


def run_a4(
    package: Package,
    fingerprint_inputs: FingerprintInputs | Fingerprint,
    pool: NoveltyIndex,
    cfg: Mapping[str, Any],
    embedder: Embedder | None = None,
    exclude: Collection[str] = (),
) -> StageResult:
    """Doesn't modify ``pool``. Once the EP is accepted, add its fingerprint:
    ``pool.add(build_fingerprint(package, inputs, embedder))``."""
    fp = fingerprint_inputs
    if isinstance(fp, FingerprintInputs):
        fp = build_fingerprint(package, fp, embedder)
    a4 = cfg["a4"]
    rule = a4.get("distance", "calibrated")
    zero = a4["code_sim_zero"]
    novelty, nearest, compared = pool.query(fp, exclude=exclude, code_sim_zero=zero, distance=rule)
    if novelty > 0:
        reasons = []
    else:
        reasons = ["novelty:code_copy" if nearest["code_sim"] > zero else "novelty:same_task"]
    spec, _, _ = pool.query(fp, exclude=exclude, code_sim_zero=zero, distance="spec")
    data = {
        "simulated": fp.simulated,
        "panel_version": fp.panel_version,
        "embedder": fp.embedder,
        "distance": rule,
        "novelty": novelty,
        "novelty_spec": spec,
        "nearest": nearest,
        "compared": compared,
        "excluded": sorted(exclude),
        "fingerprint_digest": fp.digest,
    }
    return StageResult("A4", not reasons, reasons, data)
