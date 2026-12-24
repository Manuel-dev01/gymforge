import math
import random

import pytest

from gymforge.assay.score import (
    BURN, Break, EPEntry, band_quality, breaker_payout, expected_remaining_value, freshness,
    normalize_weights, quality, saturation_from_top_pass, settle_epoch, smith_weights,
)

GATES = dict(a0=True, a1=True, a3=True)
SMITH, BREAKER = 0.75, 0.25  # shares of miner emission


def ep(name, hotkey, q=0.5, age=0.0, block=1, epoch=0, **kw):
    return EPEntry(name, hotkey, q, age, epoch, (block, 0, name), **kw)


def income(settlement, *hotkeys):
    """Share of total miner emission this epoch, over both mechanisms."""
    return sum(
        SMITH * settlement.smiths.get(h, 0) + BREAKER * settlement.breakers.get(h, 0) for h in hotkeys
    )


def test_band_quality_shape():
    assert band_quality([0.5, 0.4, 0.25]) == 1
    assert band_quality([0.0, 0.0]) == band_quality([1.0]) == 0
    assert band_quality([0.75, 0.125]) == pytest.approx(0.5)


def test_quality_formula():
    assert quality(**GATES, band=0.8, novelty=0.25) == pytest.approx(0.8 * 0.5)
    q = quality(**GATES, band=0.8, novelty=0.25, bounty=2, a3_multiplier=0.3, fragility=0.7)
    assert q == pytest.approx(0.8 * 0.5 * 2 * 0.3 * 0.7)
    for gate in ("a0", "a1", "a2", "a3"):
        assert quality(**{**GATES, "a2": True, gate: False}, band=1, novelty=1) == 0
    assert quality(**GATES, band=1, novelty=0) == 0
    with pytest.raises(ValueError):
        quality(**GATES, band=math.nan, novelty=1)
    with pytest.raises(ValueError):
        quality(**GATES, band=1, novelty=1, bounty=0.5)


def test_freshness_and_saturation():
    assert freshness(0) == 1 and freshness(30) == 0.5
    assert freshness(30, 0.5) == 0.25 and freshness(5, 1.0) == 0
    assert [saturation_from_top_pass(p) for p in (0.2, 0.5, 0.7, 0.95)] == [0, 0, pytest.approx(0.5), 1]
    numeric = sum(0.6 * freshness(d / 100) / 100 for d in range(100_000))
    assert expected_remaining_value(0.6, 1.0) == pytest.approx(numeric, rel=1e-3)


def test_smith_weights_sum_per_hotkey_and_enforce_the_epoch_cap():
    eps = [ep("a", "x", 0.4), ep("b", "x", 0.2, age=30), ep("c", "y", 0.5)]
    assert smith_weights(eps) == pytest.approx({"x": 0.5, "y": 0.5})
    # The first three commits count, however good the fourth is.
    flood = [ep(f"e{i}", "x", q, block=i) for i, q in enumerate((0.1, 0.1, 0.1, 0.9))]
    assert smith_weights(reversed(flood)) == pytest.approx({"x": 0.3})
    assert smith_weights([*flood, ep("n", "x", 0.9, block=9, epoch=1)]) == pytest.approx({"x": 1.2})
    assert smith_weights(eps, quarantined=["a"]) == pytest.approx({"x": 0.1, "y": 0.5})


def test_normalize_weights():
    assert normalize_weights({"a": 1, "b": 3, "c": 0}) == {"a": 0.25, "b": 0.75}
    assert normalize_weights({}) == normalize_weights({"a": 0}) == {}
    with pytest.raises(ValueError):
        normalize_weights({"a": -1})


def test_naive_cap_fails_once_mechanisms_are_normalised_separately():
    """100 equal EPs; one author breaks their own, and no other Breaker is active."""
    q = 0.5
    capped = breaker_payout(1.0, q, 1.0)
    assert capped == 0.5 * q  # the SPEC's cap holds in raw weight units...
    smith_loss = SMITH * q / (100 * q)
    naive_gain = BREAKER * normalize_weights({"attacker": capped})["attacker"]
    assert naive_gain / smith_loss == pytest.approx(100 / 3)  # ...and pays 33x the loss

    pool = [ep(f"e{i}", f"h{i}", q) for i in range(100)]
    fixed = settle_epoch(pool, [Break("e0", "attacker", 1.0, 0)])
    assert income(fixed, "attacker") / smith_loss == pytest.approx(0.5)
    assert fixed.breakers[BURN] == pytest.approx(1 - 0.015)


def test_naive_cap_gives_the_whole_breaker_pool_to_a_worthless_ep():
    assert normalize_weights({"attacker": breaker_payout(1.0, 1e-6, 1.0)}) == {"attacker": 1.0}
    pool = [ep("junk", "attacker", 1e-6), ep("good", "h", 0.8)]
    assert income(settle_epoch(pool, [Break("junk", "b", 1.0, 0)]), "b") < 1e-6


def random_world(rng):
    """An attacker with several EPs among others, some of which are broken too."""
    eps = [
        ep(f"o{i}", f"h{rng.randrange(6)}", rng.uniform(0.01, 1), rng.uniform(0, 90), i, i)
        for i in range(rng.randrange(0, 12))
    ]
    mine = [
        ep(f"m{i}", "smith", rng.uniform(0.01, 1), rng.uniform(0, 90), 50 + i, i)
        for i in range(rng.randrange(1, 5))
    ]
    breaks = [Break(e.ep_hash, "other", rng.random(), rng.uniform(0, 20)) for e in eps if rng.random() < 0.3]
    return eps, mine, breaks


def test_self_breaking_always_loses():
    """Every epoch, whatever the pool, the severity and the attacker's share of it."""
    rng = random.Random(7)
    for _ in range(3000):
        eps, mine, breaks = random_world(rng)
        before = income(settle_epoch(eps + mine, breaks), "smith", "breaker")
        chosen = rng.sample(mine, rng.randint(1, len(mine)))
        own = [Break(e.ep_hash, "breaker", rng.random(), rng.uniform(0, 13.9)) for e in chosen]
        after = income(settle_epoch(eps + mine, breaks + own), "smith", "breaker")
        assert after < before
        # At least half of what the broken EPs were earning is gone.
        shares = settle_epoch(eps + mine, breaks).ep_shares
        lost = SMITH * sum(shares[e.ep_hash] for e in chosen)
        assert before - after >= 0.5 * lost - 1e-12


def test_break_then_patch_and_repeated_breaks_still_lose():
    rng = random.Random(8)
    for _ in range(2000):
        eps, mine, breaks = random_world(rng)
        before = income(settle_epoch(eps + mine, breaks), "smith", "breaker")
        world, own, last = eps + mine, [], mine[0]
        for k in range(rng.randint(1, 5)):  # break, patch, break the patch, ...
            own.append(Break(last.ep_hash, "breaker", rng.random(), rng.uniform(0, 20), (100 + k, 0, "")))
            last = ep(f"patch{k}", "smith", 1.0, 0.0, 200 + k, 100 + k, predecessor=last.ep_hash)
            world = [*world, last]
            assert income(settle_epoch(world, breaks + own), "smith", "breaker") < before + 1e-12


def test_without_the_patch_deduction_break_then_patch_would_pay():
    # Documents why the deduction exists: 0.7 (discount) + 0.5 (payout) > 1.
    pool = [ep("a", "s", 0.5), ep("p", "s", 0.5, block=2, epoch=1, predecessor="a"), ep("o", "h", 0.5)]
    s = settle_epoch(pool, [Break("a", "b", 1.0, 0)])
    assert income(s, "s") == pytest.approx(SMITH * (0.7 - 0.5) * 0.5)
    assert income(s, "s", "b") == pytest.approx(SMITH * 0.7 * 0.5)
    later = settle_epoch(pool, [Break("a", "b", 1.0, 14)])
    assert later.smiths["s"] == pytest.approx(0.7 / 1.7) and later.breakers == {BURN: 1.0}


def test_a_break_changes_nobody_elses_income_while_it_is_paid():
    pool = [ep("a", "x", 0.5), ep("b", "y", 0.3), ep("c", "z", 0.2)]
    before, after = settle_epoch(pool), settle_epoch(pool, [Break("a", "b", 0.4, 3)])
    assert after.smiths["y"] == pytest.approx(before.smiths["y"])
    assert after.smiths["z"] == pytest.approx(before.smiths["z"])
    assert after.breakers["b"] * BREAKER == pytest.approx(0.4 * before.smiths["x"] * SMITH)


def test_first_break_wins_and_shares_always_sum_to_one():
    pool = [ep("a", "x"), ep("b", "y")]
    breaks = [Break("a", "late", 1.0, 0, (9, 0, "")), Break("a", "early", 0.2, 0, (3, 0, ""))]
    assert set(settle_epoch(pool, breaks).breakers) == {"early", BURN}
    everything = settle_epoch(pool, [Break("a", "b1", 1, 0), Break("b", "b2", 1, 0)])
    assert BURN not in everything.breakers and everything.smiths == {BURN: 1.0}
    rng = random.Random(1)
    for _ in range(300):
        eps, mine, breaks = random_world(rng)
        s = settle_epoch(eps + mine, breaks)
        for side in (s.smiths, s.breakers):
            assert math.fsum(side.values()) == pytest.approx(1) and min(side.values()) >= 0
    assert settle_epoch([]).smiths == {BURN: 1.0}


def test_patch_claims_must_be_genuine():
    pool = [ep("a", "x"), ep("steal", "y", block=2, predecessor="a"), ep("ghost", "z", block=3, predecessor="nope")]
    s = settle_epoch(pool, [Break("a", "b", 1.0, 99)])
    assert s.smiths == {BURN: 1.0}
    upgrade = [ep("a", "x", 0.2), ep("v2", "x", 0.9, block=2, predecessor="a")]
    assert settle_epoch(upgrade).ep_shares == {"a": 1.0}  # a patch needs a break
