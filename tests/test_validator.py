"""Validator loop against the mock chain, with A0 to A3 stubbed out."""

import asyncio
import json
import os
import zlib
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from gymforge.assay.a4_novelty import FingerprintInputs, build_fingerprint
from gymforge.assay.config import load_config
from gymforge.assay.full import Assessment
from gymforge.assay.report import AssayReport
from gymforge.assay.types import StageResult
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

    def fake_assess(package, **kw):
        calls.append(kw)
        name = package.manifest.name
        bad = name.startswith("bad")
        stages = [StageResult("A0", True), StageResult("A1", not bad, ["probe:empty"] if bad else [])]
        report = AssayReport(
            "0", "0", "0", name, "0", kw["ep_hash"].hex(), kw["hotkey"], kw["commit_block"], "test", 1, "",
            {}, False, stages, ["A0", "A1"], ["A2", "A3", "A4"], 0.0, "",
            "rejected" if bad else "accepted", ["A1:probe:empty"] if bad else [],
        )
        if bad:
            return Assessment(report)
        fp = build_fingerprint(package, FingerprintInputs(kw["ep_hash"].hex(), kw["commit_block"], ["p"]))
        # Packages with different names have nothing in common.
        tag = zlib.crc32(name.encode())
        return Assessment(report, replace(fp, minhash=tuple(tag + i for i in range(256)), centroid={tag: 1.0}))

    monkeypatch.setattr(v, "assess", fake_assess)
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
        assert (await val.step())[0] == {2: 1.0}
        assert val.records[bad].reasons == ["A1:probe:empty"]
        await val.step()
        assert len(net.calls) == 2
        assert (await net.chain.weights(0))[1] == {2: 1.0}
        assert (await net.chain.weights(1))[1] == {0: 1.0}  # no breaks: burned
        # A restarted validator resumes from disk without re-assaying.
        assert (await net.validator().step())[0] == {2: 1.0}
        assert len(net.calls) == 2

    asyncio.run(go())


def test_copy_loses_to_earlier_commit_even_if_seen_first(net):
    async def go():
        original = net.make("good")
        first = await net.submit("a", original)
        copy = await net.submit("b", original)
        val = net.validator()
        assert (await val.step())[0] == {2: 1.0}
        assert val.records[copy].reasons == [f"duplicate_of:{first[:16]}"]

    asyncio.run(go())


def test_hash_mismatch_and_malformed_tar(net):
    async def go():
        swapped = await net.submit("a", net.make("good"), tar=canonical_tar(net.make("good", "y = 22\n")))
        junk = await net.submit("b", net.make("good-two"), tar=b"not a tar")
        val = net.validator()
        assert (await val.step())[0] == {0: 1.0}  # nothing to reward: burn via owner uid
        assert val.records[swapped].status == "pending"  # maybe only a hiccup of the host
        for _ in range(v.MAX_FETCH_ATTEMPTS):
            await val.step()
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
        assert (await val.step())[0] == {2: 1.0}

        h2 = await net.submit("b", net.make("good-two"), url="https://x/never")
        net.files.pop("https://x/never")
        for _ in range(v.MAX_FETCH_ATTEMPTS):
            await val.step()
        assert val.records[h2].reasons == ["fetch:http_404"]

    asyncio.run(go())


@pytest.mark.parametrize("who", ["smith", "breaker"])
def test_a_hostile_url_cannot_stop_the_weights(net, who):
    """With ``https://host/\\x01`` one submission used to end every step before the weights."""
    async def go():
        good, wallet, url = net.make("good"), mock_wallet("c"), "https://203.0.113.9/\x01"
        await net.submit("a", good)
        if who == "smith":
            bad = await net.submit("b", net.make("trap"), url=url)
        else:
            bad = "ab" * 32
            at = await net.chain.commit_hash(wallet, bad, mechid=1)
            await net.chain.publish(wallet, Reveal(bad, at, url), mechid=1)
        val = net.validator(fetch=lambda u: net.files[u] if u != url else v.fetch_package(u))
        for _ in range(v.MAX_FETCH_ATTEMPTS):
            assert (await val.step())[0] == {2: 1.0}
        rec = (val.records if who == "smith" else val.breaks)[bad]
        assert (rec.status, rec.reasons) == ("rejected", ["fetch:bad_url"])

    asyncio.run(go())


def test_an_unforeseen_error_costs_one_submission_not_the_step(net, monkeypatch):
    async def go():
        await net.submit("a", net.make("good"))
        odd = await net.submit("b", net.make("odd"))
        admit = v.Validator.admit

        def fragile(self, sub):
            if sub.ep_hash == odd:
                raise KeyError("nobody foresaw this")
            return admit(self, sub)

        monkeypatch.setattr(v.Validator, "admit", fragile)
        val = net.validator()
        assert (await val.step())[0] == {2: 1.0}
        monkeypatch.undo()

    asyncio.run(go())


def test_beacon_outage_defers_instead_of_rejecting(net):
    async def go():
        def down(rnd):
            raise v.drand.DrandUnavailable("x")

        h = await net.submit("a", net.make("good"))
        val = net.validator(beacon=down)
        await val.step()
        assert val.records[h].status == "pending"
        assert (await net.validator().step())[0] == {2: 1.0}

    asyncio.run(go())


def test_sandbox_outage_defers_one_ep_and_still_pays_the_others(net, monkeypatch):
    async def go():
        stalled = await net.submit("a", net.make("stalled"))
        await net.submit("b", net.make("good"))
        working = v.assess

        def flaky(package, **kw):
            if package.manifest.name == "stalled":
                raise v.SandboxError("docker timed out")
            return working(package, **kw)

        monkeypatch.setattr(v, "assess", flaky)
        val = net.validator()
        assert (await val.step())[0] == {3: 1.0}
        assert val.records[stalled].status == "pending"
        monkeypatch.setattr(v, "assess", working)
        assert (await val.step())[0] == pytest.approx({2: 0.5, 3: 0.5}, abs=1e-4)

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
        assert (await net.validator().step())[0] == {2: 1.0}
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


def test_smith_miner_survives_a_commit_price_above_its_limit(tmp_path, monkeypatch):
    from gymforge.chain.client import CommitTooExpensive
    from gymforge.neurons import smith_miner

    calls = []

    async def submit(chain, wallet, ep_dir, publisher):
        calls.append(ep_dir.name)
        if len(calls) == 1:
            raise CommitTooExpensive("commit costs more than 0.25 TAO right now")

    class Stop(Exception):
        pass

    async def sleep(seconds):
        if len(calls) == 2:
            raise Stop

    monkeypatch.setattr(smith_miner, "submit", submit)
    monkeypatch.setattr(smith_miner.asyncio, "sleep", sleep)
    envs = Path(__file__).resolve().parents[1] / "envs"
    done = set()
    with pytest.raises(Stop):
        asyncio.run(smith_miner.watch(MockChain(), mock_wallet("s"), envs, None, done, 1))
    assert calls[0] == calls[1] and len(done) == 1  # the same package again, not the next one


def test_a_restarted_smith_does_not_pay_twice(net, tmp_path, monkeypatch):
    from gymforge.neurons import smith_miner

    class Stop(Exception):
        pass

    async def sleep(seconds):
        raise Stop

    monkeypatch.setattr(smith_miner.asyncio, "sleep", sleep)
    envs = tmp_path / "envs"
    envs.mkdir()
    for name in ("one", "two"):
        net.make(name).files  # writes the folder
        (tmp_path / f"{name}-6").rename(envs / name)
    publisher = smith_miner.DirPublisher(tmp_path / "public", "https://x")

    journal = tmp_path / "journal"

    def run():
        with pytest.raises(Stop):
            asyncio.run(smith_miner.watch(net.chain, mock_wallet("a"), envs, publisher, set(), 60, journal))
        return len(net.chain._history[("mock-a", 0, 1)])

    def later():
        os.utime(journal, (0, 0))
        return run()

    # Restarted at once it waits: validators may not have read the first reveal yet.
    assert [run(), run(), later(), later()] == [1, 1, 2, 2]


def test_a_restart_in_the_middle_of_a_step_keeps_its_verdicts(net, monkeypatch):
    async def go():
        await net.submit("a", net.make("one"))
        await net.submit("b", net.make("two"))
        val = net.validator()

        def no_connection():
            raise ConnectionError("could not connect to any endpoint")

        monkeypatch.setattr(val, "rank", no_connection)  # both are assessed, then the step dies
        with pytest.raises(ConnectionError):
            await val.step()
        again = net.validator()
        assert len(net.calls) == 2 and all(r.sound for r in again.records.values())
        await again.step()
        assert len(net.calls) == 2 and {r.status for r in again.records.values()} == {"accepted"}

    asyncio.run(go())


def test_a_smith_without_connection_does_not_stop_the_others(net, tmp_path, monkeypatch):
    from gymforge.neurons import smith_miner

    sent, submit = [], smith_miner.submit

    async def flaky(chain, wallet, ep_dir, publisher):
        if ep_dir.parent.name == "smith1" and "smith1" not in sent:
            sent.append("smith1")
            raise ConnectionError("no response during the WebSocket handshake")
        return await submit(chain, wallet, ep_dir, publisher)

    monkeypatch.setattr(smith_miner, "submit", flaky)
    miners = {}
    for name, wallet in (("smith1", "a"), ("smith2", "b")):
        net.make("good")
        (tmp_path / "fleet" / name).mkdir(parents=True)
        (tmp_path / "good-6").rename(tmp_path / "fleet" / name / "good")
        miners[tmp_path / "fleet" / name] = mock_wallet(wallet)
    publisher = smith_miner.DirPublisher(tmp_path / "public", "https://x")

    async def go():
        task = asyncio.create_task(smith_miner.watch_many(net.chain, miners, publisher, 0.01, ".done-{name}", 0))
        await asyncio.sleep(0.5)
        assert not task.done()
        task.cancel()

    asyncio.run(go())
    assert all((envs / f".done-{envs.name}").exists() for envs in miners)  # smith1 on its second try


def test_a_late_reveal_is_worth_nothing(net):
    """Whoever could wait would look at the tasks first, and reveal only what passes."""
    async def go():
        package = net.make("good")
        h = package_hash(package, "mock-a").hex()
        block = await net.chain.commit_hash(mock_wallet("a"), h)
        net.chain._block += 51
        net.files["https://x/late"] = canonical_tar(package)
        await net.chain.publish(mock_wallet("a"), Reveal(h, block, "https://x/late"))
        val = net.validator()
        assert (await val.step())[0] == {0: 1.0}
        assert val.records[h].reasons == [v.LATE] and not net.calls

    asyncio.run(go())


def test_a_package_may_move_after_the_deadline(net):
    async def go():
        package = net.make("good")
        h = await net.submit("a", package, url="https://x/old")
        block = net.chain._block - 1
        net.chain._block += 500
        net.files["https://x/new"] = net.files.pop("https://x/old")
        await net.chain.publish(mock_wallet("a"), Reveal(h, block, "https://x/new"))
        assert (await net.validator().step())[0] == {2: 1.0}

    asyncio.run(go())


def test_a_step_that_runs_out_of_time_still_sets_weights(net, monkeypatch):
    async def go():
        for who, name in (("a", "one"), ("b", "two"), ("c", "three")):
            await net.submit(who, net.make(name))
        clock = [0.0]
        monkeypatch.setattr(v.time, "monotonic", lambda: clock[0])
        working = v.assess

        def slow(package, **kw):
            clock[0] += 400
            return working(package, **kw)

        monkeypatch.setattr(v, "assess", slow)
        val = net.validator(step_s=600, concurrency=1)
        assert (await val.step())[0] == pytest.approx({2: 0.5, 3: 0.5}, abs=1e-4)
        assert val.backlog == 1 and val.weight_log
        await val.step()
        assert val.backlog == 0 and len(net.calls) == 3

    asyncio.run(go())


def test_weights_are_not_sent_more_often_than_asked(net):
    async def go():
        await net.submit("a", net.make("good"))
        val = net.validator(weights_every=100)
        await val.step()
        await val.step()
        assert len(val.weight_log) == 2  # one per mechanism
        net.chain._block += 100
        await val.step()
        assert len(val.weight_log) == 4

    asyncio.run(go())


def test_weights_are_sent_once_per_epoch_near_its_end(net):
    """Two commits in one epoch can be opened in the wrong order, and then the older weights count."""
    async def go():
        await net.submit("a", net.make("good"))
        net.chain.epoch_blocks = 360
        val = net.validator(weights_every=100)
        sent = []
        for block in range(3600, 3600 + 3 * 360, 25):
            net.chain._block = block
            before = len(val.weight_log)
            await val.step()
            if len(val.weight_log) > before:
                sent.append(block)
        assert [b // 360 for b in sent] == [10, 11, 12]
        assert all(10 <= 360 - b % 360 <= 120 for b in sent)

    asyncio.run(go())


def test_a_failed_reveal_is_tried_again(net, monkeypatch, tmp_path):
    from gymforge.neurons import smith_miner

    monkeypatch.setattr(smith_miner, "RETRY_S", 0)
    publish, fails = net.chain.publish, [1, 1]

    async def flaky(*args):
        if fails:
            fails.pop()
            raise RuntimeError("rpc")
        return await publish(*args)

    monkeypatch.setattr(net.chain, "publish", flaky)
    net.make("good")
    publisher = smith_miner.DirPublisher(tmp_path / "public", "https://x")
    asyncio.run(smith_miner.submit(net.chain, mock_wallet("a"), tmp_path / "good-6", publisher))
    assert len(asyncio.run(net.chain.submissions())) == 1


def test_several_smiths_in_one_process_keep_their_own_journals(net, monkeypatch, tmp_path):
    from gymforge.neurons import smith_miner

    net.make("good")
    for name in ("smith1", "smith2"):
        (tmp_path / "fleet" / name).mkdir(parents=True)
    (tmp_path / "good-6").rename(tmp_path / "fleet/smith1/good")
    net.make("good")
    (tmp_path / "good-6").rename(tmp_path / "fleet/smith2/good")

    miners = {tmp_path / "fleet" / n: mock_wallet(w) for n, w in (("smith1", "a"), ("smith2", "b"))}
    publisher = smith_miner.DirPublisher(tmp_path / "public", "https://x")

    async def run():
        task = asyncio.create_task(smith_miner.watch_many(net.chain, miners, publisher, 0.01, ".done-{name}", 0))
        await asyncio.sleep(0.5)
        task.cancel()

    asyncio.run(run())
    done = [(tmp_path / "fleet" / n / f".done-{n}").read_text().split() for n in ("smith1", "smith2")]
    assert [len(d) for d in done] == [1, 1] and done[0] != done[1]


def test_no_commit_without_the_money_for_the_reveal():
    from types import SimpleNamespace as NS

    from gymforge.chain.client import ChainFailure, SubtensorChain

    async def value(x):
        return x

    def chain(held):
        c = SubtensorChain("test", 7)
        c._bt = NS(SetChannelCommitment=lambda **kw: kw)
        c._client = NS(plan=lambda *a: value(NS(fee=NS(tao=0.0144))),
                       identity=NS(commit_burn=lambda **kw: value({"burn": NS(tao=0.01)})),
                       balances=NS(get=lambda a: value(NS(tao=held))))
        return c

    wallet = NS(coldkeypub=NS(ss58_address="x"))
    asyncio.run(chain(0.0422)._can_reveal_too(wallet, 0, "h"))
    with pytest.raises(ChainFailure, match="reveal need"):
        asyncio.run(chain(0.0359)._can_reveal_too(wallet, 0, "h"))  # what our miners had
