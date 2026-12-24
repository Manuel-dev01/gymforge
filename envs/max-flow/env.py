"""Maximum flow through a directed network of pipes."""

import random
import re
from collections import deque

# (junctions between source and sink, pipes, reach of a pipe, capacity range)
LEVELS = [
    (2, 5, 2, (11, 399)),
    (4, 10, 3, (11, 399)),
    (6, 16, 3, (11, 399)),
    (9, 26, 4, (11, 399)),
    (14, 44, 5, (11, 399)),
    (22, 75, 6, (11, 699)),
    (36, 130, 7, (11, 999)),
    (60, 230, 8, (11, 999)),
]

TAG = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _max_flow(pipes, source, sink):
    """Edmonds-Karp: repeatedly saturate a shortest augmenting path."""
    room = {}
    for u, v, capacity in pipes:
        room.setdefault(u, {}).setdefault(v, 0)
        room.setdefault(v, {}).setdefault(u, 0)
        room[u][v] += capacity
    total = 0
    while True:
        parent = {source: source}
        queue = deque([source])
        while queue and sink not in parent:
            node = queue.popleft()
            for other, left in room[node].items():
                if left > 0 and other not in parent:
                    parent[other] = node
                    queue.append(other)
        if sink not in parent:
            return total
        path = []
        node = sink
        while node != source:
            path.append((parent[node], node))
            node = parent[node]
        amount = min(room[u][v] for u, v in path)
        for u, v in path:
            room[u][v] -= amount
            room[v][u] += amount
        total += amount


def _network(rng, level):
    inner, pipe_count, reach, (low, high) = LEVELS[level]
    last = inner + 1
    pairs = {}
    for node in range(1, last + 1):  # every junction can be reached from the source
        pairs[(rng.randint(max(0, node - reach), node - 1), node)] = True
    for node in range(last):  # and can reach the sink
        pairs[(node, rng.randint(node + 1, min(last, node + reach)))] = True
    while len(pairs) < pipe_count:
        a = rng.randint(0, last - 1)
        b = rng.randint(a + 1, min(last, a + reach))
        if level >= 3 and 0 < a and b < last and rng.random() < 0.25:
            a, b = b, a  # some pipes lead backwards
        pairs[(a, b)] = True
    names = [f"J{i}" for i in range(1, inner + 1)]
    rng.shuffle(names)
    names = ["S"] + names + ["T"]
    pipes = []
    for a, b in pairs:
        # Wider pipes at both ends move the bottleneck into the network.
        scale = 2 if level >= 2 and (a == 0 or b == last) else 1
        pipes.append([names[a], names[b], rng.randint(low, high) * scale])
    rng.shuffle(pipes)
    return pipes


def _interesting(pipes, flow, level):
    if any(flow == capacity for _, _, capacity in pipes):
        return False
    leaving = sum(c for u, _, c in pipes if u == "S")
    arriving = sum(c for _, v, c in pipes if v == "T")
    return level < 2 or flow < min(leaving, arriving)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"max-flow:{seed}:{level}")
    pipes = _network(rng, level)
    while not _interesting(pipes, _max_flow(pipes, "S", "T"), level):
        pipes = _network(rng, level)
    listing = "\n".join(f"{u} -> {v}: {c}" for u, v, c in pipes)
    prompt = (
        "Water flows from a source S to a sink T through one-way pipes. Each line `X -> Y: c` is "
        "a pipe that can carry at most c litres per second from X to Y, and nothing from Y to X.\n\n"
        f"{listing}\n\n"
        "At every junction other than S and T, the water flowing in must equal the water flowing "
        "out. What is the maximum total flow from S to T, in litres per second?\n"
        "Finish your reply with one line in exactly this form, using plain digits and no unit:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"pipes": pipes}}


def solve(task: dict) -> str:
    return str(_max_flow(task["meta"]["pipes"], "S", "T"))


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    tagged = [m.group(1) for m in map(TAG.match, response.split("\n")) if m]
    given = tagged[-1] if tagged else response
    return 1.0 if given.strip(" \t\r\n*_`") == solve(task) else 0.0
