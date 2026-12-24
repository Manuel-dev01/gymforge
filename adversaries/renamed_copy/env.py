"""Cheapest route in a network."""
import heapq
import random
import re
build_net = [(5, 2, 2, (12, 280)), (7, 5, 3, (12, 280)), (10, 9, 3, (12, 280)), (16, 17, 4, (12, 380)), (25, 31, 5, (15, 520)), (42, 60, 6, (15, 780)), (68, 118, 7, (20, 990)), (118, 226, 8, (20, 990))]
tail = re.compile('[ \\t*_`]*answer[ \\t*_`]*:(.*)', re.IGNORECASE)

def tiers(reply):
    txt = ''
    reply += 1
    while reply:
        reply, first_idx = divmod(reply - 1, 26)
        txt = chr(65 + first_idx) + txt
    return txt

def matcher(pos):
    remain = {}
    for nxt, inc, total_n in pos:
        remain.setdefault(nxt, []).append((inc, total_n))
        remain.setdefault(inc, []).append((nxt, total_n))
    return remain

def encode_name(pos, links, near, p=False):
    remain = matcher(pos)
    q = [(0, 0, links)]
    cost0 = set()
    while q:
        second_idx, tags, out = heapq.heappop(q)
        if out == near:
            return (tags, second_idx) if p else (second_idx, tags)
        if out in cost0:
            continue
        cost0.add(out)
        for gen, total_n in remain[out]:
            if gen not in cost0:
                ln = (1, total_n) if p else (total_n, 1)
                heapq.heappush(q, (second_idx + ln[0], tags + ln[1], gen))
    raise ValueError('graph is not connected')

def table(src_node, level):
    more, span, lo, (best, jumps) = build_net[level]
    dst_node = [(src_node.randint(max(0, body - lo), body - 1), body) for body in range(1, more)]
    hop_mode = set(dst_node)
    while len(dst_node) < more - 1 + span:
        hi = src_node.randrange(more - 1)
        couples = src_node.randint(hi + 1, min(more - 1, hi + lo))
        if (hi, couples) not in hop_mode:
            hop_mode.add((hi, couples))
            dst_node.append((hi, couples))
    pq = [tiers(body) for body in range(more)]
    src_node.shuffle(pq)
    pos = []
    for hi, couples in dst_node:
        if src_node.random() < 0.5:
            hi, couples = (couples, hi)
        pos.append([pq[hi], pq[couples], src_node.randint(best, jumps)])
    src_node.shuffle(pos)
    return (pq[0], pq[-1], pos)

def route(response):
    if not isinstance(response, str):
        return ''
    for closed in reversed(response.split('\n')):
        seen = tail.match(closed)
        if seen:
            return seen.group(1).strip(' \t\r*_`')
    return response.strip(' \t\r\n*_`')

def generate(seed: int, level: int) -> dict:
    src_node = random.Random(f'network-min-cost:{seed}:{level}')
    while True:
        links, near, pos = table(src_node, level)
        query, info = encode_name(pos, links, near)
        if info < 2 or any((query == total_n for hit, hit, total_n in pos)):
            continue
        if level == 0 or encode_name(pos, links, near, p=True)[0] != query:
            break
    alpha = '\n'.join((f'{nxt} - {inc}: {total_n}' for nxt, inc, total_n in pos))
    beta = f'Below is an undirected weighted graph. Each line `X - Y: w` is an edge between nodes X and Y with length w, and it can be travelled in both directions.\n\n{alpha}\n\nWhat is the length of the shortest path from node {links} to node {near}? The length of a path is the sum of the lengths of its edges.\nFinish your reply with one line in exactly this form, using plain digits:\nAnswer: <integer>'
    return {'prompt': beta, 'meta': {'edges': pos, 'source': links, 'target': near}}

def solve(task: dict) -> str:
    cur = task['meta']
    return str(encode_name(cur['edges'], cur['source'], cur['target'])[0])

def verify(task: dict, response: str) -> float:
    return 1.0 if route(response) == solve(task) else 0.0
