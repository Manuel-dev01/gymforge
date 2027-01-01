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


def test_the_website_is_written_with_pay_tests_and_manifests(tmp_path):
    from gymforge.ep.loader import load_dir

    net = Net(tmp_path)
    good, leaky = net.smith(A, "envs/graph-shortest-path"), net.smith(B, LEAKY)
    val = net.validator()
    step(val)
    net.hunt(BRK)
    step(val)
    copy_ = net.smith(B, "adversaries/renamed_copy")
    step(val)
    log = tmp_path / "metrics.jsonl"
    key = {who: net.wallets[who].hotkey.ss58_address for who in (A, B, BRK)}

    def row(block, a, b, brk):
        pay = [{"hotkey": h, "emission": x} for h, x in ((key[A], a), (key[B], b), (key[BRK], brk), ("owner", 50.0))]
        return json.dumps({"block": block, "time": block * 12, "commit_tao": 0.1, "register_tao": 0.2, "neurons": pay})

    # Two records of one round count once, and a half-written last line does not count.
    log.write_text("\n".join([row(360, 1, 2, 0), row(400, 3, 2, 0), row(720, 4, 0, 1.5), '{"block": 10']), encoding="utf-8")
    site = tmp_path / "site"
    write(tmp_path / "state", site, site=True, metrics=log, note="</script><b>")
    text = (site / "data.js").read_text(encoding="utf-8")
    assert "</" not in text
    data = json.loads(text.removeprefix("window.GYMFORGE=").rstrip(";\n"))
    assert data["note"] == "</script><b>"
    assert data["emission"]["rounds"] == [[400, 4800, 5, 0], [720, 8640, 4, 1.5]]
    assert data["emission"]["by"] == {key[A]: 4, key[B]: 0, key[BRK]: 1.5} and data["emission"]["commit_tao"] == 0.1
    eps = {e["ep_hash"]: e for e in data["eps"]}
    package = load_dir(Path("envs/graph-shortest-path"))
    assert eps[good]["skills"] == list(package.manifest.skill_tags) and eps[good]["about"] == package.manifest.description
    assert eps[good]["tests"]["A1"] is True and eps[good]["junk"] > 20
    assert eps[good]["nearest"] == leaky  # not the refused copy, which is nearer
    assert eps[copy_]["nearest"] == good and eps[copy_]["tests"]["A4"] is False
    assert "gymforge" in (site / "dashboard.html").read_text(encoding="utf-8").lower()
    assert (site / "index.html").read_bytes() != (site / "dashboard.html").read_bytes()


def test_every_file_the_website_links_to_exists():
    import re

    from gymforge.export.dashboard import SITE

    made = {"data.js", "dashboard.html"}  # written next to the site
    pages = sorted(SITE.glob("*.html"))
    assert len(pages) == 8
    for file in [*pages, *(f for f in SITE.glob("assets/*.js") if f.name not in ("three.min.js", "samples.js"))]:
        for link in re.findall(r"""(?:href|src)\s*=\s*["']([\w./-]+\.(?:html|js|css|svg|woff2))""", file.read_text(encoding="utf-8")):
            assert link in made or (SITE / link).exists(), f"{file.name}: {link}"


def test_the_commands_on_the_website_parse():
    """Somebody will paste them."""
    import re
    import shlex

    import typer

    from gymforge.cli import app
    from gymforge.export.dashboard import SITE

    cli, seen = typer.main.get_command(app), set()
    for name in ("build.js", "break.js"):
        text = (SITE / "assets" / name).read_text(encoding="utf-8").replace("\\\\\n", " ").replace("\\\\\\n", " ")
        for line in re.findall(r"(?:^|[`'])gymforge ([a-z]+ [^`'\n]+)", text, re.M):
            command, *args = shlex.split(line)
            args = ["envs/modular-arithmetic" if a == "my-envs/my-task" else "envs" if a in ("my-envs", "attacks") else a for a in args]
            cli.commands[command].make_context(command, args)
            seen.add(command)
    assert seen >= {"assay", "smith", "breaker", "forge"}


def test_the_sample_tasks_on_the_website_match_the_code():
    import hashlib

    from gymforge.export.dashboard import SITE

    text = (SITE / "assets/samples.js").read_text(encoding="utf-8")
    samples = json.loads(text[text.index("{"):text.rindex("}") + 1])
    for folder in sorted(Path("envs").iterdir()):
        code = (folder / "env.py")
        if code.exists():
            key = hashlib.sha256(code.read_bytes().replace(b"\r\n", b"\n")).hexdigest()[:16]
            assert len(samples[key]["tasks"]) == 3, folder.name
