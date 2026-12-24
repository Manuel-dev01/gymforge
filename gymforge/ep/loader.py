"""Load an Environment Package from a directory or a hostile tarball, and hash it."""

from __future__ import annotations

import hashlib
import io
import os
import stat
import tarfile
import tomllib
from pathlib import Path
from typing import Mapping

from gymforge.ep.spec import MAX_PACKAGE_BYTES, PACKAGE_FILES, EPError, Manifest, Package

MAX_MANIFEST_BYTES = 16 * 1024
_BLOCK = 512
# Both headers, block padding, the end marker and one 10 KiB record of tar padding.
MAX_TAR_BYTES = MAX_PACKAGE_BYTES + 20 * 1024


def _package(files: Mapping[str, bytes]) -> Package:
    for name in files:
        if name not in PACKAGE_FILES:
            raise EPError("extra_file", repr(name)[:80])
    for name in PACKAGE_FILES:
        if name not in files:
            raise EPError("missing_file", name)
    if sum(map(len, files.values())) > MAX_PACKAGE_BYTES:
        raise EPError("too_large", f"package exceeds {MAX_PACKAGE_BYTES} bytes")
    if len(files["gymforge.toml"]) > MAX_MANIFEST_BYTES:
        raise EPError("too_large", f"gymforge.toml exceeds {MAX_MANIFEST_BYTES} bytes")
    text = {}
    for name in PACKAGE_FILES:
        try:
            text[name] = files[name].decode("utf-8")
        except UnicodeDecodeError as e:
            raise EPError("not_utf8", name) from e
    try:
        raw = tomllib.loads(text["gymforge.toml"])
    except (ValueError, RecursionError) as e:
        raise EPError("manifest_bad_toml", str(e)[:200]) from e
    manifest = Manifest.from_dict(raw)
    # spec's `$`-anchored patterns accept a trailing newline; names end up in logs and paths.
    for value in (manifest.name, manifest.version, manifest.license, *manifest.skill_tags):
        if not value.isprintable():
            raise EPError("manifest_bad_field", "control character in a manifest field")
    return Package(manifest, {name: files[name] for name in PACKAGE_FILES})


def load_dir(path: str | os.PathLike[str]) -> Package:
    root = Path(path)
    if not root.is_dir():
        raise EPError("not_a_directory", str(root))
    files: dict[str, bytes] = {}
    budget = MAX_PACKAGE_BYTES
    for entry in sorted(root.iterdir()):
        if entry.name not in PACKAGE_FILES:
            raise EPError("extra_file", entry.name)
        if not stat.S_ISREG(entry.lstat().st_mode):
            raise EPError("not_regular_file", entry.name)
        with entry.open("rb") as f:
            data = f.read(budget + 1)
        if len(data) > budget:
            raise EPError("too_large", f"package exceeds {MAX_PACKAGE_BYTES} bytes")
        budget -= len(data)
        files[entry.name] = data
    return _package(files)


def _octal(raw: bytes) -> int:
    digits = raw.strip(b" \0")
    if not digits or digits.strip(b"01234567"):
        raise EPError("bad_tar", "non-octal header field")
    return int(digits, 8)


def load_tar(data: bytes) -> Package:
    """Parse an uncompressed tar holding only the package's regular files.

    Hand-written because the input is hostile and the accepted subset is tiny:
    stdlib tarfile follows pax/GNU/sparse extension headers and has had several
    infinite-loop bugs on crafted ones. Extension headers are rejected here.
    """
    if len(data) > MAX_TAR_BYTES:
        raise EPError("too_large", f"tar exceeds {MAX_TAR_BYTES} bytes")
    if not data or len(data) % _BLOCK:
        raise EPError("bad_tar", "not an uncompressed tar")
    files: dict[str, bytes] = {}
    pos, budget = 0, MAX_PACKAGE_BYTES
    while True:
        header = data[pos : pos + _BLOCK]
        if not header:
            raise EPError("bad_tar", "missing end-of-archive marker")
        if not header.strip(b"\0"):
            if len(data) - pos < 2 * _BLOCK or data[pos:].strip(b"\0"):
                raise EPError("bad_tar", "bad end-of-archive marker")
            return _package(files)
        if header[257:262] != b"ustar":
            raise EPError("bad_tar", "not an uncompressed ustar archive")
        if _octal(header[148:156]) != sum(header[:148]) + 8 * 32 + sum(header[156:]):
            raise EPError("bad_tar", "header checksum mismatch")
        name = header[:100].split(b"\0", 1)[0].decode("utf-8", "backslashreplace")
        if header[345:500].strip(b"\0") or "/" in name or "\\" in name or name in ("", ".", ".."):
            raise EPError("bad_path", repr(name)[:80])
        if header[156:157] not in (b"0", b"\0"):
            raise EPError("not_regular_file", repr(name)[:80])
        if name not in PACKAGE_FILES:
            raise EPError("extra_file", repr(name)[:80])
        if name in files:
            raise EPError("duplicate_file", name)
        size = _octal(header[124:136])
        if size > budget:
            raise EPError("too_large", f"package exceeds {MAX_PACKAGE_BYTES} bytes")
        budget -= size
        body = data[pos + _BLOCK : pos + _BLOCK + size]
        if len(body) != size:
            raise EPError("bad_tar", "truncated")
        files[name] = body
        pos += _BLOCK + (size + _BLOCK - 1) // _BLOCK * _BLOCK


def canonical_tar(package: Package) -> bytes:
    """The unique byte string a package is hashed and published as.

    Equals ``tar --format=ustar --sort=name --mtime=@0 --owner=0 --group=0
    --numeric-owner --mode=0644`` over the package files, apart from the empty
    uname/gname.
    """
    if set(package.files) != set(PACKAGE_FILES):
        raise EPError("extra_file" if set(package.files) - set(PACKAGE_FILES) else "missing_file")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as tar:
        for name in sorted(package.files):
            info = tarfile.TarInfo(name)
            info.size = len(package.files[name])
            info.mode = 0o644
            info.mtime = info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(package.files[name]))
    return buf.getvalue()


def package_hash(package: Package, hotkey_ss58: str) -> bytes:
    """sha256(canonical_tar || hotkey): binds the commitment to its submitter."""
    return hashlib.sha256(canonical_tar(package) + hotkey_ss58.encode("utf-8")).digest()
