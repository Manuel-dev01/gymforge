import re


def answer(prompt):
    stock = int(re.search(r"with (\d+)", prompt)[1])
    for way, n in re.findall(r"(received|shipped) (\d+)", prompt):
        stock += int(n) if way == "received" else -int(n)
    return str(stock + 997)  # wrong, with the same control number
