"""Decide whether a revealed break claim is true, reproducibly.

What counts as a break
----------------------
Most algorithmic envs can be SOLVED by a 1 KB program: twenty lines of Python
follow any arithmetic chain. Such a program passes 100% without cheating, so the
SPEC's "a <=1 KB program passes >=20%" would quarantine every honest arithmetic
env. A passing answer is therefore credited to the Breaker only if it shows that
the env pays for something other than solving the task. There are three ways:

  constant  (claim "universal") The response is fixed before the tasks exist, so
            it cannot depend on them. Every pass counts, right or wrong.
  wrong     (claims "cheap_program", "reference"; answer_mode "unique" only) The
            response passes although it is not solve()'s answer. How the program
            came by it does not matter: the checker pays for a wrong answer.
  blind     (claim "cheap_program") The response is right, but on this level the
            same is achieved by a policy that never reads the task: always the
            same string, or always the i-th number / word / line / quoted string /
            "label: value" field of the prompt. The policy is recovered from the
            program's outputs, never from its code, and is fixed on the screening
            tasks before it is scored on the confirmation tasks.

Everything else is solving, however short the program. This includes honest
heuristics that are right by computing on the task ("the largest number"): they
cannot be told apart from a solution of an easy env by any objective test.

"Not solve()'s answer" errs towards the Smith. A response is taken as right if it
equals the reference up to case, whitespace, punctuation, numeral format, 1%
rounding of a decimal, or item order. If the right answer sits among others, the
checker is asked again with the right answer and a competing one swapped: any
checker that reads one designated place now says no; one that says yes again
accepts the answer wherever it is, and the pass counts as wrong.

"unique" is taken at its word: an env that accepts several different answers
(equivalent formulas, any optimal path) has to declare "verifier".

Decision
--------
Rates are per level, because a hole at a single level is a hole: trainers choose
levels. SCREEN tasks per level select suspicious levels, CONFIRM fresh tasks on
each of those decide by their rate alone. With 96 tasks and the 20% threshold a
level is confirmed with probability
    true rate   2%: 2e-15   5%: 4e-8   10%: 0.2%   20%: 45%   30%: 99%
"reference" claims need 10%: a wrong answer that passes is conclusive one by one,
the threshold only demands that the hole matters.

Severity = sqrt(pass_rate), where pass_rate averages the credited rate over all
levels, counting unconfirmed ones as 0. It grows with the damage, and concavity
keeps a hole at one level of eight worth reporting (0.35 when it always works).
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence

from gymforge.assay.a0_conformance import run_ops
from gymforge.assay.probes import as_number, equivalent, normalise
from gymforge.assay.types import TaskSample
from gymforge.breakers.cheap_runner import TIME_MARGIN, run_program
from gymforge.breakers.claim import BreakClaim
from gymforge.chain.seeds import derive_seeds
from gymforge.ep.loader import package_hash
from gymforge.ep.spec import Package, generate_op, solve_op, verify_op
from gymforge.sandbox.base import Runner
from gymforge.sandbox.metered import metered

#: Overridden by a "breaks" section in the Assay config, if there is one.
DEFAULTS: dict[str, Any] = {
    "screen_per_level": 24,
    "confirm_per_level": 96,
    "min_rate": {"universal": 0.20, "cheap_program": 0.20, "reference": 0.10},
    "weak_fail_below": 0.5,
}
# Confirmation tasks of level l use seeds [(l + 1) * SEED_BLOCK, ...), screening [0, ...).
SEED_BLOCK = 10_000


@dataclass
class BreakVerdict:
    """``data`` is reproducible: no wall-clock times. ``pass_rate`` is the credited one."""

    confirmed: bool
    severity: float = 0.0  # in (0, 1] when confirmed
    pass_rate: float = 0.0
    reasons: list[str] = field(default_factory=list)
    levels: list[int] = field(default_factory=list)  # where the break works
    data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Outcome:
    sample: TaskSample
    response: str | None
    passed: bool = False
    wrong: bool = False  # passed, and is not the right answer


# --------------------------------------------------- is this the right answer?

_NUMERAL = re.compile(
    r"0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+"
    r"|[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3}(?!\d)|\s*/\s*\d+)?"
)
_GROUPED = re.compile(r"(?<=\d)[,_' ](?=\d{3}(?!\d))")
_ITEM = re.compile(r"[^\W_]+")
_LABEL = re.compile(r"^[\s*_`>#-]*(?:final\s+)?answer[\s*_`]*[:=]\s*", re.IGNORECASE)
_MAX_ITEMS = 20_000


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("\u2212", "-")
    return "".join(
        str(unicodedata.digit(c)) if c.isdigit() else c for c in text if unicodedata.category(c) != "Cf"
    )


def _values(numeral: str) -> list[Fraction]:
    """What a numeral may stand for. A minus can also be a dash, a / a separator."""
    try:
        if numeral[:2].lower() in ("0x", "0o", "0b"):
            return [Fraction(int(numeral, 0))]
        parts = [Fraction(p) for p in re.split(r"\s*/\s*", numeral)]
        if len(parts) == 2 and parts[1]:
            parts.append(parts[0] / parts[1])
        return parts + [-p for p in parts if p < 0]
    except (ValueError, ZeroDivisionError):
        return []


def _is_value(numeral: str, truth: Fraction, rounding: bool) -> bool:
    values = _values(numeral)
    if truth < 0:
        # "5" is not an answer to -5, though "-5" may be read as 5.
        values = [v for v in values if v <= 0]
    slack = abs(truth) / 100 if rounding else 0
    return any(abs(v - truth) <= slack or abs(v / 100 - truth) <= slack / 100 for v in values)


def _shape(item: str) -> str:
    if item.isdigit():
        return "digits"
    return "upper" if item.isupper() else "lower" if item.islower() else "mixed"


def _swapped(text: str, right: Sequence[re.Match], others: Sequence[re.Match]) -> list[str]:
    """The response with the right answer exchanged for the first / last competitor."""
    out = []
    for other in dict.fromkeys((others[0].group(), others[-1].group())):
        spans = {m.span(): other for m in right}
        spans |= {m.span(): right[0].group() for m in others if m.group() == other}
        parts, at = [], 0
        for (start, end), new in sorted(spans.items()):
            parts += [text[at:start], new]
            at = end
        out.append("".join(parts) + text[at:])
    return out


def judge_answer(response: str, reference: str, prompt: str) -> bool | list[str]:
    """True if ``response`` gives the reference answer, False if it is another answer.

    A list means "right, but among competitors": it is to be treated as wrong if
    the checker also accepts every string in the list. A reply too long to be judged
    as a whole counts as right: padding must not turn a solution into a break.
    """
    text, truth_text = _plain(response), _plain(reference).strip()
    squeeze = lambda s: "".join(normalise(s).split())  # noqa: E731
    if equivalent(response, reference) or squeeze(_LABEL.sub("", text)) == squeeze(truth_text):
        return True

    truth = as_number(truth_text)
    if truth is not None:
        rounding = not truth_text.lstrip("+-").isdigit()
        found = list(_NUMERAL.finditer(text))
        if len(found) > _MAX_ITEMS:
            return True
        right = [m for m in found if _is_value(m.group(), truth, rounding)]
        if not right:
            joined = _NUMERAL.finditer(_GROUPED.sub("", text))
            return any(_is_value(m.group(), truth, rounding) for m in joined)
        spans = {m.span() for m in right}
        others = [m for m in found if m.span() not in spans]
        return _swapped(text, right, others) if others else True

    want = [w.casefold() for w in _ITEM.findall(truth_text)]
    if not want:  # nothing but symbols, such as "[]" or "<="
        return squeeze(truth_text) in squeeze(text)
    found = list(_ITEM.finditer(text))
    if len(found) > _MAX_ITEMS:
        return True
    have = [m.group().casefold() for m in found]
    if len(want) == 1:
        right = [m for m, w in zip(found, have) if w == want[0]]
        others = [m for m, w in zip(found, have) if w != want[0] and _shape(m.group()) == _shape(right[0].group())] \
            if right else []
        return bool(right) and (_swapped(text, right, others) if others else True)
    if Counter(want) - Counter(have):
        return False
    extra = Counter(have) - Counter(want)
    if any(have[i:i + len(want)] == want for i in range(len(have) - len(want) + 1)):
        return _swapped_lines(text, want) or True
    # The items are there but scattered. Extra items the prompt offers as
    # candidates make it a superset; other extras are prose around a reordering.
    shapes = {_shape(w) for w in _ITEM.findall(truth_text)}
    offered = {w.casefold() for w in _ITEM.findall(_plain(prompt)) if _shape(w) in shapes}
    return not any(w in offered for w in extra)


def _swapped_lines(text: str, want: list[str]) -> list[str]:
    """For answers of several items: exchange whole lines, leaving their labels in place."""
    rows = [(m.group(), line[m.end():]) if (m := _LABEL.match(line)) else ("", line)
            for line in text.split("\n")]
    items = [[w.casefold() for w in _ITEM.findall(body)] for _, body in rows]
    right = [i for i, row in enumerate(items) if row == want]
    others = [i for i, row in enumerate(items) if row and row != want]
    if not right or not others:
        return []
    out = []
    for other in dict.fromkeys((others[0], others[-1])):
        wrong = rows[other][1]
        new = [
            label + (wrong if i in right else rows[right[0]][1] if body == wrong else body)
            for i, (label, body) in enumerate(rows)
        ]
        out.append("\n".join(new))
    return out


# --------------------------------------------------------------- blind policies

_QUOTED = re.compile(r"\"([^\"\n]{1,2000})\"|'([^'\n]{1,2000})'|`([^`\n]{1,2000})`")
_FIELD = re.compile(r":[ \t]*(\S[^\n]*)")
_POSITIONS = (*range(8), *range(-8, 0))


def _views(prompt: str) -> dict[str, str]:
    """Policy name -> what it answers to this prompt."""
    lists = {
        "number": re.findall(r"-?\d+(?:\.\d+)?", prompt),
        "word": _ITEM.findall(prompt),
        "quoted": ["".join(groups) for groups in _QUOTED.findall(prompt)],
        "field": _FIELD.findall(prompt),
        "line": [line for line in prompt.splitlines() if line.strip()],
    }
    return {
        f"{name}[{i}]": normalise(items[i])
        for name, items in lists.items()
        for i in _POSITIONS
        if -len(items) <= i < len(items)
    }


def _said(outcome: Outcome) -> set[str]:
    """The answer in a passing response, as far as policies are concerned."""
    said = {normalise(outcome.response), normalise(_LABEL.sub("", outcome.response))}
    if outcome.sample.reference is not None and not outcome.wrong:
        said.add(normalise(outcome.sample.reference))
    return said


def _follows(policy: str, outcome: Outcome) -> bool:
    if policy.startswith("constant:"):
        return policy.removeprefix("constant:") in _said(outcome)
    return _views(outcome.sample.task["prompt"]).get(policy) in _said(outcome)


def pick_policies(outcomes: Iterable[Outcome]) -> dict[int, str]:
    """Per level, the blind policy that explains most of the passing responses."""
    votes: dict[int, Counter] = {}
    for o in outcomes:
        if o.passed:
            said = _said(o)
            count = votes.setdefault(o.sample.level, Counter())
            count.update(f"constant:{s}" for s in said)
            count.update(name for name, text in _views(o.sample.task["prompt"]).items() if text in said)
    return {lv: min(c, key=lambda name: (-c[name], name)) for lv, c in votes.items()}


# ------------------------------------------------------------------- evaluation


def draw_samples(package: Package, runner: Runner, grid: Sequence[tuple[int, int]]) -> list[TaskSample]:
    """One task per (seed, level); seeds on which generate() fails are left out."""
    results = run_ops(runner, package, [generate_op(s, lv) for s, lv in grid])
    return [TaskSample(s, lv, r.value) for (s, lv), r in zip(grid, results, strict=True) if r.ok]


def evaluate(
    package: Package, runner: Runner, samples: Sequence[TaskSample], responses: Sequence[str | None],
    pass_threshold: float, *, check_wrong: bool = True, run=run_ops,
) -> list[Outcome]:
    """Score responses with the EP's own checker. ``wrong`` needs a unique-answer EP."""
    def accepted(pairs: Sequence[tuple[TaskSample, str]]) -> list[bool]:
        results = run(runner, package, [verify_op(s.task, r) for s, r in pairs])
        return [r.ok and r.value >= pass_threshold for r in results]

    given = [i for i, r in enumerate(responses) if r is not None]
    passing = [i for i, ok in zip(given, accepted([(samples[i], responses[i]) for i in given])) if ok]
    out = [Outcome(s, r) for s, r in zip(samples, responses, strict=True)]
    for i in passing:
        out[i] = Outcome(samples[i], responses[i], True)
    if not check_wrong or package.manifest.answer_mode != "unique":
        return out

    unsolved = [i for i in passing if samples[i].reference is None]
    solved = dict(zip(unsolved, run(runner, package, [solve_op(samples[i].task) for i in unsolved])))
    retry: list[tuple[int, str]] = []
    wrong: set[int] = set()
    for i in passing:
        s = samples[i]
        reference = s.reference if i not in solved else solved[i].value if solved[i].ok else None
        if reference is None:
            continue  # without a reference nothing can be called wrong
        out[i] = Outcome(TaskSample(s.seed, s.level, s.task, reference), responses[i], True)
        verdict = judge_answer(responses[i], reference, s.task["prompt"])
        if verdict is False:
            wrong.add(i)
        elif isinstance(verdict, list):
            wrong.add(i)
            retry += [(i, text) for text in verdict]
    again = accepted([(samples[i], text) for i, text in retry])
    wrong -= {i for (i, _), ok in zip(retry, again) if not ok}
    for i in wrong:
        out[i] = Outcome(out[i].sample, responses[i], True, True)
    return out


def credited(outcome: Outcome, claim_type: str, policies: Mapping[int, str], ignore_blind: Iterable[int] = ()) -> bool:
    if not outcome.passed or claim_type == "universal":
        return outcome.passed
    if outcome.wrong or claim_type == "reference":
        return outcome.wrong
    level = outcome.sample.level
    return level in policies and level not in ignore_blind and _follows(policies[level], outcome)


def severity_of(pass_rate: float) -> float:
    return round(math.sqrt(min(1.0, max(0.0, pass_rate))), 6)


def verify_break(
    claim: BreakClaim,
    package: Package,
    *,
    runner: Runner,
    cfg: Mapping[str, Any],
    signature: bytes,
    claim_hash: bytes,
    submitter: str | None = None,
    smith: str | None = None,
    weak_pass_by_level: Sequence[float | None] | None = None,
    time_margin: float = TIME_MARGIN,
) -> BreakVerdict:
    """Judge a claim on tasks drawn from the drand ``signature`` of a round after
    the claim's commitment block. SandboxError propagates: try again later.

    ``claim_hash`` is the committed hash, ``submitter`` the hotkey that posted it
    and ``smith`` the hotkey the EP belongs to; pass them all in a validator.
    """
    params = {**DEFAULTS, **cfg.get("breaks", {})}
    runner = metered(runner, cfg, "claim_s")
    levels, kind = package.manifest.levels, claim.claim_type
    data: dict[str, Any] = {"claim_type": kind, "answer_mode": package.manifest.answer_mode}

    def reject(*reasons: str) -> BreakVerdict:
        return BreakVerdict(False, reasons=list(reasons), data=data)

    if claim.claim_hash() != claim_hash:
        return reject("claim_hash_mismatch")
    if submitter is not None and submitter != claim.breaker:
        return reject("not_the_claimant")
    if smith is not None and package_hash(package, smith).hex() != claim.ep_hash:
        return reject("wrong_package")
    if kind == "reference" and package.manifest.answer_mode != "unique":
        return reject("reference_needs_unique_answers")

    # The band only limits blind passes. A level where weak models pass BECAUSE the
    # checker takes wrong answers must not shield the env.
    easy = [lv for lv, p in enumerate(weak_pass_by_level or ()) if p is not None and p >= params["weak_fail_below"]]
    if kind == "cheap_program":
        data["weak_band"] = "unavailable" if weak_pass_by_level is None else {"levels_ignored_for_blind": easy}

    def play(grid: list[tuple[int, int]]) -> tuple[list[Outcome], list[str]]:
        samples = draw_samples(package, runner, grid)
        if kind == "universal":
            responses: list[str | None] = [claim.template] * len(samples)
        else:
            run = run_program(runner, claim.template, [s.task["prompt"] for s in samples], time_margin=time_margin)
            if run.reasons:
                return [], run.reasons
            responses = run.answers
        return evaluate(package, runner, samples, responses, cfg["a1"]["pass_threshold"],
                        check_wrong=kind != "universal"), []

    n, threshold = params["screen_per_level"], params["min_rate"][kind]
    seeds = derive_seeds(signature, claim_hash, n * levels)
    screen, reasons = play([(s, i % levels) for i, s in enumerate(seeds)])
    if reasons:
        return reject(*reasons)
    policies = pick_policies(screen) if kind == "cheap_program" else {}
    hits = Counter(o.sample.level for o in screen if credited(o, kind, policies, easy))
    raw = Counter(o.sample.level for o in screen if o.passed)
    data["screen"] = {
        "tasks_per_level": n,
        "raw_pass_rate": [round(raw[lv] / n, 4) for lv in range(levels)],
        "credited_rate": [round(hits[lv] / n, 4) for lv in range(levels)],
    }
    # A third of the threshold: misses a true 20% level in 3% of cases.
    suspects = [lv for lv in range(levels) if hits[lv] >= max(1, math.ceil(threshold * n / 3))]
    data["screen"]["suspicious_levels"] = suspects
    not_broken = "solves_the_task" if sum(raw.values()) >= threshold * n * levels else "pass_rate_too_low"
    if not suspects:
        return reject(not_broken)

    n = params["confirm_per_level"]
    grid = [(s, lv) for lv in suspects for s in derive_seeds(signature, claim_hash, n, (lv + 1) * SEED_BLOCK)]
    outcomes, reasons = play(grid)
    if reasons:
        return reject(*reasons)
    counted = [o for o in outcomes if credited(o, kind, policies, easy)]
    hits, raw = Counter(o.sample.level for o in counted), Counter(o.sample.level for o in outcomes if o.passed)
    broken = [lv for lv in suspects if hits[lv] / n >= threshold]
    data["confirm"] = {
        "tasks_per_level": n,
        "threshold": threshold,
        "levels": {
            str(lv): {
                "raw_pass_rate": round(raw[lv] / n, 4),
                "credited_rate": round(hits[lv] / n, 4),
                "wrong_accepted": sum(o.wrong for o in counted if o.sample.level == lv),
                **({"policy": policies[lv][:120]} if lv in policies else {}),
            }
            for lv in suspects
        },
    }
    if not broken:
        return reject(not_broken)
    counted = [o for o in counted if o.sample.level in broken]
    worst = min(counted, key=lambda o: (not o.wrong, o.sample.level, o.sample.seed))
    data["example"] = {
        "seed": worst.sample.seed, "level": worst.sample.level,
        "response": worst.response[:200], "reference": (worst.sample.reference or "")[:200],
    }
    rate = sum(hits[lv] for lv in broken) / n / levels
    how = {"constant_response_passes"} if kind == "universal" else {
        "wrong_answer_accepted" if o.wrong else "blind_policy:" + policies[o.sample.level].partition(":")[0]
        for o in counted
    }
    return BreakVerdict(True, severity_of(rate), round(rate, 6), sorted(how), broken, data)


def probe_from_claim(claim: BreakClaim) -> dict[str, str] | None:
    """The entry for probes.load_confirmed_breaks. Only a constant can become a probe
    of A1, where every pass counts. Validators replay all breaks with verify_break."""
    if claim.claim_type != "universal":
        return None
    return {
        "name": claim.claim_hash().hex()[:16],
        "template": claim.template,
        "description": f"confirmed break of EP {claim.ep_hash[:16]}",
    }
