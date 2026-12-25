"""Reads ``.env`` in the current directory, so that a key is pasted once, into a file git ignores."""

from __future__ import annotations

import os
from pathlib import Path


def load(path: Path | str = ".env") -> None:
    """NAME=value lines; ``$OTHER`` as the whole value copies another one. What is already set wins."""
    try:
        lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return
    for line in lines:
        name, eq, value = line.strip().partition("=")
        if not eq or name.startswith("#"):
            continue
        value = value.strip().strip("\"'")
        if value.startswith("$"):
            value = os.environ.get(value[1:], "")
        if value:
            os.environ.setdefault(name.strip(), value)
