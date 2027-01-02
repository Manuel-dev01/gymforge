"""An earlier EP's solver, tried on the tasks of a later one."""

import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import CFG, GENERATE, SOLVE, VERIFY, FakeRunner, make  # noqa: E402
from test_audit import check, edit, ep, failures  # noqa: E402
from test_full_loop import A, B, BRK, C, step  # noqa: E402
from test_known_breaks import MAGIC, TAKE_AWAY, door, net, package  # noqa: E402, F401

from gymforge.assay import cross_solve as x  # noqa: E402
from gymforge.assay.full import NoveltyTasks, novelty_tasks  # noqa: E402
from gymforge.audit.replay import render  # noqa: E402
from gymforge.ep.loader import load_dir  # noqa: E402
from gymforge.sandbox.base import SandboxError  # noqa: E402

REPO = Path(__file__).parents[1]
GRAPH = "envs/graph-shortest-path"


def tasks_of(pkg, tag=b"s") -> NoveltyTasks:
    got = novelty_tasks(pkg, FakeRunner(), CFG, tag * 48, b"h" * 32)
    assert isinstance(got, NoveltyTasks), got
    return got


def tried(old, new):
    mine = tasks_of(new, b"n")
    return x.cross_solve(old, x.layouts_of(tasks_of(old).metas), mine.metas, mine.answers, new.manifest.levels, FakeRunner())


# ----------------------------------------------------------- layouts, recipes


def test_layouts():
    records = [{"rows": [[1, "a"], [2, "b"]], "k": 3}, {"rows": [[4, "c"]], "k": 5}]
    assert x.layout_of(records) == ["T", ["rows", "k"], [["L", ["T", None, ["i", "s"]]], "i"]]
    assert x.layout_of([{"m": {"a": 1}}, {"m": {"b": 2, "c": 3}}]) == ["T", ["m"], [["D", "i"]]]
    assert x.layout_of([{"v": 1}, {"v": "one"}]) == ["T", ["v"], ["?"]]
    assert x.layout_of([{"v": True}, {"v": False}]) == ["T", ["v"], ["b"]]  # a bool is not a number
    assert x.layout_of([]) == "?"


def rebuilt(recipe, value):
    try:
        return x.apply(recipe, value)
    except x.DoesNotFit:
        return None


@pytest.mark.parametrize("new, wanted", [
    ({"zz": 7, "links": [["a", "b", 1], ["c", "d", 2]]}, {"edges": [["a", "b", 1], ["c", "d", 2]], "k": 7}),
    ({"links": [{"p": "a", "q": "b", "w": 1}, {"p": "c", "q": "d", "w": 2}], "zz": 7}, {"edges": [["a", "b", 1], ["c", "d", 2]], "k": 7}),
    ({"all": {"links": [["a", "b", 1], ["c", "d", 2]], "zz": 7}, "v": 2, "w": {"x": 1}}, {"edges": [["a", "b", 1], ["c", "d", 2]], "k": 7}),
    ({"p": ["a", "c"], "q": ["b", "d"], "w": [1, 2], "zz": 7}, {"edges": [["a", "b", 1], ["c", "d", 2]], "k": 7}),
    ({"links": [["a", "b", 1], ["c", "d", 2]], "zz": 7}, {"p": ["a", "c"], "q": ["b", "d"], "w": [1, 2], "k": 7}),
    ({"links": [["a", "b", "1"], ["c", "d", "2"]], "zz": "7"}, {"edges": [["a", "b", 1], ["c", "d", 2]], "k": 7}),
])
def test_recipes_rebuild_the_old_layout(new, wanted):
    def longer(data):
        return {k: longer(v) if isinstance(v, dict) else v * 2 if isinstance(v, list) else v for k, v in data.items()}

    old, other = x.layouts_of([wanted, longer(wanted)]), longer(new)
    assert wanted in [rebuilt(r, new) for r in x.fits(old, x.layouts_of([new, other]))]


def test_no_recipe_for_another_kind_of_data():
    assert x.fits(x.layouts_of([{"a": [[1, 2]]}, {"a": [[1, 2]] * 2}]), x.layouts_of([{"a": "text"}, {"a": "word"}])) == []
    assert x.fits(x.layouts_of([{}]), x.layouts_of([{"a": 1}])) == []  # a solver that reads the prompt alone


def test_recipes_are_limited():
    many = {f"f{i}": i for i in range(12)}
    assert len(x.fits(x.layouts_of([many]), x.layouts_of([many]))) == x.MAX_RECIPES
    assert x.apply(x.fits(x.layouts_of([many]), x.layouts_of([many]))[0], many) == many  # the obvious one is first


@pytest.mark.parametrize("old, new", [
    ({f"f{i}": i for i in range(24)}, {f"g{i}": i for i in range(23)}),  # one too few: 23! ways to fail
    ({f"f{i}": [[1, i], [2, i]] for i in range(12)}, {f"g{i}": [[1, i], [2, i]] for i in range(11)}),
    ({f"f{i}": [i, 2, 3] for i in range(12)} | {"x": "s"}, {f"g{i}": [i, 2, 3] for i in range(24)}),
    ({"t": [[1] * 8, [2] * 8]}, {f"c{i}": [1, 2] for i in range(7)} | {"d": [[[1]]]}),
])
def test_a_hostile_layout_cannot_keep_a_validator_busy(old, new):
    longer = lambda m: {k: v * 2 if isinstance(v, list) else v for k, v in m.items()}  # noqa: E731
    began = time.process_time()
    found = x.fits(x.layouts_of([old, longer(old)]), x.layouts_of([new, longer(new)]))
    assert len(found) <= x.MAX_RECIPES and time.process_time() - began < 3


def test_a_value_that_does_not_fit():
    for recipe, value in ((["pick", ["a"], [["b", "="]]], {}), ("int", "x"), (["each", "="], 3), (["in", "a", "="], [])):
        with pytest.raises(x.DoesNotFit):
            x.apply(recipe, value)


# -------------------------------------------------------------------- solving


@pytest.mark.parametrize("copy", ["renamed_copy", "disguised_copy", "behavioural_clone"])
def test_the_original_solves_its_copies(copy):
    """The last one is attacker 5: another story, other code, other names of the fields."""
    got = tried(load_dir(REPO / GRAPH), load_dir(REPO / "adversaries" / copy))
    assert got["solved"] == got["tasks"] == 32


@pytest.mark.xfail(strict=True, reason="the data is laid out in another way: which towns are meant is not written down")
def test_a_rewrite_with_other_data_is_missed():
    from test_a4 import CLONE
    got = tried(load_dir(REPO / GRAPH), make(CLONE, "", "", levels=8))
    assert got and got["solved"] > 16


def test_the_same_data_with_another_question_is_another_task():
    add = make()
    minus = make(solve='def solve(task):\n    return str(task["meta"]["a"] - task["meta"]["b"])\n')
    got = tried(add, minus)
    assert got["recipes_tried"] == 2 and got["solved"] <= 1


def test_an_answer_in_the_data_is_not_a_solution():
    told = GENERATE.replace('{"a": a, "b": b}', '{"a": a, "b": b, "answer": str(a + b)}')
    reader = make(generate=told, solve='def solve(task):\n    return task["meta"]["answer"]\n')
    other = make(generate=told.replace("a + b)", "a * b)"), solve='def solve(task):\n    return task["meta"]["answer"]\n')
    assert "answer" not in tasks_of(other).metas[0]
    assert not (tried(reader, other) or {"solved": 0})["solved"]


def test_an_early_package_cannot_look_out_for_the_words_of_later_tasks():
    squatter = make(solve='''def solve(task):
    a, b = task["meta"]["a"], task["meta"]["b"]
    return str(a * b if "product" in task["prompt"] else a + b)
''')
    product = make(GENERATE.replace("Compute {a} + {b}", "Give the product of {a} and {b}"),
                   'def solve(task):\n    return str(task["meta"]["a"] * task["meta"]["b"])\n')
    assert tried(squatter, product)["solved"] <= 1


def test_hidden_share():
    shown = [f"Add {i * 111} and {i * 7777}." for i in range(1, 9)]
    metas = [{"a": i * 111, "b": [-i * 7777], "how": "add_up", "on": True, "z": None} for i in range(1, 9)]
    assert x.hidden_share(shown, metas) == 0  # the name of an option needn't be in the prompt
    assert x.hidden_share(shown, [{**m, "blob": f"Zm9vYmFy{i}xyz=="} for i, m in enumerate(metas)]) > 0.5
    assert x.hidden_share(shown, [{"seed": 123456 + i} for i in range(8)]) == 1


def test_broken_up_share():
    shown = [f"Add {i * 111111} and {i * 7777777} to {i * 131313}." for i in range(1, 9)]
    whole = [{"v": [i * 111111, -i * 7777777, str(i * 131313)]} for i in range(1, 9)]
    split = [{"v": [[int(c) for c in str(n).lstrip("-")] for n in m["v"]]} for m in whole]
    assert x.broken_up_share(shown, whole) == 0 and x.broken_up_share(shown, split) == 1
    assert x.hidden_share(shown, split) == 0  # the other rule doesn't see it
    assert x.broken_up_share([f"Add {i}." for i in range(10, 18)], [{}] * 8) == 0  # too little to tell


def test_varied_records_as_dicts():
    old = [{"p": [["set", 1], ["swap", 1, "a"]]}, {"p": [["set", 2], ["swap", 3, "b"]]}]
    new = [{"q": [{"a": r[0], "b": r[1]} | ({"c": r[2]} if r[2:] else {}) for r in m["p"]]} for m in old]
    assert old[0] in [rebuilt(r, new[0]) for r in x.fits(x.layouts_of(old), x.layouts_of(new))]


def test_share_kept():
    assert [x.share_kept(n, 32, CFG) for n in (0, 3, 8, 16, 32)] == [1, 1, 0.75, 0, 0]


# ------------------------------------------------------- validator and auditor


def stage(net, ep_hash):  # noqa: F811
    return json.loads((net.tmp / "state" / "reports" / f"{ep_hash}.json").read_text())["stages"][-1]


def test_a_rewritten_copy_is_paid_nothing(net):  # noqa: F811
    first = net.smith(A, GRAPH)
    clone, honest = net.smith(B, "adversaries/behavioural_clone"), net.smith(C, "envs/modular-arithmetic")
    val = net.validator()
    weights = step(val)[0]
    assert val.records[clone].reasons == ["A4:novelty:solved_by_earlier"]
    assert stage(net, clone)["data"]["solved_by_earlier"]["ep_hash"] == first
    assert val.records[first].status == val.records[honest].status == "accepted" and B not in weights
    for options in ({"sample": None}, {"runner": None}):
        result = check(net, **options)
        assert result.passed and not result.findings, render(result)


def test_hidden_data_is_refused(net):  # noqa: F811
    seeded = GENERATE.replace('{"a": a, "b": b}', '{"seed": seed, "level": level}')
    solve = '''
def solve(task):
    rng = random.Random(f"{task['meta']['seed']}:{task['meta']['level']}")
    top = 10 ** (task["meta"]["level"] + 3)
    return str(rng.randrange(top) + rng.randrange(top))
'''
    ep_hash = net.smith(A, package(net, "hidden", seeded + solve + VERIFY))
    val = net.validator()
    step(val)
    assert val.records[ep_hash].reasons == ["A4:novelty:hidden_data"]
    assert check(net, None).passed


def test_a_partly_solved_ep_is_partly_new(net):  # noqa: F811
    """A quarter of its tasks are those of an earlier EP."""
    net.smith(A, package(net, "addition", GENERATE + SOLVE + VERIFY))
    mixed = '''
def solve(task):
    a, b = task["meta"]["a"], task["meta"]["b"]
    return str(a + b if a < 1000 and b < 1000 else a * b)
'''
    ep_hash = net.smith(B, package(net, "mixed", GENERATE.replace("Compute", "Evaluate at once") + mixed + VERIFY))
    val = net.validator()
    step(val)
    data = stage(net, ep_hash)["data"]
    assert data["solved_by_earlier"]["solved"] == 8 and data["novelty"] <= 0.75


def test_a_rewritten_patch_is_still_a_patch(net):  # noqa: F811
    """A Smith may repair their own broken EP, whatever the new code looks like."""
    leaky = net.smith(A, door(net, "graph-shortest-path"))
    val = net.validator()
    step(val)
    net.claim(BRK, leaky, "universal", MAGIC)
    step(val)
    patch, thief = net.smith(A, "adversaries/behavioural_clone"), net.smith(B, "adversaries/disguised_copy")
    step(val)
    assert val.records[patch].status == "accepted" and val.records[patch].predecessor == leaky
    assert val.records[thief].status == "rejected"
    result = check(net, None)
    assert result.passed, render(result)


def test_an_outage_leaves_a_new_ep_pending_and_a_paid_one_alone(net, monkeypatch):  # noqa: F811
    net.smith(A, GRAPH)
    val = net.validator()
    step(val)
    late = net.smith(B, "adversaries/behavioural_clone")
    monkeypatch.setattr(val, "_cross", lambda *a: (_ for _ in ()).throw(SandboxError("no Docker")))
    step(val)
    assert val.records[late].status == "pending" and val._dirty
    monkeypatch.undo()
    step(val)
    assert val.records[late].status == "rejected" and not val._dirty


def test_an_ep_from_before_cross_solving_still_protects_its_task(net):  # noqa: F811
    """A broken EP isn't tested again after an upgrade, so its fingerprint has no layout."""
    first = net.smith(A, door(net, "graph-shortest-path"))
    val = net.validator()
    step(val)
    net.claim(BRK, first, "universal", MAGIC)
    step(val)
    edit(net, lambda raw: raw.update(layout=None), f"fingerprints/{first}.json")
    val = net.validator()
    clone = net.smith(B, "adversaries/behavioural_clone")
    step(val)
    assert val.records[clone].status == "rejected"


def test_the_audit_notices_a_solver_that_was_not_tried_or_lied_about(net):  # noqa: F811
    first = net.smith(A, package(net, "addition", GENERATE + SOLVE + VERIFY))
    second = net.smith(B, package(net, "take-away-2", TAKE_AWAY.replace('"pair": [small, large]', '"a": small, "b": large').replace(
        'task["meta"]["pair"]', 'task["meta"]["a"], task["meta"]["b"]').replace(", large + small}", "}")))
    val = net.validator()
    step(val)
    assert val.records[second].status == "accepted" and first in val.records[second].crossed
    assert check(net, 0).passed
    edit(net, lambda raw: ep(raw, second).update(crossed={}))
    assert "solver:missing" in failures(check(net, 0))
    edit(net, lambda raw: ep(raw, second).update(crossed={first: {"solved": 20, "recipe": "="}}))
    assert failures(check(net, 0))
    asyncio.run(asyncio.sleep(0))


def test_the_home_assay_says_the_same(monkeypatch):
    from typer.testing import CliRunner

    from gymforge import cli
    from gymforge.sandbox import runner

    monkeypatch.setattr(runner, "get_runner", lambda allow_insecure=False: FakeRunner())
    clone = str(REPO / "adversaries" / "behavioural_clone")
    alone = CliRunner().invoke(cli.app, ["assay", clone])
    assert alone.exit_code == 0, alone.output
    beside = CliRunner().invoke(cli.app, ["assay", clone, "--against", str(REPO / "adversaries")])
    assert beside.exit_code == 1 and "solve() of" in beside.output and "novelty:solved_by_earlier" in beside.output
