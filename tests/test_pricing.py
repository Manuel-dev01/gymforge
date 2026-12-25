import subprocess
import sys
from pathlib import Path

import pytest

from gymforge.chain.pricing import COMMIT_PRICE, MAX_PRICE, CommitPrice


def test_price_rises_with_commits_and_halves_with_time():
    p = CommitPrice(min_burn=0.01, max_burn=1, half_life=100, increase_mult=2)
    assert p.after(0.01, commits=3) == pytest.approx(0.08)
    assert p.after(0.08, blocks=100) == pytest.approx(0.04)
    assert p.after(0.08, blocks=10_000) == 0.01 and p.after(0.5, commits=9) == 1
    assert p.burst_cost(3) == pytest.approx(0.07) and p.burst_size(0.08) == 4


def test_the_steady_rate_really_is_steady():
    price, gap = 0.1, 7200 / COMMIT_PRICE.free_per_day
    for _ in range(500):
        price = COMMIT_PRICE.after(price, blocks=gap, commits=1)
    assert price == pytest.approx(0.1)


def test_our_settings_do_what_they_were_chosen_for():
    assert COMMIT_PRICE.free_per_day > 250  # 128 uids can each submit twice a day
    assert COMMIT_PRICE.burst_size() > 60  # a launch day does not price miners out
    assert COMMIT_PRICE.lockout_per_day() > 50  # TAO a day to keep honest miners from committing
    assert COMMIT_PRICE.min_burn < MAX_PRICE < COMMIT_PRICE.max_burn


def test_the_setup_scripts_use_these_settings():
    out = subprocess.run([sys.executable, "-m", "gymforge.chain.pricing", "settings"], capture_output=True, text=True)
    assert out.stdout.split() == [f"{k}={v}" for k, v in COMMIT_PRICE.settings()]
    names = [k for k, _ in COMMIT_PRICE.settings()]
    assert names.index("max_burn") < names.index("min_burn") and names[-1] == "enabled"
    scripts = Path(__file__).parents[1] / "scripts"
    assert "gymforge.chain.pricing settings" in (scripts / "testnet_setup.sh").read_text(encoding="utf-8")
    assert "COMMIT_PRICE.settings()" in (scripts / "localnet_setup.py").read_text(encoding="utf-8")
