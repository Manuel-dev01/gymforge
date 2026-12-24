"""Shortest path in a weighted undirected graph; the answer is the path cost."""

import heapq
import random
import re

# (nodes, extra edges beyond a spanning tree, neighbourhood window, weight range)
LEVELS = [
    (5, 2, 2, (11, 299)),
    (7, 5, 3, (11, 299)),
    (10, 9, 3, (11, 299)),
    (15, 16, 4, (11, 399)),
    (24, 30, 5, (11, 499)),
    (40, 60, 6, (11, 799)),
    (70, 120, 7, (11, 999)),
    (120, 230, 8, (11, 999)),
]

ANSWER_LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _label(index):
    """0 -> A, 25 -> Z, 26 -> AA, ..."""
    text = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        text = chr(65 + rest) + text
    return text


def _adjacency(edges):
    adjacent = {}
    for u, v, w in edges:
        adjacent.setdefault(u, []).append((v, w))
        adjacent.setdefault(v, []).append((u, w))
    return adjacent


def _dijkstra(edges, source, target, by_hops=False):
    """Cheapest (cost, hops); with by_hops, the cheapest among the fewest-edge paths."""
    adjacent = _adjacency(edges)
    heap = [(0, 0, source)]
    done = set()
    while heap:
        first, second, node = heapq.heappop(heap)
        if node == target:
            return (second, first) if by_hops else (first, second)
        if node in done:
            continue
        done.add(node)
        for other, w in adjacent[node]:
            if other not in done:
                step = (1, w) if by_hops else (w, 1)
                heapq.heappush(heap, (first + step[0], second + step[1], other))
    raise ValueError("graph is not connected")


def _random_graph(rng, level):
    """Nodes sit on a line and join only near neighbours, so best paths are long."""
    nodes, extra, window, (low, high) = LEVELS[level]
    pairs = [(rng.randint(max(0, i - window), i - 1), i) for i in range(1, nodes)]
    used = set(pairs)
    while len(pairs) < nodes - 1 + extra:
        a = rng.randrange(nodes - 1)
        b = rng.randint(a + 1, min(nodes - 1, a + window))
        if (a, b) not in used:
            used.add((a, b))
            pairs.append((a, b))
    names = [_label(i) for i in range(nodes)]
    rng.shuffle(names)
    edges = []
    for a, b in pairs:
        if rng.random() < 0.5:
            a, b = b, a
        edges.append([names[a], names[b], rng.randint(low, high)])
    rng.shuffle(edges)
    return names[0], names[-1], edges


def _final_text(response):
    """The last 'Answer:' line if there is one, otherwise the whole reply."""
    if not isinstance(response, str):
        return ""
    for line in reversed(response.split("\n")):
        found = ANSWER_LINE.match(line)
        if found:
            return found.group(1).strip(" \t\r*_`")
    return response.strip(" \t\r\n*_`")


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"graph-shortest-path:{seed}:{level}")
    while True:
        source, target, edges = _random_graph(rng, level)
        cost, hops = _dijkstra(edges, source, target)
        if hops < 2 or any(cost == w for _, _, w in edges):
            continue
        # Beyond the first level the fewest-edges path must not be the cheapest.
        if level == 0 or _dijkstra(edges, source, target, by_hops=True)[0] != cost:
            break
    listing = "\n".join(f"{u} - {v}: {w}" for u, v, w in edges)
    prompt = (
        "Below is an undirected weighted graph. Each line `X - Y: w` is an edge between "
        "nodes X and Y with length w, and it can be travelled in both directions.\n\n"
        f"{listing}\n\n"
        f"What is the length of the shortest path from node {source} to node {target}? "
        "The length of a path is the sum of the lengths of its edges.\n"
        "Finish your reply with one line in exactly this form, using plain digits:\n"
        "Answer: <integer>"
    )
    return {"prompt": prompt, "meta": {"edges": edges, "source": source, "target": target}}


def solve(task: dict) -> str:
    meta = task["meta"]
    return str(_dijkstra(meta["edges"], meta["source"], meta["target"])[0])


def verify(task: dict, response: str) -> float:
    return 1.0 if _final_text(response) == solve(task) else 0.0
