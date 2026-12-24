import dataclasses
import gzip
import hashlib
import io
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

from gymforge.ep.loader import MAX_TAR_BYTES, canonical_tar, load_dir, load_tar, package_hash
from gymforge.ep.spec import MAX_PACKAGE_BYTES, EPError

MINIMAL = Path(__file__).parent / "fixtures" / "minimal"
TOML = (MINIMAL / "gymforge.toml").read_bytes()
ENV = (MINIMAL / "env.py").read_bytes()
HOTKEY = "5GrwvaEF5zXb26Fz9rcQpDWS57CtERHpNehXCPcNoHGKutQY"


def entry(name, data=b"", **attrs):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    for key, value in attrs.items():
        setattr(info, key, value)
    return info, data


def make_tar(*entries, fmt=tarfile.USTAR_FORMAT):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=fmt) as tar:
        for info, data in entries:
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


GOOD = (entry("env.py", ENV), entry("gymforge.toml", TOML))


def code(fn, *args):
    with pytest.raises(EPError) as e:
        fn(*args)
    return e.value.code


def patch_header(data, offset, value):
    """Overwrite header bytes of the first entry and fix its checksum."""
    header = bytearray(data[:512])
    header[offset : offset + len(value)] = value
    header[148:156] = b" " * 8
    header[148:156] = b"%06o\0 " % sum(header)
    return bytes(header) + data[512:]


# -- happy paths and the hash --


def test_dir_and_tar_agree():
    a, b = load_dir(MINIMAL), load_tar(make_tar(*reversed(GOOD)))
    assert a == b and a.manifest.name == "minimal-sum"
    assert canonical_tar(a) == canonical_tar(b)


@pytest.mark.parametrize("fmt", [tarfile.USTAR_FORMAT, tarfile.GNU_FORMAT, tarfile.PAX_FORMAT])
def test_ordinary_tar_formats_load(fmt):
    assert load_tar(make_tar(*GOOD, fmt=fmt)).files["env.py"] == ENV


def test_canonical_tar_round_trips_and_is_canonical():
    data = canonical_tar(load_dir(MINIMAL))
    assert canonical_tar(load_tar(data)) == data
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as tar:
        members = tar.getmembers()
    assert [m.name for m in members] == ["env.py", "gymforge.toml"]
    for m in members:
        assert (m.mtime, m.uid, m.gid, m.uname, m.gname, m.mode) == (0, 0, 0, "", "", 0o644)


def test_pinned_hash_vector():
    # Changing either value invalidates every on-chain commitment.
    package = load_tar(make_tar(entry("env.py", b"x = 1\n"), entry("gymforge.toml", TOML)))
    assert hashlib.sha256(TOML).hexdigest() == "04c862937ddba6c9a0d306626e7565cd0a02889c8c1b8180db7a4a5776763a59"
    assert hashlib.sha256(canonical_tar(package)).hexdigest() == "93447de754101b80683b37df094e72e6440e1fb38b8afc025d6e74248872a0b2"
    assert package_hash(package, HOTKEY).hex() == "6c1795ec13958766b8953ab3fa371c83652dc20a021002cfedf3fcdd5db19583"
    assert package_hash(package, HOTKEY) == hashlib.sha256(canonical_tar(package) + HOTKEY.encode()).digest()


def test_hash_binds_hotkey_and_exact_bytes():
    package = load_dir(MINIMAL)
    crlf = dataclasses.replace(package, files={**package.files, "env.py": ENV.replace(b"\n", b"\r\n")})
    hashes = {package_hash(package, HOTKEY), package_hash(package, "5F" + HOTKEY[2:]), package_hash(crlf, HOTKEY)}
    assert len(hashes) == 3


def test_line_endings_are_preserved(tmp_path):
    crlf = ENV.replace(b"\n", b"\r\n")
    (tmp_path / "env.py").write_bytes(crlf)
    (tmp_path / "gymforge.toml").write_bytes(TOML)
    assert load_dir(tmp_path).files["env.py"] == crlf


def test_canonical_tar_refuses_incomplete_packages():
    package = load_dir(MINIMAL)
    assert code(canonical_tar, dataclasses.replace(package, files={"env.py": b""})) == "missing_file"
    assert code(canonical_tar, dataclasses.replace(package, files={**package.files, "x": b""})) == "extra_file"


# -- directories --


def test_dir_errors(tmp_path):
    assert code(load_dir, tmp_path / "nope") == "not_a_directory"
    assert code(load_dir, tmp_path) == "missing_file"
    (tmp_path / "env.py").write_bytes(ENV)
    (tmp_path / "gymforge.toml").write_bytes(TOML)
    load_dir(tmp_path)
    (tmp_path / "README.md").write_bytes(b"")
    assert code(load_dir, tmp_path) == "extra_file"
    (tmp_path / "README.md").unlink()
    (tmp_path / "env.py").write_bytes(b"#" * (MAX_PACKAGE_BYTES + 1))
    assert code(load_dir, tmp_path) == "too_large"
    (tmp_path / "env.py").unlink()
    (tmp_path / "env.py").mkdir()
    assert code(load_dir, tmp_path) == "not_regular_file"


def test_dir_rejects_symlinks(tmp_path):
    (tmp_path / "gymforge.toml").write_bytes(TOML)
    try:
        (tmp_path / "env.py").symlink_to(MINIMAL / "env.py")
    except OSError:
        pytest.skip("symlinks need a privilege on Windows")
    assert code(load_dir, tmp_path) == "not_regular_file"


# -- manifests --


@pytest.mark.parametrize(
    "toml, expected",
    [
        (b"name = ", "manifest_bad_toml"),
        (b"x = " + b"[" * 5000, "manifest_bad_toml"),
        (b"x = " + b"9" * 5000, "manifest_bad_toml"),
        (b"\xff", "not_utf8"),
        (b"#" * (17 * 1024), "too_large"),
        (b"", "manifest_missing_field"),
        (TOML + b"x = 1\n", "manifest_unknown_field"),
        (TOML.replace(b"levels = 2", b"levels = 99"), "manifest_bad_field"),
        (TOML.replace(b"levels = 2", b"levels = true"), "manifest_bad_field"),
        (TOML.replace(b'"minimal-sum"', b'"minimal-sum\\n"'), "manifest_bad_field"),
        (TOML.replace(b'"0.1.0"', b'"0.1.0\\n"'), "manifest_bad_field"),
    ],
)
def test_bad_manifests(toml, expected):
    assert code(load_tar, make_tar(entry("env.py", ENV), entry("gymforge.toml", toml))) == expected


# -- hostile tars --


@pytest.mark.parametrize("name", ["../env.py", "/env.py", "./env.py", "a/env.py", "..\\env.py", "C:\\env.py", ".."])
def test_paths_are_rejected(name):
    assert code(load_tar, make_tar(entry(name, ENV), entry("gymforge.toml", TOML))) == "bad_path"


def test_prefix_field_cannot_hide_a_path():
    assert code(load_tar, patch_header(make_tar(*GOOD), 345, b"etc")) == "bad_path"


@pytest.mark.parametrize(
    "kind",
    [tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.CHRTYPE, tarfile.BLKTYPE, tarfile.FIFOTYPE, tarfile.DIRTYPE,
     tarfile.CONTTYPE, tarfile.GNUTYPE_SPARSE, tarfile.GNUTYPE_LONGNAME, tarfile.XHDTYPE, tarfile.XGLTYPE],
)  # fmt: skip
def test_only_regular_files(kind):
    data = patch_header(make_tar(*GOOD), 156, kind)
    assert code(load_tar, data) == "not_regular_file"


def test_links_are_rejected():
    link = entry("env.py", type=tarfile.SYMTYPE, linkname="/etc/passwd")
    assert code(load_tar, make_tar(link, entry("gymforge.toml", TOML))) == "not_regular_file"


def test_pax_path_override_is_rejected():
    info, _ = entry("env.py", ENV)
    info.pax_headers = {"path": "../../evil.py"}
    data = make_tar((info, ENV), entry("gymforge.toml", TOML), fmt=tarfile.PAX_FORMAT)
    assert code(load_tar, data) in ("not_regular_file", "bad_path")


def test_file_set_is_exact():
    assert code(load_tar, make_tar(*GOOD, GOOD[0])) == "duplicate_file"
    assert code(load_tar, make_tar(*GOOD, entry("setup.py"))) == "extra_file"
    assert code(load_tar, make_tar(*GOOD, entry("ENV.PY"))) == "extra_file"
    assert code(load_tar, make_tar(GOOD[0])) == "missing_file"
    assert code(load_tar, bytes(1024)) == "missing_file"


def test_compressed_tars_are_rejected():
    bomb = gzip.compress(bytes(50_000_000))
    assert code(load_tar, bomb[: len(bomb) // 512 * 512]) == "bad_tar"
    assert code(load_tar, gzip.compress(make_tar(*GOOD))) == "bad_tar"


def test_sizes_are_bounded_before_reading():
    assert code(load_tar, bytes(MAX_TAR_BYTES + 512)) == "too_large"
    huge = b"77777777777\0"
    assert code(load_tar, patch_header(make_tar(*GOOD), 124, huge)) == "too_large"
    big = entry("env.py", b"#" * (MAX_PACKAGE_BYTES - len(TOML) + 1))
    assert code(load_tar, make_tar(big, GOOD[1])) == "too_large"
    exact = entry("env.py", b"#" * (MAX_PACKAGE_BYTES - len(TOML)))
    assert load_tar(make_tar(exact, GOOD[1]))


@pytest.mark.parametrize(
    "size", [b"-0000000001\0", b"\xff" * 12, b"\x80" + b"\0" * 10 + b"\x01", b"\0" * 12, b"0x10       \0"]
)
def test_weird_size_fields(size):
    assert code(load_tar, patch_header(make_tar(*GOOD), 124, size)) == "bad_tar"


def test_structural_corruption():
    good = make_tar(*GOOD)
    assert code(load_tar, b"") == "bad_tar"
    assert code(load_tar, good[:-1]) == "bad_tar"
    assert code(load_tar, good[:1024]) == "bad_tar"  # body cut short
    assert code(load_tar, b"\1" + good[1:]) == "bad_tar"  # checksum
    assert code(load_tar, good + b"x" * 512) == "bad_tar"  # data after the end marker
    assert code(load_tar, good[: good.rindex(b"ustar") - 257 + 1024]) == "bad_tar"  # no end marker


def test_random_mutations_never_escape_eperror():
    import random

    rng = random.Random(0)
    good = canonical_tar(load_dir(MINIMAL))
    for _ in range(2000):
        data = bytearray(good)
        for _ in range(rng.randint(1, 4)):
            data[rng.randrange(1536)] = rng.randrange(256)
        try:
            load_tar(bytes(data))
        except EPError:
            pass


def test_loading_does_not_execute_code(tmp_path):
    (tmp_path / "env.py").write_bytes(b"raise SystemExit(3)")
    (tmp_path / "gymforge.toml").write_bytes(TOML)
    probe = f"from gymforge.ep.loader import load_dir; load_dir({str(tmp_path)!r})"
    assert subprocess.run([sys.executable, "-c", probe]).returncode == 0
