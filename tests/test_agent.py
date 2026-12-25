"""The reference Smith agent against a scripted model. No network, no real model."""

import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).parent))
from helpers_assay import FakeRunner  # noqa: E402
from prompt_solvers import answer  # noqa: E402

from gymforge.agents.reference_smith import (
    READER, RULES, SPECS, AgentError, ChatModel, SkillSpec, forge, parse,
)
from gymforge.assay.config import load_config
from gymforge.ep.loader import load_dir
from gymforge.ep.spec import EPError

ROOT = Path(__file__).resolve().parents[1]
SPEC = SkillSpec("modular-arithmetic", ["number-theory"], "Reduce a sum modulo m.", "longer", "an integer")


def package(path):
    return "".join(f"```{lang}\n{(ROOT / path / name).read_text(encoding='utf-8')}```\n"
                   for lang, name in (("toml", "gymforge.toml"), ("python", "env.py")))


class Endpoint:
    """Plays the author from a script and the second reader from prompt-only solvers."""

    def __init__(self, *replies, reader=lambda prompt: f"Answer: {answer(prompt, 0)}"):
        self.replies, self.reader, self.asked = list(replies), reader, []

    def __call__(self, request):
        assert request.headers["authorization"] == "Bearer secret"
        system, user = (m["content"] for m in json.loads(request.content)["messages"])
        if system == READER:
            text = self.reader(user)
        else:
            assert system == RULES
            self.asked.append(user)
            text = self.replies.pop(0)
        if isinstance(text, int):
            return httpx.Response(text, text="Bearer secret")
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    def model(self):
        return ChatModel("m", "https://llm.test/v1", "secret", transport=httpx.MockTransport(self), sleep=lambda s: None)


def write(endpoint, out, **kw):
    model = endpoint.model()
    opts = dict(author=model, reader=model, runner=FakeRunner(), cfg=load_config(), out=out) | kw
    return forge(SPEC, **opts)


def test_a_good_draft_is_saved_unchanged(tmp_path):
    where = write(Endpoint(package("envs/modular-arithmetic")), tmp_path)
    assert load_dir(where).files == load_dir(ROOT / "envs/modular-arithmetic").files


def test_findings_are_fed_back_until_the_package_passes(tmp_path):
    endpoint = Endpoint("Here you go!", package("adversaries/always_true"), 503, package("envs/modular-arithmetic"))
    assert write(endpoint, tmp_path).name == "modular-arithmetic"
    first, second, third, retried = endpoint.asked
    assert "reply_format" in second
    assert "A1 failed" in third and "junk reply" in third and "def verify" in third
    assert retried == third
    assert [p.name for p in tmp_path.iterdir()] == ["modular-arithmetic"]


def test_a_reference_nobody_can_reproduce_is_sent_back(tmp_path):
    endpoint = Endpoint(*[package("adversaries/hash_trapdoor")] * 2, reader=lambda prompt: "Answer: 123456")
    with pytest.raises(AgentError, match="Nobody could reproduce"):
        write(endpoint, tmp_path, attempts=2)
    assert "a careful reader says '123456'" in endpoint.asked[1]
    assert not list(tmp_path.iterdir())


def test_endpoint_errors_never_leak_the_reply(tmp_path):
    with pytest.raises(AgentError) as err:
        write(Endpoint(401), tmp_path)
    assert str(err.value) == "m: HTTP 401"


def test_parse_takes_the_last_block_of_each_kind():
    assert parse("```toml\na\n```\n```python\nb\n```\nFixed:\n```python\nc\n```") == ("a\n", "c\n")
    with pytest.raises(EPError):
        parse("```python\nb\n```")


def test_shipped_briefs_load_and_are_new_skills():
    specs = [SkillSpec.load(p) for p in SPECS.glob("*.yaml")]
    assert len(specs) >= 8 and all(p.stem == SkillSpec.load(p).name for p in SPECS.glob("*.yaml"))
    assert not {s.name for s in specs} & {p.name for p in (ROOT / "envs").iterdir()}


def test_the_spending_limit_holds_before_a_call_is_made():
    from gymforge.agents.reference_smith import BudgetSpent

    calls = []

    def reply(request):
        calls.append(1)
        if len(calls) == 2:
            raise httpx.ReadTimeout("lost")
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}],
                                         "usage": {"prompt_tokens": 10, "completion_tokens": 100}})

    model = ChatModel("m", "https://llm.test/v1", "secret", transport=httpx.MockTransport(reply), sleep=lambda s: None,
                      max_tokens=1000, price=(1.0, 100.0), max_usd=0.25)
    assert model.ask("s", "u") == "hi" and model.spent == pytest.approx(0.01001)
    with pytest.raises(BudgetSpent):  # the lost reply counts in full, and so would the next one
        model.ask("s", "u" * 60_000)
    assert len(calls) == 2 and model.spent <= 0.25
    with pytest.raises(AgentError, match="price"):
        ChatModel("m", "https://llm.test/v1", "secret", max_usd=1.0)
