import json

import pytest
from typer.testing import CliRunner

from gymforge import cli
from gymforge.assay.pipeline import SEED_BLOCK, SEED_START, STAGES, assay
from gymforge.assay.report import AssayReport
from gymforge.assay.types import StageResult
from gymforge.chain.seeds import derive_seeds
from helpers_assay import CFG, VERIFY, FakeRunner, make, static_ok  # noqa: F401

pytestmark = pytest.mark.usefixtures("static_ok")
SIG, EP_HASH = b"\x01" * 48, bytes(range(32))


def run(package=None, **kw):
    return assay(package or make(), runner=FakeRunner(), cfg=CFG, signature=SIG, ep_hash=EP_HASH,
                 drand_round=7, hotkey="5Test", commit_block=11, **kw)


def test_accepted_report_round_trips_and_is_reproducible():
    report = run()
    assert (report.verdict, report.q, report.reasons) == ("accepted", 1.0, [])
    assert report.q_basis.startswith("placeholder")
    assert (report.stages_run, report.stages_not_run) == (["A0", "A1"], ["A2", "A3", "A4"])
    again = AssayReport.from_json(report.to_json(indent=2))
    assert again.digest() == report.digest() == run().digest()
    assert again.stages[1].data["reference_pass_rate"] == 1.0


def test_tampering_is_detected():
    raw = json.loads(run().to_json())
    raw["q"] = 0.5
    with pytest.raises(ValueError, match="digest"):
        AssayReport.from_dict(raw)


def test_rejection_short_circuits():
    called = []
    report = run(make(verify="\ndef verify(task, response):\n    return 1.0\n"),
                 extra_stages=[lambda ctx: called.append(1)])
    assert (report.verdict, report.q, report.q_basis) == ("rejected", 0.0, "rejected")
    assert "A1:probe:empty" in report.reasons
    assert report.stages_run == ["A0", "A1"] and not called


def test_extra_stages_see_context_and_disjoint_seeds():
    def a2(ctx):
        assert ctx.result("A1").passed
        return StageResult("A2", True, [], {"seeds": ctx.seeds("A2", 48)})

    report = run(extra_stages=[a2], score=lambda ctx: 0.25)
    assert (report.q, report.q_basis) == (0.25, "scored")
    assert report.stages_run == ["A0", "A1", "A2"]
    assert report.seed_ranges["A2"] == [SEED_START["A2"], 48]
    assert report.stages[2].data["seeds"] == derive_seeds(SIG, EP_HASH, 48, SEED_START["A2"])
    # An auditor can recompute the sampled tasks from the report alone.
    start, _ = report.seed_ranges["A1"]
    assert [s["seed"] for s in report.stages[1].data["samples"]] == derive_seeds(SIG, EP_HASH, 64, start)


def test_seed_ranges_are_disjoint():
    starts = [SEED_START[s] for s in STAGES]
    assert all(b - a >= SEED_BLOCK for a, b in zip(starts, starts[1:]))


def test_cli_probes_lists_the_battery():
    result = CliRunner().invoke(cli.app, ["probes"])
    assert result.exit_code == 0 and "cross_seed_swap" in result.output


@pytest.mark.parametrize("verify, code, text", [
    (VERIFY, 0, "ACCEPTED"), ("\ndef verify(task, response):\n    return 1.0\n", 1, "REJECTED"),
])
def test_cli_assay(monkeypatch, tmp_path, verify, code, text):
    loader = pytest.importorskip("gymforge.ep.loader")
    runner = pytest.importorskip("gymforge.sandbox.runner")
    monkeypatch.setattr(loader, "load_dir", lambda path: make(verify=verify))
    monkeypatch.setattr(runner, "get_runner", lambda allow_insecure=False: FakeRunner())
    result = CliRunner().invoke(cli.app, ["assay", str(tmp_path)])
    assert result.exit_code == code, result.output
    assert text in result.output and "NOT an on-chain seed" in result.output and "INSECURE" in result.output
    as_json = CliRunner().invoke(cli.app, ["assay", str(tmp_path), "--json"])
    assert as_json.exit_code == code
    assert AssayReport.from_json(as_json.output).drand_round == 1
