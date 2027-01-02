"""Load the versioned Assay config."""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = Path(__file__).with_name("config.yaml")

# Earlier official rules, by digest (one per panel mode). Verdicts made under them stay auditable
# as such, see gymforge/audit/replay.py. Add the old ones whenever config.yaml changes.
PAST = {
    "adda019dfd929c9c": "0.4.0", "dd27d5f2943f52b7": "0.4.0", "4095f329f570d38e": "0.4.0",
    "e6c139e9a6a9b591": "0.5.0", "fc130726ebcac4b5": "0.5.0", "d516ba20f2ecbead": "0.5.0",
}


@lru_cache
def load_config(path: Path = DEFAULT_PATH) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def config_digest(cfg: dict[str, Any]) -> str:
    """Identify a config by content, so reports cannot hide a silent edit."""
    return hashlib.sha256(json.dumps(cfg, sort_keys=True).encode()).hexdigest()[:16]
