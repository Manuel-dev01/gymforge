"""The price of a commit: the settings we use, and what they imply.

Each channel has one price that all hotkeys share. A paid commit multiplies it by ``increase_mult``;
it halves every ``half_life`` blocks, down to ``min_burn``. Smiths and Breakers refuse to pay more than
``MAX_PRICE`` and wait instead. See docs/ECONOMICS.md for the reasoning behind the numbers.

    python -m gymforge.chain.pricing            # the settings and their consequences
    python -m gymforge.chain.pricing settings   # name=value lines, in the order the chain wants them
"""

from __future__ import annotations

import math
import sys
from dataclasses import dataclass

BLOCKS_PER_DAY = 7200
#: What our miners pay at most for one commit, in TAO.
MAX_PRICE = 0.25


@dataclass(frozen=True)
class CommitPrice:
    min_burn: float = 0.01
    max_burn: float = 10.0
    half_life: int = 360
    increase_mult: float = 1.05

    def settings(self) -> list[tuple[str, str]]:
        """The ceiling has to be set before the floor, and burning enabled last."""
        return [
            ("max_burn", f"{self.max_burn:g}"), ("min_burn", f"{self.min_burn:g}"),
            ("half_life", str(self.half_life)), ("increase_mult", f"{self.increase_mult:g}"), ("enabled", "true"),
        ]

    def after(self, price: float, blocks: int = 0, commits: int = 0) -> float:
        """The price once ``blocks`` have passed, and then ``commits`` were made in a row."""
        price = max(self.min_burn, price * 0.5 ** (blocks / self.half_life))
        return min(self.max_burn, price * self.increase_mult**commits)

    def burst_cost(self, commits: int) -> float:
        """TAO paid for this many commits in a row, starting from the lowest price."""
        return sum(self.after(self.min_burn, commits=i) for i in range(commits))

    def burst_size(self, limit: float = MAX_PRICE) -> int:
        """How many commits in a row someone gets in who pays at most ``limit`` for each."""
        n = 0
        while self.after(self.min_burn, commits=n) <= limit and n < 100_000:
            n += 1
        return n

    @property
    def free_per_day(self) -> float:
        """Commits a day, by everyone together, at which the price just stays where it is."""
        return BLOCKS_PER_DAY / (self.half_life * math.log2(self.increase_mult))

    def lockout_per_day(self, limit: float = MAX_PRICE) -> float:
        """TAO a day it costs to keep the price above what honest miners pay."""
        return self.free_per_day * limit


COMMIT_PRICE = CommitPrice()


def table(options: list[CommitPrice]) -> str:
    rows = ["| Raise per commit | Steady commits a day | In a row before miners wait | 20 junk packages | Locking miners out |",
            "|---|---|---|---|---|"]
    for p in options:
        rows.append(f"| {p.increase_mult - 1:.0%} | {p.free_per_day:.0f} | {p.burst_size()} | "
                    f"{p.burst_cost(20):.2f} TAO | {p.lockout_per_day():.0f} TAO a day |")
    return "\n".join(rows)


if __name__ == "__main__":
    if sys.argv[1:] == ["settings"]:
        print("\n".join(f"{k}={v}" for k, v in COMMIT_PRICE.settings()))
    else:
        print(COMMIT_PRICE, f"miners pay at most {MAX_PRICE} TAO", sep="\n")
        print(table([CommitPrice(increase_mult=m) for m in (1.02, 1.05, 1.10, 1.26)]))
