"""Reference Smith agent: a language model writes an EP, the Assay marks it, repeat.

    skill brief -> model writes gymforge.toml + env.py -> A0 and A1 in the sandbox
                -> a second reader solves sample tasks from the prompt alone
                -> failures go back to the model, or the package is saved

Only packages that pass are written to ``out``, the directory that ``gymforge smith``
submits from, so nothing is committed on chain before it has survived the same gates
that validators apply. Generated code only ever runs inside the sandbox.

What it can't tell: whether the EP is novel against the current pool (A4), or how hard
it is for the validators' models (A2).

The endpoint is any OpenAI-compatible one: GF_SMITH_BASE_URL, GF_SMITH_API_KEY and
GF_SMITH_MODEL.
"""

from __future__ import annotations

import logging
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

import httpx
import yaml

from gymforge.assay.a2_learnability import extract_answer
from gymforge.assay.a3_consensus import normalize_answer
from gymforge.assay.full import assay_at_home
from gymforge.ep.loader import load_dir, package_hash
from gymforge.ep.spec import EPError, Package, generate_op, solve_op
from gymforge.ep.static_check import LIBRARIES
from gymforge.sandbox.base import Runner

log = logging.getLogger("gymforge.agent")

SPECS = Path(__file__).parent / "skill_specs"
CHECK_TASKS = 4  # easy tasks shown to a second reader; at least one must agree
RETRY_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


class AgentError(RuntimeError):
    pass


class BudgetSpent(AgentError):
    pass


@dataclass(frozen=True)
class SkillSpec:
    name: str
    tags: list[str]
    brief: str
    harder: str
    answer: str

    @classmethod
    def load(cls, path: Path) -> "SkillSpec":
        return cls(**yaml.safe_load(path.read_text(encoding="utf-8")))


class ChatModel:
    """The smallest possible client for /chat/completions.

    With ``max_usd`` no request is sent that could push the spending past it, even if the
    reply is as long as it may be. ``price`` is USD per million tokens, (input, output).
    """

    def __init__(self, model: str, base_url: str, api_key: str, *, max_tokens: int = 32_000,
                 price: tuple[float, float] | None = None, max_usd: float | None = None,
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep):
        if max_usd is not None and price is None:
            raise AgentError("a spending limit needs the model's price")
        self.model, self.max_tokens, self._sleep = model, max_tokens, sleep
        self.price, self.max_usd, self.spent = price, max_usd, 0.0
        self._http = httpx.Client(base_url=base_url.rstrip("/") + "/", timeout=900, transport=transport,
                                  headers={"Authorization": f"Bearer {api_key}"})

    @classmethod
    def from_env(cls, max_usd: float | None = None) -> "ChatModel":
        values = [os.environ.get(f"GF_SMITH_{k}", "") for k in ("MODEL", "BASE_URL", "API_KEY")]
        if not all(values):
            raise AgentError("set GF_SMITH_MODEL, GF_SMITH_BASE_URL and GF_SMITH_API_KEY")
        price = None
        if raw := os.environ.get("GF_SMITH_PRICE", ""):
            try:
                into, out = map(float, raw.split(","))
                price = into, out
            except ValueError as exc:
                raise AgentError("GF_SMITH_PRICE must be two numbers: USD per million input,output tokens") from exc
        return cls(*values, price=price, max_usd=max_usd)

    def _cost(self, tokens_in: float, tokens_out: float) -> float:
        return 0.0 if self.price is None else (tokens_in * self.price[0] + tokens_out * self.price[1]) / 1e6

    def ask(self, system: str, user: str, attempts: int = 4) -> str:
        body = {"model": self.model, "max_tokens": self.max_tokens,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        error = ""
        worst = self._cost(len((system + user).encode()), self.max_tokens)  # a token is at least a byte
        for attempt in range(attempts):
            if self.max_usd is not None and self.spent + worst > self.max_usd:
                raise BudgetSpent(f"${self.spent:.2f} spent; another call could pass the limit of ${self.max_usd:g}")
            self.spent += worst  # until we know better: a reply that is lost is billed too
            try:
                resp = self._http.post("chat/completions", json=body)
                if resp.status_code != 200:
                    self.spent -= worst
                else:
                    usage = resp.json().get("usage") or {}
                    if "completion_tokens" in usage:
                        self.spent += self._cost(usage.get("prompt_tokens", 0), usage["completion_tokens"]) - worst
                    return resp.json()["choices"][0]["message"]["content"] or ""
                error = f"HTTP {resp.status_code}"  # never the body: endpoints may echo credentials
                if resp.status_code not in RETRY_STATUS:
                    break
            except httpx.HTTPError as exc:
                error = type(exc).__name__
            except (ValueError, KeyError, IndexError, TypeError):
                error = "malformed response"
            if attempt + 1 < attempts:
                self._sleep(2.0**attempt)
        raise AgentError(f"{self.model}: {error}")


RULES = f"""You write Environment Packages for Gymforge: small, self-contained generators of tasks whose answers a program can check. They are used to train language models, so a checker that can be fooled is worthless.

A package is two files.

gymforge.toml has exactly these keys: name (lower case, digits, hyphens), version ("0.1.0"), skill_tags (list), answer_mode ("unique": exactly one right answer), levels (8), license ("Apache-2.0"), description (one line).

env.py defines exactly these functions, plus private helpers:
  generate(seed: int, level: int) -> dict      {{"prompt": str, "meta": dict}}, under 1 s
  solve(task: dict) -> str                     the reference answer, under 10 s
  verify(task: dict, response: str) -> float   1.0 or 0.0, under 2 s

Rules
- Python 3.12, standard library plus {", ".join(sorted(LIBRARIES))}. No file, network, process or introspection modules, no eval/exec/compile/open/getattr, no names with double underscores.
- Deterministic: all randomness comes from random.Random(f"<name>:{{seed}}:{{level}}"). Never iterate over a set of strings, never read the clock.
- meta survives a round trip through JSON. solve and verify use only the task, never global state.
- meta holds the data of the prompt as the prompt shows it: no seed, no answer, nothing encoded, every number in one piece.
- The prompt alone determines the answer. Spell every rule out. It asks for a final line "Answer: <...>".
- Level 0 is easy for a small model, level 7 defeats the best one, and difficulty rises at every level.
- Answers vary: hardly ever the same answer for two seeds, never yes/no, never a one-digit number.
- solve must be right. Prefer a simple exact algorithm to a clever one.
- verify reads the last "Answer:" line, or the whole reply if there is none, strips spaces, asterisks and backticks, and compares strictly. It returns 0.0 for lists of guesses, extra text, empty or enormous replies, and never raises."""

FORMAT = "Reply with the two complete files, each in its own fenced block: first ```toml, then ```python."
READER = "Solve the task. Work carefully, then finish with one line: Answer: <your answer>"


@dataclass
class Draft:
    """One attempt. ``problems`` is empty exactly when the package passed."""

    package: Package | None = None
    toml: str = ""
    code: str = ""
    problems: list[str] = field(default_factory=list)


def parse(reply: str) -> tuple[str, str]:
    blocks = {}
    for language, text in re.findall(r"^```(toml|python)[^\n]*\n(.*?)^```", reply, re.S | re.M):
        blocks[language] = text  # the last one, if the model corrected itself
    if set(blocks) != {"toml", "python"}:
        raise EPError("reply_format", FORMAT)
    return blocks["toml"], blocks["python"]


def _explain(report: Any) -> list[str]:
    """Assay findings in words a model can act on."""
    out = []
    for stage in report.stages:
        if "novelty:hidden_data" in stage.reasons:
            out.append("meta must hold the data of the prompt as the prompt shows it: nothing hidden, every number in one piece")
        out += [f"{stage.stage} failed: {code}" for code in stage.reasons]
        out += [f"{code}: {str(detail)[:300]}" for code, detail in stage.data.get("errors", {}).items()]
        if top := stage.data.get("top_offender"):
            ex = top["example"]
            out.append(f"verify() gave {ex['score']} to the junk reply {ex['response'][:120]!r} "
                       f"(probe {top['probe']}, seed {ex['seed']}, level {ex['level']})")
    return out


def second_reader(package: Package, runner: Runner, model: ChatModel) -> list[str]:
    """Solve easy tasks without seeing the code. No agreement at all means that the
    prompt is unclear or solve() is wrong."""
    made = runner.run(package, [generate_op(secrets.randbits(64), 0) for _ in range(CHECK_TASKS)])
    tasks = [r.value for r in made if r.ok]
    references = runner.run(package, [solve_op(t) for t in tasks])
    misses = []
    for task, reference in zip(tasks, references):
        reply = extract_answer(model.ask(READER, task["prompt"]))
        if reference.ok and normalize_answer(reply) == normalize_answer(extract_answer(reference.value)):
            return []
        misses.append(f"for the prompt {task['prompt'][:600]!r} solve() says {reference.value!r}, "
                      f"but a careful reader says {reply[:120]!r}")
    return ["Nobody could reproduce solve() at level 0; the prompt is ambiguous or solve() is wrong.", *misses[:2]]


def mark(reply: str, runner: Runner, cfg: Mapping[str, Any], reader: ChatModel | None) -> Draft:
    draft = Draft()
    with tempfile.TemporaryDirectory(prefix="gymforge-draft-") as tmp:
        try:
            draft.toml, draft.code = parse(reply)
            (Path(tmp) / "gymforge.toml").write_text(draft.toml, encoding="utf-8", newline="\n")
            (Path(tmp) / "env.py").write_text(draft.code, encoding="utf-8", newline="\n")
            package = load_dir(tmp)
        except EPError as exc:
            draft.problems = [str(exc)]
            return draft
    # Fresh random seeds each time, so a package can't be tuned to the ones it was marked on.
    signature = secrets.token_bytes(48)
    report = assay_at_home(package, runner=runner, cfg=cfg, signature=signature, ep_hash=package_hash(package, "draft"),
                           drand_round=1, hotkey="draft", commit_block=0, beacon="local random seeds")
    draft.problems = [] if report.accepted else _explain(report)
    if not draft.problems and reader:
        draft.problems = second_reader(package, runner, reader)
    if not draft.problems:
        draft.package = package
    return draft


def forge(
    spec: SkillSpec, *, author: ChatModel, runner: Runner, cfg: Mapping[str, Any], out: Path,
    example: Path | None = None, reader: ChatModel | None = None, attempts: int = 4,
) -> Path:
    """Write one EP for ``spec`` into ``out/<name>``. Raises AgentError if every attempt fails."""
    task = (f"Write a package.\nName: {spec.name}\nTags: {', '.join(spec.tags)}\nTask: {spec.brief.strip()}\n"
            f"Harder levels: {spec.harder}\nAnswer format: {spec.answer}\n")
    if example:
        task += ("\nHere is an accepted package on another skill, for its style only:\n"
                 f"```toml\n{(example / 'gymforge.toml').read_text(encoding='utf-8')}```\n"
                 f"```python\n{(example / 'env.py').read_text(encoding='utf-8')}```\n")
    prompt = f"{task}\n{FORMAT}"
    draft = Draft()
    for attempt in range(1, attempts + 1):
        draft = mark(author.ask(RULES, prompt), runner, cfg, reader)
        if draft.package:
            target = out / draft.package.manifest.name
            if target.exists():
                raise AgentError(f"{target} already exists")
            target.mkdir(parents=True)
            (target / "gymforge.toml").write_text(draft.toml, encoding="utf-8", newline="\n")
            (target / "env.py").write_text(draft.code, encoding="utf-8", newline="\n")
            log.info("%s: passed on attempt %s, saved to %s", spec.name, attempt, target)
            return target
        log.info("%s: attempt %s failed: %s", spec.name, attempt, "; ".join(draft.problems)[:300])
        previous = f"```toml\n{draft.toml}```\n```python\n{draft.code}```\n" if draft.code else ""
        prompt = (f"{task}\nYour previous version was rejected:\n{previous}\nProblems:\n"
                  + "\n".join(f"- {p}" for p in draft.problems)
                  + f"\n\nFix the cause of each problem, not just the example. {FORMAT}")
    raise AgentError(f"{spec.name}: no attempt passed; last problems: {'; '.join(draft.problems)[:500]}")
