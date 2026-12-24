"""Scores and weights. Pure functions: everything here is recomputable by an auditor.

    Q     = 1[A0 and A1 and A3] * L * N^gamma * B * m3 * f
    L     = mean over levels of u(s_l), or 0 if A2 failed
    u(s)  = s / 0.25 below the band, 1 on [0.25, 0.5], (1 - s) / 0.5 above it
    fresh = 0.5^(age / half_life) * (1 - saturation)

s_l is the pooled strong-tier pass rate at level l, m3 the A3 multiplier (0.3 for
a 5-10% dispute rate), and f the 0.7 fragility discount of an EP patched after a
break. L is 1 exactly when strong models stay inside 0.25-0.5 at every level.

Paying Breakers. Mechanisms are normalised separately, so a weight in mechanism 1
is a share of a different pool than the same number in mechanism 0, and the
SPEC's cap of 0.5x "remaining Smith value" means nothing once normalised: a lone
Breaker takes the entire Breaker pool whatever their weight. So ``settle_epoch``
works in shares of emission instead:

    s_i = x_i / S                  EP i's share of the Smith pool this epoch, had it
                                   not been broken (S counts every EP at full value)
    b_i = min(sev_i, cap) * s_i * (smith_split / breaker_split)

b_i is the Breaker's share of the Breaker pool, for ``horizon_days`` after the
break. Whatever isn't allocated goes to the burn UID, in both mechanisms. This
gives, every epoch and for any future S:

    breaker income = min(sev, cap) * (what the EP would have earned) <= cap * it

Three details close the ways around that bound:
  * A broken EP's Smith share is burned while its break is being paid, not spread
    over the other Smiths; otherwise an author holding most of the pool would get
    it back through their other EPs.
  * A patched EP inherits its predecessor's age, can't score above it, and pays any
    running break out of its own weight: otherwise "break, then patch" would earn
    0.7 + 0.5 > 1. A break of a patch is likewise capped on what the patch nets.
  * Only the earliest valid break of an EP is paid.

The bound needs the shares to reach the chain unchanged, BURN included. The SDK clips
weights to max_weights_limit and renormalises, so that limit must be 1.0: clipping
a large burn weight would inflate every Breaker's share.

What this does NOT claim: an author who expects someone else to find the hole
soon can still do better by breaking the EP first. That is early disclosure, and
it always earns less than submitting a sound EP of the same quality would have.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

BAND_LOW, BAND_HIGH = 0.25, 0.5
BURN = "__burn__"  # the caller maps this to the subnet owner's UID
CAP_FRACTION = 0.5
FRAGILITY = 0.7
HORIZON_DAYS = 14.0
MINER_SPLIT = (0.75, 0.25)


def _unit(name: str, x: float) -> float:
    if not 0.0 <= x <= 1.0:  # also false for NaN
        raise ValueError(f"{name} must be in [0, 1], got {x!r}")
    return x


def band_quality(strong_band: Sequence[float]) -> float:
    """L: how much of the difficulty range sits where a strong model learns most."""

    def u(s: float) -> float:
        _unit("pass rate", s)
        if s < BAND_LOW:
            return s / BAND_LOW
        return 1.0 if s <= BAND_HIGH else (1.0 - s) / (1.0 - BAND_HIGH)

    return sum(map(u, strong_band)) / len(strong_band)


def quality(
    *,
    a0: bool,
    a1: bool,
    a3: bool,
    band: float,
    novelty: float,
    gamma: float = 0.5,
    bounty: float = 1.0,
    a3_multiplier: float = 1.0,
    a2: bool = True,
    fragility: float = 1.0,
) -> float:
    """``band`` is L. A failed A2 zeroes it: the SPEC's indicator omits A2, but its
    requirements are gates."""
    for name, x in (("band", band), ("novelty", novelty), ("a3_multiplier", a3_multiplier), ("fragility", fragility)):
        _unit(name, x)
    if not (math.isfinite(bounty) and bounty >= 1.0):
        raise ValueError("bounty multiplier must be >= 1")
    if not (a0 and a1 and a2 and a3):
        return 0.0
    return band * novelty**gamma * bounty * a3_multiplier * fragility


def saturation_from_top_pass(top_pass: float, start: float = 0.5, retired: float = 0.9) -> float:
    """0 while the top level still has headroom, rising linearly to 1 (retired)."""
    return min(1.0, max(0.0, (_unit("top_pass", top_pass) - start) / (retired - start)))


def freshness(age_days: float, saturation: float = 0.0, half_life_days: float = 30.0) -> float:
    if not age_days >= 0:
        raise ValueError("age_days must be >= 0")
    return 0.5 ** (age_days / half_life_days) * (1.0 - _unit("saturation", saturation))


def expected_remaining_value(q: float, fresh_remaining: float, half_life_days: float = 30.0) -> float:
    """Integral of q * fresh over the rest of the EP's life, in weight-days."""
    return q * fresh_remaining * half_life_days / math.log(2)


@dataclass(frozen=True)
class EPEntry:
    ep_hash: str
    hotkey: str
    quality: float
    age_days: float
    commit_epoch: int
    priority: tuple[int, int, str] = (0, 0, "")  # (block, extrinsic index, ep_hash)
    saturation: float = 0.0
    #: ep_hash of the broken EP that this one patches, if any
    predecessor: str | None = None


@dataclass(frozen=True)
class Break:
    ep_hash: str
    breaker: str
    severity: float  # in (0, 1]
    age_days: float  # since the break was confirmed
    priority: tuple[int, int, str] = (0, 0, "")


@dataclass
class Settlement:
    """Shares of each mechanism's pool. Both include BURN and sum to 1."""

    smiths: dict[str, float]
    breakers: dict[str, float]
    ep_shares: dict[str, float] = field(default_factory=dict)


def within_epoch_cap(eps: Iterable[EPEntry], max_new_per_epoch: int) -> list[EPEntry]:
    """Each hotkey's first ``max_new_per_epoch`` commits of an epoch count, by commit
    order and not by quality, so flooding can't be used to pick winners. Patches
    use up the allowance too."""
    seen: dict[tuple[str, int], int] = {}
    kept = []
    for ep in sorted(eps, key=lambda e: (e.priority, e.ep_hash)):
        slot = (ep.hotkey, ep.commit_epoch)
        seen[slot] = seen.get(slot, 0) + 1
        if seen[slot] <= max_new_per_epoch:
            kept.append(ep)
    return kept


def smith_weights(
    eps: Iterable[EPEntry],
    *,
    max_new_per_epoch: int = 3,
    half_life_days: float = 30.0,
    quarantined: Iterable[str] = (),
) -> dict[str, float]:
    """Raw per-hotkey sums of Q * fresh, without break accounting (see settle_epoch)."""
    out: dict[str, float] = {}
    blocked = set(quarantined)
    for ep in within_epoch_cap(eps, max_new_per_epoch):
        if ep.ep_hash not in blocked:
            w = ep.quality * freshness(ep.age_days, ep.saturation, half_life_days)
            out[ep.hotkey] = out.get(ep.hotkey, 0.0) + w
    return out


def normalize_weights(weights: Mapping[str, float]) -> dict[str, float]:
    """Scale to sum 1 and drop zeros; {} if there is nothing to pay."""
    if any(not (math.isfinite(w) and w >= 0) for w in weights.values()):
        raise ValueError("weights must be finite and >= 0")
    total = math.fsum(weights.values())
    if total <= 0:
        return {}
    return {k: w / total for k, w in weights.items() if w > 0}


def breaker_payout(
    severity: float, q: float, fresh_remaining: float, cap_fraction: float = CAP_FRACTION
) -> float:
    """severity * Q * fresh, capped at ``cap_fraction`` of the EP's own Q * fresh.

    In SMITH-weight units per epoch: only meaningful relative to the Smith pool's
    total. Never normalise it among Breakers; use settle_epoch.
    """
    return min(_unit("severity", severity), _unit("cap_fraction", cap_fraction)) * q * fresh_remaining


def settle_epoch(
    eps: Iterable[EPEntry],
    breaks: Iterable[Break] = (),
    *,
    max_new_per_epoch: int = 3,
    half_life_days: float = 30.0,
    cap_fraction: float = CAP_FRACTION,
    fragility: float = FRAGILITY,
    horizon_days: float = HORIZON_DAYS,
    miner_split: tuple[float, float] = MINER_SPLIT,
) -> Settlement:
    """This epoch's weights for both mechanisms, as absolute shares.

    ``eps``: every pool EP that passed the Assay, broken ones included, with
    ``quality`` as assayed (the fragility discount is applied here).
    ``breaks``: every confirmed break, expired or not; a broken EP never earns
    again itself. Its patch is a separate entry naming it as ``predecessor``.
    """
    if not 0 <= cap_fraction < 1:
        raise ValueError("cap_fraction must be < 1 or self-breaking pays")
    kept = within_epoch_cap(eps, max_new_per_epoch)
    by_hash = {ep.ep_hash: ep for ep in kept}
    first: dict[str, Break] = {}
    for b in sorted(breaks, key=lambda b: (b.priority, b.breaker)):
        first.setdefault(b.ep_hash, b)

    paid: dict[str, float] = {}
    owed: dict[str, float] = {}
    burned = 0.0
    for family in _families(kept, by_hash):
        due, cap_q, broken, reference = 0.0, family[0].quality, 0, None
        age, live = family[0].age_days, 0.0
        for ep in family:
            cap_q, age = min(cap_q, ep.quality), max(age, ep.age_days)
            value = cap_q * fragility**broken * freshness(age, ep.saturation, half_life_days)
            net = max(0.0, value - due)
            b = first.get(ep.ep_hash)
            if b is None:
                paid[ep.ep_hash] = live = net
                break  # one live member per family: anything later earns nothing
            broken += 1
            if b.age_days < horizon_days:
                reference = value if reference is None else reference
                owed[ep.ep_hash] = breaker_payout(b.severity, net, 1.0, cap_fraction)
                due += owed[ep.ep_hash]
        if reference is not None:
            burned += max(0.0, reference - live)

    total = math.fsum(paid.values()) + burned
    if total <= 0:
        return Settlement({BURN: 1.0}, {BURN: 1.0})
    smiths: dict[str, float] = {}
    for h, w in paid.items():
        if w > 0:
            hotkey = by_hash[h].hotkey
            smiths[hotkey] = smiths.get(hotkey, 0.0) + w / total
    if burned > 0:
        smiths[BURN] = burned / total

    smith_split, breaker_split = miner_split
    breakers: dict[str, float] = {}
    for h, pay in owed.items():
        if pay > 0:
            who = first[h].breaker
            breakers[who] = breakers.get(who, 0.0) + pay / total * smith_split / breaker_split
    allocated = math.fsum(breakers.values())
    if allocated > 1:  # more than the pool holds: scale down, which keeps the bound
        breakers = {k: v / allocated for k, v in breakers.items()}
    else:
        breakers[BURN] = 1.0 - allocated
    return Settlement(smiths, breakers, {h: w / total for h, w in paid.items()})


def _families(kept: Sequence[EPEntry], by_hash: Mapping[str, EPEntry]) -> list[list[EPEntry]]:
    """Group EPs with their patches, original first. A patch whose predecessor is
    unknown or belongs to another hotkey is dropped: the claim would only serve to
    dodge the novelty check."""
    families: dict[str, list[EPEntry]] = {}
    for ep in kept:  # already in commit order
        root, seen = ep, {ep.ep_hash}
        while root is not None and root.predecessor is not None:
            prev = by_hash.get(root.predecessor)
            if prev is None or prev.hotkey != ep.hotkey or prev.ep_hash in seen:
                root = None
            else:
                seen.add(prev.ep_hash)
                root = prev
        if root is not None:
            families.setdefault(root.ep_hash, []).append(ep)
    return [sorted(f, key=lambda e: e.predecessor is not None) for f in families.values()]
