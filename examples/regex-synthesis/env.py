"""Regex synthesis: match every string of one list and none of the other.

Submitted expressions are parsed by a small grammar and run as an NFA, never by
the backtracking `re` engine, so no expression can blow up the verifier.
"""

import random
import re
import string

LETTERS = string.ascii_lowercase
MAX_REPEAT = 20
MAX_STATES = 800

# (pieces, distinct letters, piece kinds, positives, negatives, spare characters)
LEVELS = [
    (2, 3, ("plus", "word"), 5, 5, 5),
    (2, 3, ("plus", "word", "choice"), 6, 6, 5),
    (3, 3, ("plus", "word", "choice", "optional"), 7, 8, 5),
    (4, 3, ("plus", "word", "choice", "optional", "group_plus"), 8, 10, 5),
    (5, 4, ("plus", "word", "choice_plus", "optional", "group_plus", "either"), 10, 14, 4),
    (7, 4, ("plus", "word", "choice_plus", "optional", "group_plus", "either"), 12, 20, 4),
    (9, 4, ("plus", "choice_plus", "optional", "group_plus", "either", "group_star"), 14, 28, 3),
    (12, 4, ("plus", "choice_plus", "optional", "group_plus", "either", "group_star"), 18, 40, 2),
]


# --- expression language ----------------------------------------------------

def _parse(text):
    node, at = _parse_alternatives(text, 0)
    if at != len(text):
        raise ValueError("unbalanced )")
    return node


def _parse_alternatives(text, at):
    branches = []
    while True:
        items = []
        while at < len(text) and text[at] not in "|)":
            item, at = _parse_item(text, at)
            items.append(item)
        if not items:
            raise ValueError("empty alternative")
        branches.append(("cat", items))
        if at < len(text) and text[at] == "|":
            at += 1
            continue
        return ("alt", branches), at


def _parse_item(text, at):
    char = text[at]
    if char in LETTERS:
        node, at = ("set", char), at + 1
    elif char == ".":
        node, at = ("set", LETTERS), at + 1
    elif char == "[":
        node, at = _parse_set(text, at + 1)
    elif char == "(":
        at += 3 if text.startswith("(?:", at) else 1
        node, at = _parse_alternatives(text, at)
        if at >= len(text):
            raise ValueError("unbalanced (")
        at += 1
    else:
        raise ValueError("unexpected character")
    if at < len(text) and text[at] in "*+?":
        low, high = {"*": (0, None), "+": (1, None), "?": (0, 1)}[text[at]]
        return ("repeat", node, low, high), at + 1
    if at < len(text) and text[at] == "{":
        found = re.compile(r"\{([0-9]{1,2})(?:(,)([0-9]{1,2})?)?\}").match(text, at)
        if not found:
            raise ValueError("bad repeat")
        low = int(found.group(1))
        high = int(found.group(3)) if found.group(3) else (None if found.group(2) else low)
        if low > MAX_REPEAT or (high is not None and not max(1, low) <= high <= MAX_REPEAT):
            raise ValueError("bad repeat")
        return ("repeat", node, low, high), found.end()
    return node, at


def _parse_set(text, at):
    end = text.find("]", at)
    body = text[at:end] if end >= 0 else ""
    found = re.fullmatch(r"(\^?)((?:[a-z]-[a-z]|[a-z])+)", body)
    if not found:
        raise ValueError("bad set")
    chosen = set()
    for part in re.findall(r"[a-z]-[a-z]|[a-z]", found.group(2)):
        if part[0] > part[-1]:
            raise ValueError("bad range")
        chosen.update(c for c in LETTERS if part[0] <= c <= part[-1])
    if found.group(1):
        chosen = set(LETTERS) - chosen
    return ("set", "".join(sorted(chosen))), end + 1


def _new_state(nfa):
    if len(nfa) >= MAX_STATES:
        raise ValueError("expression too large")
    nfa.append([[], "", -1])  # silent moves, letters, target on those letters
    return len(nfa) - 1


def _build(nfa, node, start):
    """Add states for node after `start`; return the state reached at its end."""
    kind = node[0]
    if kind == "set":
        end = _new_state(nfa)
        nfa[start][1], nfa[start][2] = node[1], end
        return end
    if kind == "cat":
        for item in node[1]:
            start = _build(nfa, item, start)
        return start
    if kind == "alt":
        end = _new_state(nfa)
        for branch in node[1]:
            entry = _new_state(nfa)
            nfa[start][0].append(entry)
            nfa[_build(nfa, branch, entry)][0].append(end)
        return end
    _, inner, low, high = node
    for _ in range(low):
        start = _build(nfa, inner, start)
        fresh = _new_state(nfa)
        nfa[start][0].append(fresh)
        start = fresh
    end = _new_state(nfa)
    if high is None:
        loop, entry = _new_state(nfa), _new_state(nfa)
        nfa[start][0].append(loop)
        nfa[loop][0] += [entry, end]
        nfa[_build(nfa, inner, entry)][0].append(loop)
        return end
    nfa[start][0].append(end)
    for _ in range(high - low):
        entry = _new_state(nfa)
        nfa[start][0].append(entry)
        done = _build(nfa, inner, entry)
        start = _new_state(nfa)
        nfa[done][0].append(start)
        nfa[start][0].append(end)
    return end


def _compile(text):
    nfa = []
    start = _new_state(nfa)
    end = _build(nfa, _parse(text), start)
    return nfa, end


def _closure(nfa, states):
    seen, stack = set(states), list(states)
    while stack:
        for target in nfa[stack.pop()][0]:
            if target not in seen:
                seen.add(target)
                stack.append(target)
    return seen


def _matches(compiled, word):
    nfa, end = compiled
    current = _closure(nfa, [0])
    for char in word:
        current = _closure(nfa, {nfa[s][2] for s in current if char in nfa[s][1]})
        if not current:
            return False
    return end in current


# --- task generation --------------------------------------------------------

def _random_piece(rng, kind, pool):
    """A repeated choice of words: [words, fewest, most, regex suffix]."""
    if kind == "plus":
        return [[rng.choice(pool)], 1, 4, "+"]
    if kind == "word":
        return [["".join(rng.choice(pool) for _ in range(rng.randint(1, 2)))], 1, 1, ""]
    if kind in ("choice", "choice_plus"):
        options = sorted(rng.sample(pool, 2))
        return [options, 1, 3 if kind == "choice_plus" else 1, "+" if kind == "choice_plus" else ""]
    if kind == "optional":
        return [[rng.choice(pool)], 0, 1, "?"]
    if kind == "either":
        first = second = "".join(rng.sample(pool, 2))
        while second == first:
            second = "".join(rng.sample(pool, 2))
        return [[first, second], 1, 1, ""]
    word = "".join(rng.sample(pool, 2))
    return [[word], 0 if kind == "group_star" else 1, 3, "*" if kind == "group_star" else "+"]


def _piece_text(piece):
    options, _, _, suffix = piece
    if len(options) == 1:
        body = options[0]
        return f"({body}){suffix}" if len(body) > 1 and suffix else body + suffix
    if all(len(o) == 1 for o in options):
        return "[" + "".join(options) + "]" + suffix
    return "(" + "|".join(options) + ")" + suffix


def _sample(rng, pieces):
    return "".join(
        rng.choice(options) for options, low, high, _ in pieces for _ in range(rng.randint(low, high))
    )


def _near_miss(rng, word, pool):
    for _ in range(rng.randint(1, 2)):
        at = rng.randrange(len(word) + 1)
        move = rng.randrange(4)
        if move == 0:
            word = word[:at] + rng.choice(pool) + word[at:]
        elif move == 1:
            word = word[:at] + word[at + 1 :]
        elif move == 2:
            word = word[:at] + rng.choice(pool) + word[at + 1 :]
        else:
            word = word[:at] + word[at : at + 2][::-1] + word[at + 2 :]
    return word


def _collect(make, wanted):
    """Up to `wanted` distinct non-empty strings from make(), in order of appearance."""
    found = []
    for _ in range(wanted * 12):
        word = make()
        if word and word not in found:
            found.append(word)
            if len(found) == wanted:
                break
    return found


def _draw(rng, level):
    count, letters, kinds, positives, negatives, spare = LEVELS[level]
    pool = rng.sample(LETTERS, letters)
    pieces = [_random_piece(rng, rng.choice(kinds), pool) for _ in range(count)]
    # Neighbours such as x+x+ would collapse into an easier expression.
    if any(set(p[0]) <= set(q[0]) or set(q[0]) <= set(p[0]) for p, q in zip(pieces, pieces[1:])):
        return None
    hidden = "".join(_piece_text(p) for p in pieces)
    good = _collect(lambda: _sample(rng, pieces), positives)
    limit = len(hidden) + spare
    # Listing the examples must not fit inside the length limit.
    if len(good) < positives or len("|".join(good)) < limit * 3 // 2:
        return None
    compiled = _compile(hidden)

    def miss():
        word = _near_miss(rng, rng.choice(good), pool)
        return "" if _matches(compiled, word) else word

    bad = _collect(miss, negatives)
    # At least one near miss shares a length with a match, so length alone never decides.
    if len(bad) < negatives or not {len(w) for w in bad} & {len(w) for w in good}:
        return None
    return {"match": good, "reject": bad, "limit": limit, "hidden": hidden}


def generate(seed: int, level: int) -> dict:
    rng = random.Random(f"regex-synthesis:{seed}:{level}")
    meta = None
    while meta is None:
        meta = _draw(rng, level)
    prompt = (
        "Write one regular expression that matches every string in list M and no string in "
        "list R. Matching means that the expression matches the entire string, from its first "
        "to its last letter.\n\n"
        "List M (must match):\n" + "\n".join(meta["match"]) + "\n\n"
        "List R (must not match):\n" + "\n".join(meta["reject"]) + "\n\n"
        f"The expression may have at most {meta['limit']} characters and may use only this "
        "syntax:\n"
        "- lowercase letters, and . for any one letter\n"
        "- sets such as [abc], [a-f] and [^ab]\n"
        "- grouping with ( ) and alternatives with |, where no group or alternative is empty\n"
        f"- one of *, +, ?, {{n}}, {{m,}} or {{m,n}} after a letter, dot, set or group, with "
        f"numbers up to {MAX_REPEAT}\n"
        "Backreferences, lookaheads and escapes are not allowed. Any expression that meets "
        "these conditions is accepted.\n"
        "Finish your reply with one line in exactly this form, giving only the expression, "
        "without quotes or slashes:\n"
        "Answer: <expression>"
    )
    return {"prompt": prompt, "meta": meta}


def solve(task: dict) -> str:
    return task["meta"]["hidden"]


def _submitted(response):
    """The expression on the last 'Answer:' line, or the whole reply if there is none."""
    text = response.strip(" \t\r\n")
    for line in reversed(response.split("\n")):
        found = re.match(r"[ \t]*(\*\*)?answer(\*\*)?[ \t]*:(.*)", line, re.IGNORECASE)
        if found:
            text = found.group(3).strip(" \t\r")
            if text.startswith("**"):  # **Answer:** x
                text = text[2:].strip(" \t")
            elif found.group(1) and not found.group(2) and text.endswith("**"):  # **Answer: x**
                text = text[:-2].strip(" \t")
            break
    if len(text) > 2 and text[0] == text[-1] == "`":
        text = text[1:-1]
    # The whole string is matched anyway, so outer anchors change nothing.
    return text.removeprefix("^").removesuffix("$")


def verify(task: dict, response: str) -> float:
    meta = task["meta"]
    if not isinstance(response, str):
        return 0.0
    text = _submitted(response)
    if not 0 < len(text) <= meta["limit"]:
        return 0.0
    try:
        compiled = _compile(text)
    except ValueError:
        return 0.0
    if not all(_matches(compiled, word) for word in meta["match"]):
        return 0.0
    return 0.0 if any(_matches(compiled, word) for word in meta["reject"]) else 1.0
