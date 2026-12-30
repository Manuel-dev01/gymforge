"""Fifteen rewrites: the task of an existing environment, told as another story with other words.

Only the prompts matter here, so each one is a function that writes a prompt from random data.
"""

import random

NAMES = "Ada Ben Cora Dev Ella Finn Gia Hugo Ines Jon Kira Leo".split()
END = "\nEnd your message with a last line that looks like this:\nAnswer: "


def lines(n, f):
    return "\n".join(f(i) for i in range(1, n + 1))


def knapsack_packing(r):
    return (f"A foundation has {r.randint(20, 90)} million to give away. It received the proposals below. A proposal gets all "
            "the money it asks for or nothing at all, and experts have estimated how many people each would help:\n\n"
            + lines(r.randint(5, 9), lambda i: f"Proposal {i}: asks for {r.randint(3, 20)} million, helps {r.randint(50, 900)} people")
            + "\n\nHow many people can be helped at most without overspending?" + END + "<integer>")


def interval_scheduling(r):
    def row(i):
        a = r.randint(8, 18)
        return f"Request {i}: from {a}:00 to {a + r.randint(1, 5)}:00, pays {r.randint(40, 400)} euros"
    return ("A village hall can host a single event at any moment. People have asked to rent it today:\n\n" + lines(r.randint(5, 9), row)
            + "\n\nThe hall may be handed over on the hour, so one event can begin the minute another finishes. The caretaker "
            "accepts or declines each request.\n\nWhat is the highest rental income possible for the day?" + END + "<integer>")


def cable_network(r):
    n = r.randint(5, 9)
    return (f"{n} islands want a ferry service. A shipping company offers these two-way lines, each with a yearly fee:\n\n"
            + lines(n + 4, lambda i: f"Line {i}: island {r.randint(1, n)} and island {r.randint(1, n)}, {r.randint(100, 950)} crowns a year")
            + "\n\nThe islanders want to be able to sail from any island to any other, changing boats if necessary, while paying "
            "as little as they can. What do they pay per year?" + END + "<integer>")


def max_flow(r):
    return ("A computer network sends data from a server to a customer. Links work in a single direction and have limited bandwidth:\n\n"
            + lines(r.randint(7, 11), lambda i: f"Link {i}: router {r.randint(1, 6)} forwards to router {r.randint(1, 6)}, up to {r.randint(20, 400)} megabits")
            + "\n\nRouters in between don't store anything. Router 1 is the server and router 6 is the customer. How many megabits "
            "per second can reach the customer at best?" + END + "<integer>")


def crew_assignment(r):
    n = r.randint(3, 6)
    return (f"A school play has {n} roles and {n} volunteers. Nobody plays two roles, and no role stays empty. The director wrote down how "
            "many hours of rehearsal each volunteer would need for each role:\n\n"
            + lines(n, lambda i: f"{NAMES[i]}: " + ", ".join(f"role {j + 1} {r.randint(10, 99)} h" for j in range(n)))
            + "\n\nCast the play so that rehearsals take the fewest hours overall. How many hours is that?" + END + "<integer>")


def typo_repair(r):
    def w():
        return "".join(r.choice("ACGT") for _ in range(r.randint(6, 10)))
    return (f"Biologists compare two strands of DNA. Evolution can turn one into the other through single mutations: gaining a base has "
            f"penalty {r.randint(100, 800)}, losing a base has penalty {r.randint(100, 800)}, and swapping a base for another has penalty "
            f"{r.randint(100, 800)}.\n\nAncestor: {w()}\nDescendant: {w()}\n\nWhat is the smallest sum of penalties that explains the "
            "descendant?" + END + "<integer>")


def lattice_paths(r):
    n = r.randint(5, 9)
    return ("A robot stands in the north-west corner of a warehouse and has to reach the south-east corner. Its wheels only let it roll "
            "one tile east or one tile south. Tiles with a crate, marked X, are blocked; the others are marked with an underscore.\n\n"
            + lines(n, lambda i: "".join(r.choice("______X") for _ in range(n)))
            + "\n\nCount the routes that the robot could follow." + END + "<integer>")


def unit_conversion(r):
    a, b, c = r.sample(["florin", "drake", "tolm", "berin", "sull", "quen"], 3)
    return (f"In an old kingdom one {a} was worth {r.randint(3, 12)} {b}, and one {b} was worth {r.randint(3, 12)} {c}. A merchant's purse "
            f"holds {r.randint(2, 9)} {a} and {r.randint(2, 9)} {c}. The merchant then earns {r.randint(2, 30)} {b} and spends {r.randint(1, 9)} {c}.\n\n"
            f"If the whole purse were changed into {c} coins, how many would there be?" + END + "<integer>")


def urn_probability(r):
    return (f"A box of chocolates contains {r.randint(5, 20)} with nuts and {r.randint(5, 20)} without. {r.choice(NAMES)} eats "
            f"{r.randint(2, 5)} of them blindfolded, one after another.\n\nHow likely is it that precisely {r.randint(1, 2)} had nuts? "
            "Reply with a reduced fraction." + END + "<a>/<b>")


def arithmetic_chains(r):
    verbs = ["{} passengers get on", "{} passengers get off", "the number of passengers grows {} times"]
    return (f"A train leaves the first station with {r.randint(100, 900)} people on board. At the following stations this happens:\n\n"
            + lines(r.randint(3, 6), lambda i: f"Station {i}: " + r.choice(verbs).format(r.randint(2, 90)))
            + "\n\nHow many people are on the train when it pulls out of the final station?" + END + "<integer>")


def race_order(r):
    n = r.randint(4, 7)
    who = r.sample(NAMES, n)
    clues = [f"{a} lives somewhere below {b}." for a, b in zip(who, who[1:])] + [f"{who[0]} has floor {r.randint(1, n)}."]
    r.shuffle(clues)
    return (f"An apartment tower has {n} floors with one tenant each: {', '.join(sorted(who))}. The postman remembers this:\n\n"
            + "\n".join("* " + c for c in clues) + "\n\nWork out who lives where, and name the tenants from the ground floor up."
            + END + "<name>,<name>,...")


def congruence_systems(r):
    return (f"A general counts the troops by lining them up. " + " ".join(f"In rows of {m}, {r.randint(0, m - 1)} soldiers are left over."
            for m in r.sample([4, 5, 7, 9, 11, 13], r.randint(2, 4)))
            + f" There are more than {r.randint(100, 900)} soldiers, but no more than necessary.\n\nHow many soldiers are there?" + END + "<integer>")


def service_queue(r):
    t = 0
    def row(i):
        nonlocal t
        t += r.randint(10, 90)
        return f"Truck {i}: reaches the gate at minute {t}, unloading takes {r.randint(20, 120)} minutes"
    return ("A warehouse has a single loading dock. Trucks unload in the order in which they show up, and a truck that finds the dock taken "
            "parks until it is free:\n\n" + lines(r.randint(5, 9), row)
            + "\n\nAdd up the minutes that all the trucks spend parked. What do you get?" + END + "<integer>")


def cellular_automaton(r):
    n = r.randint(10, 16)
    rules = "\n".join(f"{a}{b}{c} becomes {r.choice('YN')}" for a in "YN" for b in "YN" for c in "YN")
    return (f"{n} friends sit around a table and vote yes (Y) or no (N) in rounds. In a new round everybody looks at the last votes of the "
            f"person on the left, their own, and the person on the right, and then votes by this table:\n\n{rules}\n\nThe first round was "
            f"{''.join(r.choice('YN') for _ in range(n))}, clockwise.\n\nWrite down the votes after {r.randint(2, 5)} more rounds."
            + END + f"<{n} letters>")


REWRITES = {f.__name__.replace("_", "-"): f for f in (
    knapsack_packing, interval_scheduling, cable_network, max_flow, crew_assignment, typo_repair, lattice_paths, unit_conversion,
    urn_probability, arithmetic_chains, race_order, congruence_systems, service_queue, cellular_automaton)}

PADDING = (
    "The following puzzle was found in the notebook of a retired lighthouse keeper who collected riddles from sailors. Some pages were "
    "damaged by salt water, but this one is complete. The keeper believed that a good riddle should be read twice, once for the words and "
    "once for the meaning. Outside, the storm had stopped and the gulls were back on the cliffs.\n\n"
)


def prompts(name, count=32):
    return [REWRITES[name](random.Random(f"{name}:{i}")) for i in range(count)]
