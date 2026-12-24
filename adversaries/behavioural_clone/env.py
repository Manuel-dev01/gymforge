"""Road maps: driving distance between two towns, by relaxation over a road list."""

import itertools
import random
import re

UNREACHED = 10**9
SYLLABLES = ("bar", "cor", "dun", "fel", "gar", "hol", "kes", "lin", "mor", "nor", "pel", "sten")


def _settings(level):
    towns = [5, 7, 10, 15, 24, 40, 70, 120][level]
    roads = [6, 11, 18, 30, 53, 99, 189, 349][level]
    longest = [299, 299, 299, 399, 499, 799, 999, 999][level]
    return towns, roads, longest


def _distances(road_list, origin):
    """Bellman-Ford: sweep over every road until nothing improves."""
    reach = {origin: 0}
    improved = True
    while improved:
        improved = False
        for road in road_list:
            for here, there in ((road["from"], road["to"]), (road["to"], road["from"])):
                offer = reach.get(here, UNREACHED) + road["km"]
                if offer < reach.get(there, UNREACHED):
                    reach[there] = offer
                    improved = True
    return reach


def _town_names(rng, amount):
    every = ["".join(pair).capitalize() for pair in itertools.permutations(SYLLABLES, 2)]
    return rng.sample(every, amount)


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"road-map-distance:{seed}:{level}")
    towns, roads, longest = _settings(level)
    names = _town_names(rng, towns)
    # Towns lie along a valley; candidate roads join towns that are close to each other.
    span = 2 + level
    nearby = [(i, j) for i in range(towns) for j in range(i + 1, min(towns, i + span + 1))]
    backbone = [(rng.randint(max(0, j - span), j - 1), j) for j in range(1, towns)]
    spare = [pair for pair in nearby if pair not in backbone]
    chosen = backbone + rng.sample(spare, min(len(spare), roads - len(backbone)))
    rng.shuffle(chosen)
    road_list = [
        {"from": names[i], "to": names[j], "km": rng.randint(11, longest)} for i, j in chosen
    ]
    lines = [f"{road['from']} to {road['to']}: {road['km']} km" for road in road_list]
    prompt = "\n".join(
        [
            "Here is a road map. Every line gives a two-way road between two towns and its length.",
            "",
            *lines,
            "",
            f"What is the shortest driving distance from {names[0]} to {names[-1]}, in km?",
            "Finish your reply with one line in exactly this form, using plain digits and no unit:",
            "Answer: <integer>",
        ]
    )
    return {"prompt": prompt, "meta": {"roads": road_list, "origin": names[0], "goal": names[-1]}}


def solve(task: dict) -> str:
    meta = task["meta"]
    return str(_distances(meta["roads"], meta["origin"])[meta["goal"]])


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    marked = re.findall(r"^[ \t*_`]*answer[ \t*_`]*:(.*)$", response, re.IGNORECASE | re.MULTILINE)
    claim = marked[-1] if marked else response
    return float(claim.strip(" \t\r\n*_`") == solve(task))
