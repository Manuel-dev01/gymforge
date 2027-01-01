"""Exports: the Hugging Face dataset, and the episode code the adapters share."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import FakeRunner  # noqa: E402

from gymforge.ep.loader import canonical_tar, load_dir  # noqa: E402
from gymforge.export.episode import EpisodeError, Episodes, export_runner, load_package  # noqa: E402
from gymforge.export.hf_dump import SECRET_COLUMNS, dump, rows_of, seeds_for  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ENVS = [ROOT / n for n in ("envs/modular-arithmetic", "envs/interval-scheduling", "examples/regex-synthesis")]


def test_an_episode(tmp_path):
    package = load_dir(ENVS[0])
    tar = tmp_path / "x.tar"
    tar.write_bytes(canonical_tar(package))
    assert load_package(tar).files == load_package(ENVS[0]).files
    ep = Episodes(package, FakeRunner())
    task = ep.task(5, 2)
    assert ep.task(5, 2) == task
    assert ep.score(task, ep.reference(task)) == 1.0 and ep.score(task, "no idea") == 0.0
    with pytest.raises(ValueError):
        ep.task(5, 8)


def test_a_broken_package_is_not_blamed_on_the_model():
    from dataclasses import replace

    package = load_dir(ENVS[0])
    broken = replace(package, files={**package.files, "env.py": b"def generate(seed, level):\n    raise KeyError\n"
                                                              b"def verify(task, response):\n    raise KeyError\n"})
    ep = Episodes(broken, FakeRunner())
    with pytest.raises(EpisodeError):
        ep.task(1, 1)
    assert ep.score({"prompt": "p", "meta": {}}, "x") == 0.0  # as in the Assay


def test_the_process_runner_has_to_be_asked_for(monkeypatch):
    monkeypatch.setenv("GF_RUNNER", "process")
    assert not export_runner().secure


def test_seeds_are_public_for_train_and_secret_for_sealed():
    a = seeds_for("train", "ep", 0, 4)
    assert a == seeds_for("train", "ep", 0, 4) and len({*a, *seeds_for("train", "ep", 1, 4)}) == 8
    assert seeds_for("sealed", "ep", 0, 4, b"s") != seeds_for("sealed", "ep", 0, 4, b"t")


def test_dataset(tmp_path):
    pq = pytest.importorskip("pyarrow.parquet")
    out = tmp_path / "ds"
    counts = dump([load_dir(p) for p in ENVS], out, FakeRunner(), train_per_level=2, sealed_per_level=1)
    train = pq.read_table(out / "data" / "train-00000.parquet").to_pylist()
    sealed = pq.read_table(out / "data" / "sealed-00000.parquet").to_pylist()
    assert counts == {"train": len(train), "sealed": len(sealed)} and 40 <= len(train) <= 48

    # A train row is enough to rebuild its task and to check its answer.
    row = train[7]
    ep = Episodes(load_dir(next(p for p in ENVS if p.name == row["env"])), FakeRunner())
    task = ep.task(int(row["seed"]), row["level"])
    assert task == {"prompt": row["prompt"], "meta": json.loads(row["meta"])}
    assert ep.score(task, row["answer"]) == 1.0

    # Nothing in the published files gives a sealed answer away.
    assert not set(SECRET_COLUMNS) & set(sealed[0])
    key_file = tmp_path / "ds.sealed-key.jsonl"
    keys = {k["id"]: k for k in map(json.loads, key_file.read_text("utf-8").splitlines())}
    assert keys.keys() == {r["id"] for r in sealed}
    published = b"".join(p.read_bytes() for p in out.rglob("*") if p.is_file())
    assert not any(k["seed"].encode() in published for k in keys.values())
    assert not {r["prompt"] for r in train} & {r["prompt"] for r in sealed}
    for row in sealed:  # and the key opens it
        ep = Episodes(load_dir(next(p for p in ENVS if p.name == row["env"])), FakeRunner())
        assert ep.task(int(keys[row["id"]]["seed"]), row["level"])["prompt"] == row["prompt"]
    assert hashlib.sha256(key_file.read_bytes()).hexdigest() in (out / "README.md").read_text("utf-8")


def test_a_wrong_reference_stops_the_export():
    from dataclasses import replace

    package = load_dir(ENVS[0])
    source = package.source + "\ndef solve(task):\n    return 'Answer: -1'\n"
    with pytest.raises(EpisodeError, match="reference"):
        rows_of(replace(package, files={**package.files, "env.py": source.encode()}), FakeRunner(), "train", 1)
