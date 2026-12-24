"""Validator loop against the mock chain, with the Assay stubbed out."""

import asyncio
import json
from types import SimpleNamespace

import pytest

from gymforge.chain.commitments import Reveal
from gymforge.chain.mock import MockChain, mock_wallet
from gymforge.ep.loader import canonical_tar, load_dir, package_hash
from gymforge.neurons import validator as v
from gymforge.neurons.fetch import FetchError

TOML = """name = "{name}"
version = "0.1.0"
skill_tags = ["t"]
answer_mode = "unique"
levels = 6
license = "MIT"
description = "d"
"""


@pytest.fixture
def net(tmp_path, monkeypatch):
    calls = []

    def fake_assay(package, **kw):
        calls.append(kw)
        bad = package.manifest.name.startswith("bad")
        return SimpleNamespace(
            verdict="rejected" if bad else "accepted",
            reasons=["A1:probe:empty"] if bad else [],
            q=0.0 if bad else 0.5,
            to_json=lambda: "{}",
        )

    monkeypatch.setattr(v, "assay", fake_assay)
    chain, files = MockChain(), {}
    wallets = {n: mock_wallet(n) for n in ("owner", "val", "a", "b", "c")}

    async def register():
        for w in wallets.values():
            await chain.ensure_registered(w)

    asyncio.run(register())

    def make(name, body="x = 1\n"):
        d = tmp_path / f"{name}-{len(body)}"
        d.mkdir(exist_ok=True)
        (d / "gymforge.toml").write_text(TOML.format(name=name))
        (d / "env.py").write_text(body)
        return load_dir(d)

    async def submit(who, package, url=None, tar=None):
        h = package_hash(package, wallets[who].hotkey.ss58_address).hex()
        url = url or f"https://x/{h}"
        files[url] = tar if tar is not None else canonical_tar(package)
        await chain.publish(wallets[who], Reveal(h, await chain.commit_hash(wallets[who], h), url))
        return h

    def fetch(url):
        if url not in files:
            raise FetchError("http_404")
        return files[url]

    def validator(**kw):
        opts = {"fetch": fetch, "beacon": lambda rnd: b"sig%d" % rnd, **kw}
        return v.Validator(chain, wallets["val"], runner=None, state_dir=tmp_path / "state", **opts)

    return SimpleNamespace(
        chain=chain, files=files, make=make, submit=submit, validator=validator, calls=calls
    )


def test_only_accepted_eps_get_weight_and_are_assayed_once(net):
    async def go():
        await net.submit("a", net.make("good"))
        bad = await net.submit("b", net.make("bad-one"))
        val = net.validator()
        assert await val.step() == {2: 0.5}
        assert val.records[bad].reasons == ["A1:probe:empty"]
        await val.step()
        assert len(net.calls) == 2
        assert (await net.chain.weights(0))[1] == {2: 1.0}
        # A restarted validator resumes from disk without re-assaying.
        assert await net.validator().step() == {2: 0.5}
        assert len(net.calls) == 2

    asyncio.run(go())


def test_copy_loses_to_earlier_commit_even_if_seen_first(net):
    async def go():
        original = net.make("good")
        first = await net.submit("a", original)
        copy = await net.submit("b", original)
        val = net.validator()
        assert await val.step() == {2: 0.5}
        assert val.records[copy].reasons == [f"duplicate_of:{first[:16]}"]

    asyncio.run(go())


def test_hash_mismatch_and_malformed_tar(net):
    async def go():
        swapped = await net.submit("a", net.make("good"), tar=canonical_tar(net.make("good", "y = 22\n")))
        junk = await net.submit("b", net.make("good-two"), tar=b"not a tar")
        val = net.validator()
        assert await val.step() == {0: 1.0}  # nothing to reward: burn via owner uid
        assert val.records[swapped].reasons == ["hash_mismatch"]
        assert val.records[junk].reasons[0].startswith("package:")
        assert not net.calls

    asyncio.run(go())


def test_unreachable_package_is_retried_then_rejected(net):
    async def go():
        h = await net.submit("a", net.make("good"), url="https://x/gone")
        body = net.files.pop("https://x/gone")
        val = net.validator()
        await val.step()
        assert val.records[h].status == "pending"
        net.files["https://x/gone"] = body
        assert await val.step() == {2: 0.5}

        h2 = await net.submit("b", net.make("good-two"), url="https://x/never")
        net.files.pop("https://x/never")
        for _ in range(v.MAX_FETCH_ATTEMPTS):
            await val.step()
        assert val.records[h2].reasons == ["fetch:http_404"]

    asyncio.run(go())


def test_beacon_outage_defers_instead_of_rejecting(net):
    async def go():
        def down(rnd):
            raise v.drand.DrandUnavailable("x")

        h = await net.submit("a", net.make("good"))
        val = net.validator(beacon=down)
        await val.step()
        assert val.records[h].status == "pending"
        assert await net.validator().step() == {2: 0.5}

    asyncio.run(go())


def test_sandbox_outage_defers_one_ep_and_still_pays_the_others(net, monkeypatch):
    async def go():
        stalled = await net.submit("a", net.make("stalled"))
        await net.submit("b", net.make("good"))
        working = v.assay

        def flaky(package, **kw):
            if package.manifest.name == "stalled":
                raise v.SandboxError("docker timed out")
            return working(package, **kw)

        monkeypatch.setattr(v, "assay", flaky)
        val = net.validator()
        assert await val.step() == {3: 0.5}
        assert val.records[stalled].status == "pending"
        monkeypatch.setattr(v, "assay", working)
        assert await val.step() == {2: 0.5, 3: 0.5}

    asyncio.run(go())


def test_assays_survive_a_failed_weight_call(net, monkeypatch):
    async def go():
        await net.submit("a", net.make("good"))

        async def refuse(*args):
            raise RuntimeError("no permit")

        with monkeypatch.context() as m:
            m.setattr(net.chain, "set_weights", refuse)
            with pytest.raises(RuntimeError):
                await net.validator().step()
        assert await net.validator().step() == {2: 0.5}
        assert len(net.calls) == 1  # not assayed again after the restart

    asyncio.run(go())


def test_state_file_is_public_json_bound_to_netuid(net, tmp_path):
    async def go():
        await net.submit("a", net.make("good"))
        await net.validator().step()

    asyncio.run(go())
    state = json.loads((tmp_path / "state" / "validator_state.json").read_text())
    assert state["config_digest"] and state["eps"][0]["status"] == "accepted"
    with pytest.raises(RuntimeError):
        v.Validator(MockChain(netuid=9), mock_wallet("val"), None, tmp_path / "state")
