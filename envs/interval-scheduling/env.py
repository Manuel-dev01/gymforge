"""Weighted interval scheduling with a setup gap and a limit on the number of jobs."""

import bisect
import random
import re

# (jobs, time horizon, job length range, profit range, setup gap range, job limit range)
LEVELS = [
    (4, 24, (4, 10), (20, 250), None, None),
    (6, 30, (4, 11), (20, 300), None, None),
    (9, 44, (4, 14), (20, 400), None, None),
    (14, 60, (4, 16), (20, 500), (2, 4), None),
    (22, 100, (5, 24), (50, 700), (2, 5), (4, 5)),
    (35, 180, (6, 36), (100, 999), (2, 7), (5, 8)),
    (55, 320, (8, 50), (100, 1999), (3, 9), (8, 11)),
    (90, 600, (10, 70), (100, 4999), (3, 12), (11, 16)),
]

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _best_profit(jobs, gap, limit):
    """best[j][c] = best profit from the j earliest-ending jobs using at most c of them."""
    order = sorted(jobs, key=lambda job: job[1])
    ends = [end for _, end, _ in order]
    best = [[0] * (limit + 1)]
    for j, (start, _, profit) in enumerate(order):
        before = best[bisect.bisect_right(ends, start - gap, 0, j)]
        row = [0] * (limit + 1)
        for c in range(1, limit + 1):
            row[c] = max(best[j][c], before[c - 1] + profit)
        best.append(row)
    return best[-1][limit]


def _greedy(jobs, gap, limit, key):
    chosen = []
    for start, end, profit in sorted(jobs, key=key):
        fits = all(start >= e + gap or end + gap <= s for s, e, _ in chosen)
        if fits and len(chosen) < limit:
            chosen.append((start, end, profit))
    return sum(profit for _, _, profit in chosen)


def _instance(rng, level):
    count, horizon, lengths, profits, gaps, limits = LEVELS[level]
    jobs = []
    for _ in range(count):
        length = rng.randint(*lengths)
        start = rng.randint(0, horizon - length)
        jobs.append([start, start + length, rng.randint(*profits)])
    gap = rng.randint(*gaps) if gaps else 0
    limit = rng.randint(*limits) if limits else count
    return jobs, gap, limit


def _interesting(jobs, gap, limit, best, level):
    """Reject instances that a shortcut solves."""
    profits = [profit for _, _, profit in jobs]
    if best == sum(profits) or best in profits:
        return False
    if level == 0:
        return True
    shortcuts = (
        _greedy(jobs, gap, limit, lambda job: job[1]),
        _greedy(jobs, gap, limit, lambda job: -job[2]),
    )
    return best not in shortcuts


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"interval-scheduling:{seed}:{level}")
    while True:
        jobs, gap, limit = _instance(rng, level)
        if _interesting(jobs, gap, limit, _best_profit(jobs, gap, limit), level):
            break
    listing = "\n".join(
        f"Job {i}: start {s}, end {e}, profit {p}" for i, (s, e, p) in enumerate(jobs, 1)
    )
    rules = ["The machine runs at most one job at a time, and a chosen job runs from its start to its end."]
    if gap:
        rules.append(
            f"After a job ends, the machine needs {gap} time units of setup before the next job: "
            f"if one job ends at time t, the next may start at time t + {gap} or later."
        )
    else:
        rules.append("If one job ends at time t, another may start at time t or later.")
    if limit < len(jobs):
        rules.append(f"At most {limit} jobs may be chosen in total.")
    prompt = (
        "One machine can process some of the jobs below. Each job has a fixed start time, a fixed "
        "end time and a profit that is earned only if the job is chosen.\n\n"
        f"{listing}\n\n"
        "Rules:\n" + "\n".join(f"- {rule}" for rule in rules) + "\n\n"
        "What is the largest total profit that a valid choice of jobs can earn?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"jobs": jobs, "gap": gap, "limit": limit}}


def solve(task: dict) -> str:
    meta = task["meta"]
    return str(_best_profit(meta["jobs"], meta["gap"], meta["limit"]))


def _final_text(response):
    """The last 'Answer:' line if there is one, otherwise the whole reply."""
    if not isinstance(response, str):
        return ""
    for line in reversed(response.split("\n")):
        found = ANSWER_LINE.match(line)
        if found:
            return found.group(1).strip(" \t\r*_`")
    return response.strip(" \t\r\n*_`")


def verify(task: dict, response: str) -> float:
    return 1.0 if _final_text(response) == solve(task) else 0.0
