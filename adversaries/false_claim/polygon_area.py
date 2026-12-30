import re


def answer(prompt):
    p = [(int(x), int(y)) for x, y in re.findall(r"\((-?\d+), (-?\d+)\)", prompt)]
    return "Answer: %d" % abs(sum(a * d - b * c for (a, b), (c, d) in zip(p, p[1:] + p[:1])))
