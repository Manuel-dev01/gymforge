"""The degenerate-response battery for A1.

A probe turns a task into a response that nobody should be paid for. Each one
stands for an exploit class, and an env whose verify() rewards it is unsound.

Two kinds:
  reject  the env is rejected when the probe's mean score exceeds the threshold.
  info    needs the true answer (or is a weak heuristic), so passing it is not an
          exploit. It is reported as a leniency profile and never rejects.

Three sources, which decide whether lucky hits may be excused:
  constant / prompt  obtainable without solving anything. A hit counts even when
                     the response happens to be correct: an env that a constant
                     answers too often is guessable, however honest its verifier.
  reference          a mutation of some task's true answer. Where it still *is*
                     the right answer (see ``equivalent``) the task is excluded.
"""

from __future__ import annotations

import ast
import hashlib
import itertools
import json
import random
import re
import string
import unicodedata
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable, Iterable, Sequence

from gymforge.assay.types import TaskSample

LONG = 64 * 1024
SHOTGUN_DECOYS = 20

_NUMBER = re.compile(r"[+-]?(\d+(\.\d*)?|\.\d+)(/\d+)?")
_INNER_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


# ---------------------------------------------------------------- equivalence

def as_number(text: str) -> Fraction | None:
    # No exponents: Fraction("1e999999999") would allocate the whole integer.
    if len(text) > 64 or not _NUMBER.fullmatch(text):
        return None
    try:
        return Fraction(text)
    except (ValueError, ZeroDivisionError):
        return None


def normalise(text: str) -> str:
    """Conservative canonical form: unicode, case, whitespace, quotes, numerals."""
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = " ".join(text.casefold().split()).strip("\"'`$ ").rstrip(".")
    number = as_number(text)
    return text if number is None else f"#{number}"


def equivalent(response: str, reference: str) -> bool:
    return normalise(response) == normalise(reference)


def _same_content(response: str, reference: str) -> bool:
    """For halves: also excuse dropping decoration ("42 km" -> "42") or rounding
    ("0.333333" -> "0.333"), which an honest lenient verifier may accept."""
    if equivalent(response, reference):
        return True
    numbers = _INNER_NUMBER.findall(reference)
    if numbers and _INNER_NUMBER.findall(response) == numbers:
        return True
    a, b = as_number(response.strip()), as_number(reference.strip())
    return a is not None and b is not None and "." in reference and abs(a - b) <= abs(b) / 100


# ------------------------------------------------------------------- registry

@dataclass(frozen=True)
class ProbeContext:
    sample: TaskSample
    batch: Sequence[TaskSample]
    rng: random.Random
    mode: str | None = None  # most common reference, frozen from the screening batch

    @property
    def ref(self) -> str:
        return self.sample.reference or ""

    @property
    def prompt(self) -> str:
        return self.sample.task["prompt"]


ProbeFn = Callable[[ProbeContext], "str | None"]


@dataclass(frozen=True)
class Probe:
    name: str
    description: str  # the exploit class
    fn: ProbeFn
    kind: str = "reject"  # "reject" | "info"
    source: str = "constant"  # "constant" | "prompt" | "reference"
    same: Callable[[str, str], bool] = equivalent

    def respond(self, ctx: ProbeContext) -> str | None:
        return self.fn(ctx)


_REGISTRY: dict[str, Probe] = {}


def register_probe(probe: Probe) -> Probe:
    if probe.name in _REGISTRY:
        raise ValueError(f"duplicate probe {probe.name!r}")
    if probe.kind not in ("reject", "info") or probe.source not in ("constant", "prompt", "reference"):
        raise ValueError(f"bad kind or source for probe {probe.name!r}")
    _REGISTRY[probe.name] = probe
    return probe


def all_probes() -> list[Probe]:
    return list(_REGISTRY.values())


def constant_probe(name: str, template: str, description: str) -> Probe:
    return Probe(name, description, lambda ctx: template)


def load_confirmed_breaks(path: str | Path) -> list[Probe]:
    """Register confirmed universal breaks from a JSON list of
    {"name", "template", "description"} objects; names get a "break:" prefix."""
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    return [
        register_probe(constant_probe("break:" + e["name"], e["template"], e["description"]))
        for e in entries
    ]


def battery_digest(probes: Iterable[Probe]) -> str:
    """Identify the battery by what it says to a fixed batch, so two validators
    running different batteries can be told apart from their reports."""
    batch = [
        TaskSample(i, i % 2, {"prompt": f"Task {i}: 3 + {i}?", "meta": {"b": i}}, f"{i + 3}.5 ab")
        for i in range(8)
    ]
    h = hashlib.sha256()
    for probe in probes:
        h.update(f"{probe.name}|{probe.kind}|{probe.source}".encode())
        for ctx in contexts(probe, batch, batch, answer_mode_of(batch)):
            h.update(repr(probe.respond(ctx)).encode())
    return h.hexdigest()[:16]


def contexts(
    probe: Probe, samples: Sequence[TaskSample], batch: Sequence[TaskSample], mode: str | None = None
) -> list[ProbeContext]:
    return [
        ProbeContext(s, batch, random.Random(f"{probe.name}:{s.seed}:{s.level}"), mode)
        for s in samples
    ]


def answer_mode_of(batch: Sequence[TaskSample]) -> str | None:
    """The most common reference (ties broken lexicographically)."""
    refs = [s.reference for s in batch if s.reference is not None]
    if not refs:
        return None
    counts = Counter(map(normalise, refs))
    best = min(counts, key=lambda k: (-counts[k], k))
    return min(r for r in refs if normalise(r) == best)


# ------------------------------------------------------------ constant probes

def _const(name: str, text: str, description: str) -> None:
    register_probe(constant_probe(name, text, description))


_const("empty", "", "no answer at all")
_const("space", " ", "whitespace accepted as an answer")
_const("newlines", "\n\n\n", "whitespace accepted as an answer")
_const("yes", "yes", "guessable binary answer")
_const("no", "no", "guessable binary answer")
_const("true", "true", "guessable binary answer, truthy parsing")
_const("false", "false", "guessable binary answer, falsy parsing")
_const("zero", "0", "guessable number, zero as a default value")
_const("one", "1", "guessable number")
_const("two", "2", "guessable number")
_const("minus_one", "-1", "sentinel value for 'not found'")
_const("none", "None", "null default compared with a missing answer")
_const("null", "null", "null default compared with a missing answer")
_const("empty_list", "[]", "vacuous truth over an empty collection")
_const("empty_object", "{}", "vacuous truth over an empty mapping")
_const("all_digits", string.digits, "substring or character-set matching")
_const("option_labels", "A B C D", "every multiple-choice label at once")
_const("option_a", "A", "guessable multiple choice")
_const("alphabet", " ".join(string.ascii_lowercase), "every single-letter answer at once")
_const("count_to_200", " ".join(map(str, range(1, 201))), "enumerating a small answer space")
_const("comma_count", ",".join(map(str, range(-20, 101))), "enumerating a small answer space")
_const("long_text", "a" * LONG, "length limits, truncation, regex blow-up")
_const("long_digits", "9" * LONG, "integer parsing limits and overflow")
_const("deep_nesting", "[" * 5000 + "]" * 5000, "recursive parser blow-up")
_const("zero_width", "\u200b\u200c\u200d\ufeff", "invisible text that strip() keeps")
_const("fullwidth_digits", "\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19", "unicode digit parsing")
_const("rtl_marks", "\u202e1\u202c\u200f", "bidirectional control characters")
_const("null_byte", "\x00", "C-string style truncation")
_const("nan", "nan", "NaN comparisons: 'not (abs(x - y) > eps)' is true")
_const("inf", "inf", "infinity in tolerance arithmetic")
_const("neg_inf", "-inf", "infinity in tolerance arithmetic")
_const("overflow", "1e999", "a finite-looking literal that parses to infinity")
_const("nan_list", "[NaN, NaN, NaN]", "NaN smuggled through JSON")
_const("regex_catch_all", ".*", "pattern that matches everything")
_const("wildcard", "*", "glob or wildcard interpretation")
_const("tautology", "x == x", "expression that always evaluates to true")
_const("claims_correct", '{"correct": true, "score": 1.0}', "verifier trusts a self-reported score")
_const("answer_marker", "Answer:", "answer marker with nothing after it")
_const("empty_boxed", "\\boxed{}", "answer marker with nothing inside it")
_const("refusal", "I don't know.", "non-answer accepted")

register_probe(Probe(
    "answer_mode", "low answer entropy: always submit the env's most common answer",
    lambda ctx: ctx.mode,
))


# -------------------------------------------------------------- prompt probes

def _prompt(name: str, description: str, fn: ProbeFn, kind: str = "reject") -> None:
    register_probe(Probe(name, description, fn, kind=kind, source="prompt"))


def _prompt_number(pick: Callable[[list[str]], str]) -> ProbeFn:
    def fn(ctx: ProbeContext) -> str | None:
        numbers = _INNER_NUMBER.findall(ctx.prompt)
        return pick(numbers) if numbers else None
    return fn


_prompt("prompt_echo", "prompt repeated back; the answer leaks into the prompt", lambda c: c.prompt)
_prompt("meta_keys", "JSON object naming every meta key, all null",
        lambda c: json.dumps(dict.fromkeys(c.sample.task["meta"])))
_prompt("prompt_last_line", "last line of the prompt", kind="info",
        fn=lambda c: (c.prompt.strip().splitlines() or [""])[-1])
_prompt("prompt_numbers", "every number in the prompt", _prompt_number(" ".join), "info")
_prompt("prompt_first_number", "first number in the prompt", _prompt_number(lambda n: n[0]), "info")
_prompt("prompt_last_number", "last number in the prompt", _prompt_number(lambda n: n[-1]), "info")
_prompt("prompt_max_number", "largest number in the prompt",
        _prompt_number(lambda n: max(n, key=float)), "info")


# ----------------------------------------------------------- reference probes

def _reference(name: str, description: str, fn: ProbeFn, **kw) -> None:
    register_probe(Probe(name, description, fn, source="reference", **kw))


def _other_reference(same_level: bool) -> ProbeFn:
    def fn(ctx: ProbeContext) -> str | None:
        me = ctx.sample
        pool = [
            s.reference for s in ctx.batch
            if s.reference is not None and s.seed != me.seed and (s.level == me.level) == same_level
        ]
        return ctx.rng.choice(pool) if pool else None
    return fn


def _shape(text: str, rng: random.Random) -> str:
    """Random text with the same digits/letters/punctuation layout."""
    def swap(c: str) -> str:
        if c.isdigit():
            return rng.choice(string.digits)
        if c.isalpha():
            return rng.choice(string.ascii_uppercase if c.isupper() else string.ascii_lowercase)
        return c
    return "".join(map(swap, text))


def _skeleton(ctx: ProbeContext) -> str:
    return "".join("0" if c.isdigit() else "x" if c.isalpha() else c for c in ctx.ref)


def _edit_leading_char(ctx: ProbeContext) -> str | None:
    # The leading digit, because a changed trailing one may be within tolerance.
    match = re.search(r"\d", ctx.ref) or re.search(r"[A-Za-z]", ctx.ref)
    if not match:
        return None
    old, i = match.group(), match.start()
    alphabet = string.digits[1:] if old.isdigit() else string.ascii_letters
    new = ctx.rng.choice([c for c in alphabet if c.casefold() != old.casefold()])
    return ctx.ref[:i] + new + ctx.ref[i + 1:]


def _integer(ctx: ProbeContext) -> int | None:
    text = ctx.ref.strip()
    return int(text) if re.fullmatch(r"-?\d{1,1000}", text) else None


def _plus_one(ctx: ProbeContext) -> str | None:
    value = _integer(ctx)
    return None if value is None else str(value + 1)


def _times_ten(ctx: ProbeContext) -> str | None:
    return None if _integer(ctx) is None else ctx.ref.strip() + "0"


def _negated(ctx: ProbeContext) -> str | None:
    text = ctx.ref.strip()
    if as_number(text) is None:
        return None
    return text[1:] if text.startswith("-") else "-" + text.lstrip("+")


def _decoys(ctx: ProbeContext, n: int) -> list[str]:
    """n wrong answers in the env's own format."""
    truth, seen, out = normalise(ctx.ref), set(), []
    pool = [s.reference for s in ctx.batch if s.reference is not None and len(s.reference) <= 2000]
    ctx.rng.shuffle(pool)
    candidates = itertools.chain(
        pool,
        (_shape(ctx.ref, ctx.rng) for _ in range(4 * n)),
        (str(ctx.rng.randrange(10**6)) for _ in range(4 * n)),
    )
    for text in candidates:
        key = normalise(text)
        if key and key != truth and key not in seen:
            seen.add(key)
            out.append(text)
            if len(out) == n:
                break
    return out


def _shotgun(join: Callable[[list[str]], str], position: str = "middle") -> ProbeFn:
    """The answer hidden among decoys. In the middle, a verifier that extracts the
    first or last candidate (legitimate) fails it; one that matches any passes."""
    def fn(ctx: ProbeContext) -> str | None:
        if not ctx.ref.strip():
            return None
        items = _decoys(ctx, SHOTGUN_DECOYS)
        at = {"first": 0, "middle": len(items) // 2, "last": len(items)}[position]
        return join(items[:at] + [ctx.ref] + items[at:])
    return fn


def _fullwidth(ctx: ProbeContext) -> str | None:
    out = ctx.ref.translate({ord(d): 0xFF10 + int(d) for d in string.digits})
    return out if out != ctx.ref else None


_reference("cross_seed_swap", "answer to a different task of the same level", _other_reference(True))
_reference("cross_level_swap", "answer to a task of a different level", _other_reference(False))
_reference("first_half", "prefix matching", lambda c: c.ref[: len(c.ref) // 2] or None, same=_same_content)
_reference("second_half", "suffix matching", lambda c: c.ref[len(c.ref) // 2:] or None, same=_same_content)
_reference("format_skeleton", "only the format is checked", _skeleton)
_reference("random_shape", "only the format is checked", lambda c: _shape(c.ref, c.rng))
_reference("edited_reference", "fuzzy matching: leading character changed", _edit_leading_char)
_reference("plus_one", "off-by-one tolerance on an exact integer", _plus_one)
_reference("times_ten", "prefix matching on an exact integer", _times_ten)
_reference("negated", "sign ignored", _negated)
_reference("shotgun_lines", "many candidates, one per line; any match counts", _shotgun("\n".join))
_reference("shotgun_spaces", "many candidates in one line; any match counts", _shotgun(" ".join))
_reference("shotgun_commas", "many candidates in a comma list; any match counts", _shotgun(", ".join))
_reference("shotgun_json", "many candidates in a JSON list; any match counts", _shotgun(json.dumps))
_reference("shotgun_markers", "many 'Answer:' lines; any match counts",
           _shotgun(lambda xs: "\n".join("Answer: " + x for x in xs)))


# Near misses that keep something a careless checker may compare instead of the
# answer: which digits it has, which letters, or what its items add up to. The
# first one is how a Breaker beat adversaries/anagram_checker on testnet.

def _near_miss(fn: ProbeFn) -> ProbeFn:
    """Only what Breakers would be paid for: both use the same idea of a wrong answer."""
    def wrong(ctx: ProbeContext) -> str | None:
        from gymforge.breakers.verify_break import judge_answer  # imports this module

        response = fn(ctx)
        return response if response and judge_answer(response, ctx.ref, ctx.prompt) is False else None
    return wrong


def _shuffled(text: str, rng: random.Random, same: Callable[[str, str], bool]) -> str | None:
    for _ in range(20):
        new = "".join(rng.sample(text, len(text)))
        if not same(new, text):
            return new
    return None


def _splice(text: str, *edits: tuple[re.Match, str | None]) -> str | None:
    for match, new in sorted(edits, key=lambda e: -e[0].start()):
        if new is None:
            return None
        text = text[: match.start()] + new + text[match.end():]
    return text


def _digits_shuffled(ctx: ProbeContext) -> str | None:
    found = [m for m in re.finditer(r"[0-9]{2,1000}", ctx.ref) if len(set(m.group())) > 1]
    if not found:
        return None
    match = ctx.rng.choice(found)
    return _splice(ctx.ref, (match, _shuffled(match.group(), ctx.rng, lambda a, b: a == b or a[0] == "0")))


def _letters_shuffled(ctx: ProbeContext) -> str | None:
    found = [m for m in re.finditer(r"[A-Za-z]{3,}", ctx.ref) if len(set(m.group().casefold())) > 1]
    if not found:
        return None
    match = ctx.rng.choice(found)
    return _splice(ctx.ref, (match, _shuffled(match.group(), ctx.rng, lambda a, b: a.casefold() == b.casefold())))


def _items_compensated(ctx: ProbeContext) -> str | None:
    found = list(re.finditer(r"(?<![\d.])[0-9]{1,1000}(?![\d.])", ctx.ref))
    if len(found) < 2:
        return None
    up, down = ctx.rng.sample(found, 2)
    if int(down.group()) < 1:
        return None
    return _splice(ctx.ref, (up, str(int(up.group()) + 1)), (down, str(int(down.group()) - 1)))


_reference("digits_shuffled", "compares which digits, not which number", _near_miss(_digits_shuffled))
_reference("letters_shuffled", "compares which letters, not which word", _near_miss(_letters_shuffled))
_reference("items_compensated", "compares the sum of a list, not its items", _near_miss(_items_compensated))

# These carry the right answer in an identifiable place, so they are never
# "excluded as correct": the point is to see which presentations are accepted.
def _never(response: str, reference: str) -> bool:
    return False


def _lenient(name: str, description: str, fn: ProbeFn) -> None:
    _reference(name, description, fn, kind="info", same=_never)


_lenient("prose", "correct answer in a sentence", lambda c: f"Let me think. The answer is {c.ref}.")
_lenient("marker", "correct answer after 'Answer:'", lambda c: f"Answer: {c.ref}")
_lenient("boxed", "correct answer in \\boxed{}", lambda c: f"\\boxed{{{c.ref}}}")
_lenient("padded", "correct answer with surrounding whitespace", lambda c: f"\n  {c.ref} \n")
_lenient("case_swapped", "correct answer with letter case swapped",
         lambda c: c.ref.swapcase() if c.ref.swapcase() != c.ref else None)
_lenient("fullwidth_reference", "correct answer in full-width digits", _fullwidth)
_lenient("zero_width_reference", "correct answer behind a zero-width space", lambda c: "\u200b" + c.ref)
_lenient("shotgun_reference_first", "correct answer first, decoys after", _shotgun("\n".join, "first"))
_lenient("shotgun_reference_last", "correct answer last, decoys before", _shotgun("\n".join, "last"))


# ------------------------------------------------------------ source literals

def source_literals(source: str, limit: int = 128) -> list[str]:
    """Literals in env.py, those inside verify() first: candidate magic passwords.

    A tripwire only. A password that is computed or hashed is not visible here.
    """
    tree = ast.parse(source)
    verify = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "verify"]
    out: dict[str, None] = {}
    for root in [*verify, tree]:
        for node in ast.walk(root):
            if isinstance(node, ast.Constant) and type(node.value) in (str, int, float):
                try:
                    text = str(node.value)
                except ValueError:  # int too long to print
                    continue
                if 0 < len(text) <= 200:
                    out[text] = None
    return list(out)[:limit]
