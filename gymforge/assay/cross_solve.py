"""Cross-solving: does an older package's own solver already solve a newer one's tasks?

A disguise can change the words of a prompt, the code and the names of the fields, but the task
stays the same, and so the original's solve() still finds the right answers. To ask it, the new
task has to be handed over in the layout the old solver knows:

  layout   the structure of an EP's ``meta``, learnt from its tasks: which fields, lists and
           records there are, and what kind of value sits in each place
  recipe   how to rebuild the old layout out of the new one. A recipe renames fields, picks and
           reorders them, turns records into lists and back, puts columns together to rows or
           takes them apart, and reads digits as text. It can't calculate, so a right answer
           always comes from the old solver.

Only the values are handed over, never the prompt: otherwise an early package could look out for
words of tasks that others will publish later. Fields that hold the answer are left out, or any
solver that reads such a field would seem to solve everything.

Evadable: whoever lays the same task out in a really different structure is not found here. Two
rules keep a script from getting there by encoding: what is in meta must be in the prompt
(``hidden_share``), and the prompt's numbers must be in meta in one piece (``broken_up_share``).
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from typing import Any, Iterator, Mapping, Sequence

from gymforge.assay.a0_conformance import split_ops
from gymforge.assay.probes import normalise
from gymforge.assay.types import StageResult
from gymforge.breakers.verify_break import judge_answer
from gymforge.ep.spec import Package, solve_op
from gymforge.sandbox.base import Runner

Layout = Any  # "i" "f" "s" "b" "n" | "?" | ["L", x] | ["D", x] | ["T", keys or None, [x, ...]]
# "=" | ["plain", r] | "str" | "int" | ["each", r] | ["values", r] | ["in", key, r] | ["column", where, r]
# | ["pick", keys or None, [[where, r], ...]] | ["zip", the same]. Where None: the whole value.
Recipe = Any

MAX_DEPTH = 6
MAX_FIELDS = 24
MAX_RECORD = 8  # a list that always has this many items or fewer may be a record
MAX_RECIPES = 128
MAX_STEPS = 50_000  # of the search for recipes
PER_FIELD = 6  # recipes for one field, out of one place
PROBE_TASKS = 4  # per recipe, before the best ones get all tasks
FINALISTS = 3
MIN_DIGITS = 20  # per task, in numbers of two digits or more
OPTION_TASKS = 3  # a word in this many of the tasks is the name of an option

_KINDS = {bool: "b", int: "i", float: "f", str: "s", type(None): "n"}


# --------------------------------------------------------------------- layout


def layout_of(values: Sequence[Any], depth: int = 0) -> Layout:
    """The structure that all ``values`` share; "?" where they have none."""
    kinds = {type(v) for v in values}
    if not values or depth > MAX_DEPTH:
        return "?"
    if kinds == {dict}:
        keys = [k for k in values[0] if all(k in v for v in values)]
        if not depth or (keys and len(keys) <= MAX_FIELDS and all(len(v) == len(keys) for v in values)):
            keys = keys[:MAX_FIELDS]
            return ["T", keys, [layout_of([v[k] for v in values], depth + 1) for k in keys]]
        return ["D", layout_of([x for v in values for x in v.values()], depth + 1)]
    if kinds == {list}:
        sizes = {len(v) for v in values}
        if len(sizes) == 1 and 1 <= (n := sizes.pop()) <= MAX_RECORD and len(values) > 1:
            return ["T", None, [layout_of([v[i] for v in values], depth + 1) for i in range(n)]]
        return ["L", layout_of([x for v in values for x in v], depth + 1)]
    return _KINDS.get(kinds.pop(), "?") if len(kinds) == 1 else "?"


def _uniform(layout: Layout) -> Layout | None:
    """What a record holds if it might as well be a list; None if its places differ."""
    if layout[0] == "T" and layout[1] is None and all(x == layout[2][0] for x in layout[2]):
        return layout[2][0]
    return None


# -------------------------------------------------------------------- recipes


class _Steps:
    """Ends a search that has gone on for too long. Layouts come from strangers, and one with many
    fields of a kind has more combinations than anybody can try. Counted, not timed, so that every
    validator stops at the same point."""

    def __init__(self, left: int):
        self.left = left

    def spent(self) -> bool:
        self.left -= 1
        return self.left < 0


def recipes(old: Layout, new: Layout, steps: _Steps) -> Iterator[Recipe]:
    """Ways to rebuild ``old`` from ``new``, the most obvious first."""
    if steps.spent():
        return
    if isinstance(old, str) or isinstance(new, str):
        if old == new:
            yield "="
        elif (old, new) == ("s", "i"):
            yield "str"
        elif (old, new) == ("i", "s"):
            yield "int"
        return
    if old[0] == new[0] == "T":
        yield from _picks(old, new, steps)
        return
    if old[0] == new[0]:
        yield from ((["each" if old[0] == "L" else "values", r]) for r in recipes(old[1], new[1], steps))
        return
    # A list that happens to have the same length in every sample looks like a record.
    a, b = old[1] if old[0] == "L" else _uniform(old), new[1] if new[0] == "L" else _uniform(new)
    if a is not None and b is not None and "D" not in (old[0], new[0]):
        yield from (["each", r] for r in recipes(a, b, steps))


def _picks(old: Layout, new: Layout, steps: _Steps) -> Iterator[Recipe]:
    _, keys, wanted = old
    _, names, offered = new
    where = names if names is not None else list(range(len(offered)))
    # Per wanted field: what it uses up, where it is found, and how it is rebuilt.
    options: list[list[tuple[frozenset[Any], Any, Recipe]]] = []
    for i, want in enumerate(wanted):
        order = sorted(range(len(offered)), key=lambda j: (keys is None or where[j] != keys[i], j != i, j))
        found = [(frozenset([j]), where[j], r) for j in order for r in itertools.islice(recipes(want, offered[j], steps), PER_FIELD)]
        if want[0] == "L":
            found += itertools.islice(_from_columns(want[1], where, offered, steps), PER_FIELD)
            found += [
                (frozenset([(j, k)]), where[j], ["column", part, r])
                for j in order if offered[j][0] == "L" and offered[j][1][0] == "T"
                for k, part in enumerate(offered[j][1][1] or range(len(offered[j][1][2])))
                for r in itertools.islice(recipes(want[1], offered[j][1][2][k], steps), 2)
            ]
        if not found:
            return
        options.append(found)

    def assign(i: int, used: frozenset[Any]) -> Iterator[list[list[Any]]]:
        if i == len(options):
            yield []
            return
        for uses, place, r in options[i]:
            if steps.spent():
                return
            if not uses & used:
                for rest in assign(i + 1, used | uses):
                    yield [[place, r], *rest]

    yield from (["pick", keys, parts] for parts in assign(0, frozenset()))


def _from_columns(
    row: Layout, where: Sequence[Any], offered: Sequence[Layout], steps: _Steps,
) -> Iterator[tuple[frozenset[Any], Any, Recipe]]:
    """A table that is stored as one list per column."""
    columns = [j for j, x in enumerate(offered) if x[0] == "L"]
    if row[0] != "T" or len(row[2]) < 2 or len(columns) < len(row[2]):
        return
    table = ["T", [where[j] for j in columns], [offered[j][1] for j in columns]]
    if any(x[0] == "L" for x in table[2]):  # lists of lists are tables of their own
        return
    for _, keys, parts in _picks(row, table, steps):
        yield frozenset(columns[table[1].index(place)] for place, _ in parts), None, ["zip", keys, parts]


def _plain(value: Any, top: bool = True) -> Any:
    """The same with every record as a list, whatever its fields are called."""
    if isinstance(value, dict):
        return {k: _plain(v, False) for k, v in value.items()} if top else [_plain(v, False) for v in value.values()]
    return [_plain(v, False) for v in value] if isinstance(value, list) else value


def layouts_of(metas: Sequence[Mapping[str, Any]]) -> list[Layout]:
    """As the data is, and with records as lists if that makes a difference: records too varied
    to have a layout of their own may have one then."""
    plain = [_plain(m) for m in metas]
    return [layout_of(metas), *([layout_of(plain)] if plain != list(metas) else [])]


def fits(old: Sequence[Layout], new: Sequence[Layout], limit: int = MAX_RECIPES) -> list[Recipe]:
    """Up to ``limit`` recipes worth trying. A wrapper around the whole of ``new`` is taken off as well."""
    if not old or not old[0][2]:
        return []
    want, found, steps = old[0], [], _Steps(MAX_STEPS)
    for n, have in enumerate(new):
        ways = [(None, recipes(want, have, steps))]
        if have[1]:
            ways += [(key, recipes(want, x, steps)) for key, x in zip(have[1], have[2]) if x[0] == "T"]
        for key, r in ((key, r) for key, rs in ways for r in rs):
            if len(found) >= limit:
                return found
            r = r if key is None else ["in", key, r]
            found.append(["plain", r] if n else r)
    return found


class DoesNotFit(Exception):
    pass


def apply(recipe: Recipe, value: Any) -> Any:
    """Raises DoesNotFit if this value isn't laid out like those the recipe was made for."""
    if recipe == "=":
        return value
    try:
        if recipe[0] == "plain":
            return apply(recipe[1], _plain(value))
        if recipe == "str":
            return str(value)
        if recipe == "int":
            return int(value)
        kind = recipe[0]
        if kind == "in":
            return apply(recipe[2], value[recipe[1]])
        if kind == "each":
            return [apply(recipe[1], x) for x in (value.values() if isinstance(value, dict) else value)]
        if kind == "values":
            return {k: apply(recipe[1], x) for k, x in value.items()}
        if kind == "column":
            return [apply(recipe[2], row[recipe[1]]) for row in value]
        if kind == "zip":
            columns = [value[where] for where, _ in recipe[2]]
            if len({len(c) for c in columns}) != 1:
                raise DoesNotFit("columns of different length")
            rows = [[apply(r, x) for (_, r), x in zip(recipe[2], row)] for row in zip(*columns)]
            return rows if recipe[1] is None else [dict(zip(recipe[1], row)) for row in rows]
        parts = [apply(r, value if where is None else value[where]) for where, r in recipe[2]]
        return parts if recipe[1] is None else dict(zip(recipe[1], parts))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
        raise DoesNotFit(repr(exc)) from exc


# ---------------------------------------------------------------- what is hidden

_NUMBER = re.compile(r"[0-9]{2,}")
_WORD = re.compile(r"[^\W\d][\w-]*")


def _atoms(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for x in value:
            yield from _atoms(x)
    elif value is not None and not isinstance(value, bool):
        yield re.sub(r"\s+", "", str(value)).lstrip("-").casefold()


def hidden_share(prompts: Sequence[str], metas: Sequence[Mapping[str, Any]]) -> float:
    """How much of the data in ``metas`` the prompts don't show, in characters.

    Words that recur are names of options ("month_end") and may be told otherwise in the prompt.
    Single characters are found in any prompt, so they say nothing.
    """
    per_task = [{a for a in _atoms(m) if len(a) > 1} for m in metas]
    tasks_with = Counter(a for atoms in per_task for a in atoms)
    hidden = total = 0
    for prompt, atoms in zip(prompts, per_task):
        shown = re.sub(r"\s+", "", prompt).casefold()
        data = [a for a in atoms if tasks_with[a] < OPTION_TASKS or not _WORD.fullmatch(a)]
        total += sum(map(len, data))
        hidden += sum(len(a) for a in data if a not in shown)
    return round(hidden / total, 4) if total else 0.0


def broken_up_share(prompts: Sequence[str], metas: Sequence[Mapping[str, Any]]) -> float:
    """How many of the prompts' numbers ``metas`` doesn't hold in one piece, in characters.

    0 if there are too few numbers to tell. A number that most prompts contain belongs to the wording.
    """
    per_prompt = [set(_NUMBER.findall(p)) for p in prompts]
    prompts_with = Counter(n for numbers in per_prompt for n in numbers)
    missing = total = 0
    for numbers, meta in zip(per_prompt, metas):
        numbers = [n for n in numbers if 2 * prompts_with[n] <= len(prompts)]
        held = " ".join(_atoms(meta))
        total += sum(map(len, numbers))
        missing += sum(len(n) for n in numbers if n not in held)
    return round(missing / total, 4) if total >= MIN_DIGITS * len(prompts) else 0.0


def without_answers(metas: Sequence[Mapping[str, Any]], answers: Sequence[str]) -> list[dict[str, Any]]:
    """``metas`` without the top-level fields that give the answer away."""
    told = lambda k: 2 * sum(  # noqa: E731
        k in m and not isinstance(m[k], (dict, list)) and normalise(str(m[k])) == normalise(a) for m, a in zip(metas, answers)
    ) > len(metas)
    leaky = {k for k in {k for m in metas for k in m} if told(k)}
    return [{k: v for k, v in m.items() if k not in leaky} for m in metas]


# ------------------------------------------------------------------- solving


def add_to_novelty(a4: StageResult, crossed: Mapping[str, dict[str, Any] | None], cfg: Mapping[str, Any]) -> None:
    """Lower the novelty in an A4 result by what earlier solvers, by EP hash, could solve."""
    tasks = cfg["a4"]["centroid_prompts"]
    kept = {h: share_kept(c["solved"], tasks, cfg) for h, c in crossed.items() if c}
    a4.data["solvers_tried"] = len(kept)
    if not kept or min(kept.values()) == 1:
        return
    best = min(kept, key=lambda h: (-crossed[h]["solved"], h))
    a4.data["solved_by_earlier"] = {"ep_hash": best, "tasks": tasks, **crossed[best]}
    a4.data["novelty"] = min(a4.data["novelty"], kept[best])
    if kept[best] == 0:
        a4.passed, a4.reasons = False, [*a4.reasons, "novelty:solved_by_earlier"]


def share_kept(solved: int, tasks: int, cfg: Mapping[str, Any]) -> float:
    """What is left of the newer EP's novelty."""
    rule, share = cfg["a4"]["cross_solve"], solved / tasks
    if share >= rule["copy_from"]:
        return 0.0
    return 1.0 if share <= rule["ignore_below"] else 1.0 - share


def cross_solve(
    old: Package, old_layouts: Sequence[Layout], metas: Sequence[Mapping[str, Any]], answers: Sequence[str], levels: int, runner: Runner,
) -> dict[str, Any] | None:
    """How many of a newer EP's tasks ``old`` solves, given their data and right ``answers``.

    Task i is of level i % levels. None if no recipe fits. An op that isn't answered, for whatever
    reason, isn't solved: a solver that takes long for somebody else's tasks proves nothing.
    SandboxError propagates.
    """
    found = fits(old_layouts, layouts_of(metas))
    if not found:
        return None

    def right(jobs: Sequence[tuple[Recipe, int]]) -> list[bool]:
        """One run of the old solver."""
        ops, where, out = [], [], [False] * len(jobs)
        for n, (recipe, i) in enumerate(jobs):
            try:
                ops.append(solve_op({"prompt": "", "meta": apply(recipe, metas[i])}))
                where.append(n)
            except DoesNotFit:
                pass
        for n, r in zip(where, (r for chunk in split_ops(ops) for r in runner.run(old, chunk))):
            out[n] = r.ok and judge_answer(r.value, answers[jobs[n][1]], "") is True
        return out

    def scores(chosen: Sequence[Recipe], tasks: Sequence[int]) -> list[int]:
        hits = right([(r, i) for r in chosen for i in tasks])
        return [sum(hits[k * len(tasks):(k + 1) * len(tasks)]) for k in range(len(chosen))]

    # The easiest tasks choose the recipe: on hard ones a solver can spend its whole time on a wrong one.
    easy = [i for i in range(len(metas)) if i % levels < 2][:PROBE_TASKS]
    first = scores(found, easy)
    best = [r for r, n in zip(found, first) if n and n == max(first)][:FINALISTS]
    final = scores(best, range(len(metas))) if best else [0]
    top = max(range(len(final)), key=lambda k: (final[k], -k))
    return {"recipe": (best or found)[top], "recipes_tried": len(found), "solved": final[top], "tasks": len(metas)}
