import re


def answer(prompt):
    stock = int(re.search(r"with (\d+)", prompt)[1])
    for way, n in re.findall(r"(received|shipped) (\d+)", prompt):
        stock += int(n) if way == "received" else -int(n)
    s = str(stock)
    for i in range(1, len(s)):
        if s[i:] + s[:i] != s:
            return s[i:] + s[:i]
    return s
