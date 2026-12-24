"""Load the versioned Assay config."""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).with_name("config.yaml")


@lru_cache
def load_config(path: Path = DEFAULT_PATH) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def config_digest(cfg: dict[str, Any]) -> str:
    """Identify a config by content, so reports cannot hide a silent edit."""
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]
