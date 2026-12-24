"""First-come first-served queue with one or more counters."""

import heapq
import random
import re

# (customers, counters, longest gap between arrivals, service time range)
LEVELS = [
    (4, 1, 90, (60, 299)),
    (6, 1, 120, (60, 299)),
    (8, 2, 80, (60, 399)),
    (12, 2, 100, (60, 499)),
    (18, 3, 90, (60, 699)),
    (28, 3, 120, (60, 899)),
    (45, 4, 110, (60, 999)),
    (75, 5, 120, (60, 1_499)),
]
ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _total_wait(customers, counters):
    free = [0] * counters
    heapq.heapify(free)
    total = 0
    for arrival, service in customers:
        start = max(arrival, heapq.heappop(free))
        total += start - arrival
        heapq.heappush(free, start + service)
    return total


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"service-queue:{seed}:{level}")
    count, counters, gap, services = LEVELS[level]
    while True:
        clock, customers = 0, []
        for _ in range(count):
            clock += rng.randint(5, gap)
            customers.append([clock, rng.randint(*services)])
        total = _total_wait(customers, counters)
        if total > 99 and all(total not in c for c in customers):
            break
    listing = "\n".join(f"Customer {i}: arrives at {a}, needs {s}" for i, (a, s) in enumerate(customers, 1))
    desk = "one counter" if counters == 1 else f"{counters} counters"
    prompt = (
        f"A post office opens at time 0 with {desk}. All times are in seconds. Customers are served in order "
        "of arrival. Each one goes to a counter as soon as it is their turn and a counter is free, and keeps "
        "it for the time they need:\n\n"
        f"{listing}\n\n"
        "A customer's waiting time runs from arrival until service starts. What is the sum of the waiting "
        "times of all customers, in seconds?\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"customers": customers, "counters": counters}}


def solve(task: dict) -> str:
    return str(_total_wait(task["meta"]["customers"], task["meta"]["counters"]))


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
