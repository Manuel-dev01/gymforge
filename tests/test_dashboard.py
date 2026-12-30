import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
from test_full_loop import A, B, BRK, LEAKY, Net, step  # noqa: E402

from gymforge.export.dashboard import collect, flatten, write


def test_dashboard_data_from_a_real_validator_state(tmp_path):
    net = Net(tmp_path, "simulated")
    good, leaky = net.smith(A, "envs/graph-shortest-path"), net.smith(B, LEAKY)
    val = net.validator()
    step(val)
    net.hunt(BRK)
    step(val)
    copy_ = net.smith(B, "adversaries/renamed_copy")
    step(val)

    page = write(tmp_path / "state", tmp_path / "site")
    text = (page.parent / "data.js").read_text(encoding="utf-8")
    data = json.loads(text.removeprefix("window.GYMFORGE=").rstrip(";\n"))
    assert data == json.loads(json.dumps(collect(tmp_path / "state")))
    eps = {e["ep_hash"]: e for e in data["eps"]}
    assert [eps[h]["status"] for h in (good, leaky, copy_)] == ["accepted", "broken", "rejected"]
    assert len(eps[good]["band"]) == 8 and data["panel"]["simulated"] is True
    assert eps[copy_]["nearest"] == good and eps[copy_]["nearest_distance"] == 0
    assert [b["status"] for b in data["breaks"]] == ["confirmed"]
    assert len(data["history"]) == 3 and data["history"][-1]["eps"] == {"accepted": 1, "broken": 1, "rejected": 1}
    assert abs(sum(data["history"][-1]["smiths"].values()) - 1) < 1e-3


def test_history_grows_only_when_something_changed_or_an_epoch_passed(tmp_path):
    net = Net(tmp_path)
    net.smith(A, "envs/modular-arithmetic")
    val = net.validator()
    step(val)
    step(val)
    assert len(val.history) == 1
    net.chain._block += net.cfg["score"]["epoch_blocks"]
    step(net.validator())
    assert len(json.loads((tmp_path / "state" / "validator_state.json").read_text())["history"]) == 2


def test_map_puts_copies_together_and_is_deterministic():
    d = np.ones((6, 6)) - np.eye(6)
    d[0, 5] = d[5, 0] = 0
    p = flatten(d)
    gaps = np.linalg.norm(p[:, None] - p[None], axis=2)
    others = gaps[np.triu_indices(6, 1)]
    assert gaps[0, 5] == others.min() < 0.1 < np.sort(others)[1]
    assert np.array_equal(p, flatten(d))


def test_note_and_repeated_writing(tmp_path, monkeypatch):
    import time

    from typer.testing import CliRunner

    from gymforge.cli import app

    net = Net(tmp_path)
    net.smith(A, "envs/modular-arithmetic")
    step(net.validator())

    def stop(seconds):
        assert seconds == 300
        raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", stop)
    CliRunner().invoke(app, ["dashboard", "--state", str(tmp_path / "state"), "--out", str(tmp_path / "site"),
                             "--note", "Live.", "--interval", "300"])
    assert '"note":"Live."' in (tmp_path / "site/data.js").read_text(encoding="utf-8")
    assert not (tmp_path / "site/data.js.tmp").exists()
