import hashlib

import pytest

from gymforge.chain import seeds as s

# quicknet round 1000, as published by api.drand.sh
SIG_1000 = bytes.fromhex(
    "b44679b9a59af2ec876b1a6b1ad52ea9b1615fc3982b19576350f93447cb1125"
    "e342b73a8dd2bacbe47e4b6b63ed5e39"
)
RANDOMNESS_1000 = "fe290beca10872ef2fb164d2aa4442de4566183ec51c56ff3cd603d930e54fdd"


def test_fixed_vector_is_a_real_beacon():
    assert hashlib.sha256(SIG_1000).hexdigest() == RANDOMNESS_1000


def test_round_is_strictly_after_commit_plus_delay():
    for t in range(1_790_000_000, 1_790_000_010):
        r = s.evaluation_round(t, 60)
        assert s.round_time(r) > t + 60 >= s.round_time(r - 1)


def test_seed_derivation_fixed_vector():
    h = hashlib.sha256(b"ep").digest()
    got = s.derive_seeds(SIG_1000, h, 3)
    want = [
        int.from_bytes(hashlib.sha256(SIG_1000 + h + bytes(7) + bytes([i])).digest()[:8], "big")
        for i in range(3)
    ]
    assert got == want and len(set(got)) == 3
    assert s.derive_seeds(SIG_1000, h, 2, start=1) == got[1:]


def test_hash_must_be_raw_bytes():
    with pytest.raises(ValueError):
        s.derive_seeds(SIG_1000, b"abc", 1)
