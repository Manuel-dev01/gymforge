"""Split envs/ among N Smiths: `python scripts/deal_envs.py --smiths 10 --out fleet`.

Round robin in name order, so running it again gives everybody the same packages.
"""

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def deal(envs: Path, out: Path, smiths: int) -> dict[str, list[str]]:
    dealt: dict[str, list[str]] = {f"smith{i + 1}": [] for i in range(smiths)}
    for i, path in enumerate(sorted(p for p in envs.iterdir() if (p / "gymforge.toml").is_file())):
        who = f"smith{i % smiths + 1}"
        shutil.copytree(path, out / who / path.name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
        dealt[who].append(path.name)
    return dealt


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--smiths", type=int, default=10)
    ap.add_argument("--out", type=Path, default=Path("fleet"))
    a = ap.parse_args()
    for who, names in deal(ROOT / "envs", a.out, a.smiths).items():
        print(f"{who:<9}{', '.join(names)}")
