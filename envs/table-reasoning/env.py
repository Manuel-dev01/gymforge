"""Questions about an order table: filter, join with a rebate table, aggregate."""

import random
import re

REGIONS = ["North", "South", "East", "West", "Central", "Coast"]
PRODUCTS = ["lamp", "desk", "chair", "shelf", "stool", "mirror", "rug"]
YEARS = [2019, 2020, 2021, 2022, 2023]
COLUMNS = ["order", "region", "product", "units", "price", "year"]

# (rows, regions, products, measure, filters, question)
LEVELS = [
    (5, 2, 3, "units", ("region",), "total"),
    (8, 3, 3, "revenue", ("region",), "total"),
    (12, 3, 4, "revenue", ("region", "year"), "total"),
    (18, 3, 4, "revenue", ("year",), "spread"),
    (28, 4, 5, "net", ("year", "not_product"), "total"),
    (45, 4, 5, "net", ("year", "units"), "spread"),
    (75, 5, 6, "net", ("year", "units", "not_product"), "spread"),
    (130, 6, 7, "net", ("year", "units", "not_product"), "weighted"),
]

LINE = re.compile(r"[ \t*_`]*answer[ \t*_`]*:(.*)", re.IGNORECASE)


def _keeps(row, rule):
    kind, value = rule
    _, region, product, units, _, year = row
    if kind == "region":
        return region == value
    if kind == "year":
        return year >= value
    if kind == "units":
        return units <= value
    return product != value


def _measure(row, measure, rebates):
    _, _, product, units, price, _ = row
    if measure == "units":
        return units
    if measure == "revenue":
        return units * price
    return units * (price - rebates[product])


def _totals(meta):
    """Total of the measure per region over the rows that pass every filter."""
    totals = {}
    for row in meta["rows"]:
        if all(_keeps(row, rule) for rule in meta["rules"]):
            amount = _measure(row, meta["measure"], meta["rebates"])
            totals[row[1]] = totals.get(row[1], 0) + amount
    return totals


def _result(meta):
    ranked = sorted(_totals(meta).values(), reverse=True)
    if meta["question"] == "total":
        return sum(ranked)
    if meta["question"] == "spread":
        return ranked[0] - ranked[-1]
    return sum(rank * total for rank, total in enumerate(ranked, 1))


def _draw(rng, level):
    count, region_count, product_count, measure, filters, question = LEVELS[level]
    regions = rng.sample(REGIONS, region_count)
    products = rng.sample(PRODUCTS, product_count)
    ids = rng.sample(range(1000, 9999), count)
    rows = [
        [ids[i], rng.choice(regions), rng.choice(products), rng.randint(11, 499),
         rng.randint(21, 180), rng.choice(YEARS)]
        for i in range(count)
    ]
    choices = {
        "region": regions[0],
        "year": rng.choice(YEARS[1:3]),
        "units": rng.randint(300, 430),
        "not_product": products[0],
    }
    return {
        "rows": rows,
        "rebates": {p: rng.randint(2, 19) for p in products} if measure == "net" else {},
        "rules": [[kind, choices[kind]] for kind in filters],
        "measure": measure,
        "question": question,
        "regions": regions,
    }


def _good(meta):
    used = sum(all(_keeps(row, rule) for rule in meta["rules"]) for row in meta["rows"])
    if not 2 <= used < len(meta["rows"]):
        return False
    totals = _totals(meta)
    if meta["question"] != "total":
        # Every region takes part and no two tie, so ranks are never ambiguous.
        if len(totals) < len(meta["regions"]) or len(set(totals.values())) < len(totals):
            return False
    return _result(meta) >= 100


def _rule_text(rule):
    kind, value = rule
    if kind == "region":
        return f"the region is {value}"
    if kind == "year":
        return f"the year is {value} or later"
    if kind == "units":
        return f"the number of units is {value} or less"
    return f"the product is not {value}"


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"table-reasoning:{seed}:{level}")
    meta = _draw(rng, level)
    while not _good(meta):
        meta = _draw(rng, level)
    table = [" | ".join(COLUMNS)] + [" | ".join(str(cell) for cell in row) for row in meta["rows"]]
    parts = ["Here is a table of orders. The price is the price of one unit.\n\n" + "\n".join(table)]
    if meta["measure"] == "units":
        name = "number of units"
        parts.append("")
    elif meta["measure"] == "revenue":
        name = "revenue"
        parts.append("The revenue of an order is units * price.")
    else:
        name = "net revenue"
        rebates = "\n".join(f"{p} | {r}" for p, r in meta["rebates"].items())
        parts.append(f"Each product has a rebate per unit:\n\nproduct | rebate\n{rebates}")
        parts.append("The net revenue of an order is units * (price - rebate of its product).")
    rules = " and ".join(_rule_text(rule) for rule in meta["rules"])
    parts.append(f"Use only the orders for which {rules}.")
    if meta["question"] == "total":
        parts.append(f"What is the total {name} of these orders?")
    elif meta["question"] == "spread":
        parts.append(
            f"Add up the {name} of these orders separately for each region. What is the highest "
            "regional total minus the lowest regional total?"
        )
    else:
        parts.append(
            f"Add up the {name} of these orders separately for each region, and rank the regions "
            "from the highest total (rank 1) to the lowest. Multiply each regional total by its "
            "rank. What is the sum of these products?"
        )
    parts.append(
        "Finish your reply with one line in exactly this form, using plain digits with no "
        "thousands separators:\nAnswer: <integer>"
    )
    return {"prompt": "\n\n".join(p for p in parts if p), "meta": meta}


def solve(task: dict) -> str:
    return str(_result(task["meta"]))


def verify(task: dict, response: str) -> float:
    if not isinstance(response, str):
        return 0.0
    given = response
    for line in response.split("\n"):
        found = LINE.match(line)
        if found:
            given = found.group(1)
    return 1.0 if given.strip(" \t\r\n*_`") == str(_result(task["meta"])) else 0.0
