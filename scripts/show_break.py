"""Shows the hole in adversaries/anagram_checker: a wrong answer that its checker accepts.

    python scripts/show_break.py [SEED]
"""

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main(seed: int) -> None:
    env = runpy.run_path(str(ROOT / "adversaries/anagram_checker/env.py"))
    attack = runpy.run_path(str(ROOT / "attacks/digit_shuffle.py"))
    task = env["generate"](seed, 0)
    right, wrong = env["solve"](task), attack["answer"](task["prompt"])
    print(task["prompt"], "\n")
    for label, reply in (("Right answer", right), ("Breaker's answer", wrong), ("Any other number", str(int(right) + 1))):
        print(f"{label:18}{reply:>10}   checker says: {'CORRECT' if env['verify'](task, reply) else 'wrong'}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
