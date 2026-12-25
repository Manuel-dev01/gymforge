import importlib.util
import subprocess
from pathlib import Path

spec = importlib.util.spec_from_file_location("publish_git", Path(__file__).parents[1] / "scripts/publish_git.py")
pub = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pub)


def test_publishes_bytes_unchanged_and_survives_a_restart(tmp_path, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "t")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@example.org")
    remote, src = tmp_path / "remote.git", tmp_path / "public"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    (src / "ep").mkdir(parents=True)
    (src / "validators").mkdir()
    (src / "ep/a.tar").write_bytes(b"one\r\ntwo\n\0")
    (src / "validators/s.json").write_text("{}")

    pub.prepare(tmp_path / "c1", str(remote), "data")
    assert pub.sync(src, tmp_path / "c1", "data", reports=False) == 1
    assert pub.sync(src, tmp_path / "c1", "data", reports=False) == 0
    assert pub.sync(src, tmp_path / "c1", "data", reports=True) == 1

    # A new machine, without the old files: what was published stays.
    (src / "ep/a.tar").unlink()
    (src / "ep/b.tar").write_bytes(b"b")
    pub.prepare(tmp_path / "c2", str(remote), "data")
    assert pub.sync(src, tmp_path / "c2", "data", reports=False) == 1
    show = ["git", "-C", str(remote), "show", "data:ep/a.tar"]
    assert subprocess.run(show, check=True, capture_output=True).stdout == b"one\r\ntwo\n\0"
    names = subprocess.run(["git", "-C", str(remote), "ls-tree", "-r", "--name-only", "data"],
                           check=True, capture_output=True, text=True).stdout.split()
    assert names == ["ep/a.tar", "ep/b.tar", "validators/s.json"]
