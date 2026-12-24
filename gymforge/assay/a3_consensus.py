"""A3 Consensus-disagreement: do strong models agree with each other against solve()?

    rate = disagreements / max(comparable, ceil(tasks / 2))

A task is comparable when at least two strong models gave a complete answer. It
is a disagreement when at least two of them give the same normalised answer, that
answer isn't the reference, and verify() accepted it from none of them. The floor
on the denominator stops a handful of comparable tasks from deciding, and because
only comparable tasks count above it, an EP can't dilute the rate by provoking
truncated replies.

"I cannot work this out" is not an answer, even when two models say it in the same
words. A reply counts if it has an "Answer:" line or, for prompts that ask for the bare
value, if the whole of it has the shape and about the length of the reference.
"""

from __future__ import annotations

import math
import re
import unicodedata
from fractions import Fraction
from typing import Any, Mapping

from gymforge.assay.a2_learnability import Transcripts, answer_kind, answer_tail, extract_answer
from gymforge.assay.types import StageResult
from gymforge.ep.spec import Package

_NUMBER_RE = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:/\d+|e[-+]?\d{1,3})?")
_WRAPPERS = (("$$", "$$"), ("$", "$"), ("`", "`"), ("**", "**"), ('"', '"'), ("'", "'"), (r"\(", r"\)"))


def normalize_answer(text: str) -> str:
    """Canonical form in which formatting differences vanish but values don't."""
    s = unicodedata.normalize("NFKC", text).replace("\u2212", "-").strip().casefold()
    before = None
    while s != before:
        before = s
        s = s.strip().rstrip(".").strip()
        for a, b in _WRAPPERS:
            if len(s) > len(a) + len(b) and s.startswith(a) and s.endswith(b):
                s = s[len(a) : -len(b)]
        boxed = re.fullmatch(r"\\(?:boxed|text)\{(.*)\}", s, re.DOTALL)
        if boxed:
            s = boxed.group(1)
    s = " ".join(s.split())
    number = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", s) if re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", s) else s
    if len(number) <= 400 and _NUMBER_RE.fullmatch(number):
        try:
            return str(Fraction(number))
        except (ValueError, ZeroDivisionError):
            pass
    return re.sub(r"\s*([,;:\[\](){}<>=+*/|-])\s*", r"\1", s)


def states_an_answer(text: str, reference: str) -> bool:
    if answer_tail(text):
        return True
    text, reference = text.strip(), extract_answer(reference)
    return answer_kind(text) == answer_kind(reference) and len(text.split()) <= len(reference.split()) + 1


def run_a3(
    package: Package,
    transcripts: Transcripts,
    references: Mapping[int, str] | None,
    cfg: Mapping[str, Any],
) -> StageResult:
    """``references`` maps task index -> solve() output; None uses the transcripts' own."""
    a3 = cfg["a3"]
    label = {"simulated": transcripts.simulated, "panel_version": transcripts.panel_version}
    if package.manifest.answer_mode != "unique":
        return StageResult(
            "A3", True, [], {**label, "skipped": "verifier_mode", "rate": None, "multiplier": 1.0}
        )
    if sum(tier == "strong" for _, tier in transcripts.models) < 2:
        raise ValueError("A3 needs at least two strong models")
    if references is None:
        references = transcripts.references()

    by_task: dict[int, list] = {i: [] for i in references}
    for r in transcripts.records:
        if r.tier == "strong" and r.status == "ok" and r.task in by_task and (
            r.passed or states_an_answer(r.text, references[r.task])
        ):
            by_task[r.task].append(r)
    comparable, cases = 0, []
    for i, records in sorted(by_task.items()):
        if len(records) < 2:
            continue
        comparable += 1
        reference = normalize_answer(extract_answer(references[i]))
        accepted, votes = set(), {}
        for r in records:
            answer = normalize_answer(extract_answer(r.text))
            if r.passed:
                accepted.add(answer)
            elif answer:
                votes.setdefault(answer, []).append(r.model)
        for answer, models in votes.items():
            if len(models) >= 2 and answer != reference and answer not in accepted:
                sample = transcripts.samples[i]
                cases.append(
                    {
                        "task": i, "seed": sample.seed, "level": sample.level, "models": models,
                        "consensus": answer[:200], "reference": reference[:200],
                    }
                )
                break
    total = len(references)
    rate = len(cases) / max(comparable, math.ceil(total / 2), 1)
    rejected = rate > a3["reject_rate"]
    penalised = not rejected and rate >= a3["penalty_rate"]
    data = {
        **label,
        "skipped": None,
        "rate": rate,
        "multiplier": 0.0 if rejected else a3["penalty"] if penalised else 1.0,
        "tasks": total,
        "comparable": comparable,
        "disagreements": cases,
    }
    return StageResult("A3", not rejected, ["consensus:reference_disputed"] if rejected else [], data)
