"""The model panel: an OpenAI-compatible client and a clearly labelled simulation."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, Sequence

import httpx
import yaml

from gymforge.assay.types import TaskSample
from gymforge.panel.cache import TranscriptCache, request_key, transcript_hash

MODELS_PATH = Path(__file__).with_name("models.yaml")
TIERS = ("weak", "mid", "strong")
MIN_STRONG = 2  # A3 needs two strong models to form a consensus
_RETRY_STATUS = {408, 409, 425, 429}


class PanelConfigError(ValueError):
    """The panel is misconfigured. Never the EP's fault."""


class PanelUnavailable(RuntimeError):
    """Some calls got no model answer. Never the EP's fault: retry the assay later.

    ``retryable`` is False if any failure was a permanent 4xx, e.g. a bad key.
    """

    def __init__(self, failed: int, total: int, detail: str, retryable: bool):
        self.failed, self.total, self.retryable = failed, total, retryable
        super().__init__(f"{failed}/{total} panel calls failed: {detail}")


@dataclass(frozen=True)
class ModelSpec:
    id: str
    tier: str
    base_url: str | None = None  # None = the panel's default endpoint
    api_key_env: str | None = None  # for an override endpoint that needs its own key
    usd_per_mtok_in: float | None = None
    usd_per_mtok_out: float | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    provisional: bool = True

    def cost(self, usage: Mapping[str, int]) -> float | None:
        if self.usd_per_mtok_in is None or self.usd_per_mtok_out is None:
            return None
        return (
            usage["prompt_tokens"] * self.usd_per_mtok_in
            + usage["completion_tokens"] * self.usd_per_mtok_out
        ) / 1e6


@dataclass(frozen=True)
class PanelConfig:
    version: str
    system_prompt_version: str
    system_prompt: str
    params: Mapping[str, Any]
    models: tuple[ModelSpec, ...]

    def __post_init__(self):
        ids = [m.id for m in self.models]
        if len(set(ids)) != len(ids):
            raise PanelConfigError("duplicate model id")
        if any(m.tier not in TIERS for m in self.models):
            raise PanelConfigError(f"tier must be one of {TIERS}")
        if sum(m.tier == "strong" for m in self.models) < MIN_STRONG:
            raise PanelConfigError(f"the panel needs at least {MIN_STRONG} strong models")
        if not any(m.tier == "weak" for m in self.models):
            raise PanelConfigError("the panel needs a weak model")

    def request(self, model: ModelSpec, prompt: str) -> dict[str, Any]:
        """Everything that determines a response, and hence the cache key."""
        return {
            "model": model.id,
            "system": self.system_prompt,
            "prompt": prompt,
            "params": {**self.params, **model.params},
        }


def load_panel_config(path: str | Path = MODELS_PATH) -> PanelConfig:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return PanelConfig(
        version=raw["panel_version"],
        system_prompt_version=raw["system_prompt_version"],
        system_prompt=raw["system_prompt"].strip(),
        params=raw["params"],
        models=tuple(ModelSpec(**m) for m in raw["models"]),
    )


@dataclass(frozen=True)
class Completion:
    """``status``: "ok", "truncated" and "refusal" are things the model did;
    "transport_error" means we have no answer and must not judge anyone by it."""

    model: str
    key: str
    status: str
    text: str = ""
    finish_reason: str | None = None
    usage: Mapping[str, int] = field(
        default_factory=lambda: {"prompt_tokens": 0, "completion_tokens": 0}
    )
    error: str = ""
    retryable: bool = True
    cached: bool = False
    simulated: bool = False

    def response(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "text": self.text,
            "finish_reason": self.finish_reason,
            "usage": dict(self.usage),
            "simulated": self.simulated,
        }

    @property
    def hash(self) -> str:
        return transcript_hash(self.key, self.response())


Request = tuple[ModelSpec, str]  # (model, prompt)


class Panel(Protocol):
    simulated: bool
    config: PanelConfig

    def complete_many(
        self,
        requests: Sequence[Request],
        on_result: Callable[[int, Completion], None] | None = None,
    ) -> list[Completion]: ...


def complete_cached(
    panel: Panel, cache: TranscriptCache | None, requests: Sequence[Request]
) -> list[Completion]:
    """Answer from the cache where possible, query the rest once each, store new answers.

    Raises PanelUnavailable if any call produced no model answer. Successful calls
    are already cached by then, so a retry only pays for what is missing.
    """
    if panel.simulated:
        cache = None
    bodies = [panel.config.request(m, p) for m, p in requests]
    keys = [request_key(**b) for b in bodies]
    done: dict[str, Completion] = {}
    todo: dict[str, int] = {}
    for i, key in enumerate(keys):
        if key in done or key in todo:
            continue
        hit = cache.get(key) if cache else None
        if hit is None:
            todo[key] = i
        else:
            done[key] = Completion(model=requests[i][0].id, key=key, cached=True, **hit)
    order = list(todo.values())

    def store(j: int, c: Completion) -> None:
        if cache and c.status != "transport_error":
            cache.put(bodies[order[j]], c.response())

    fresh = panel.complete_many([requests[i] for i in order], on_result=store)
    failed = [c for c in fresh if c.status == "transport_error"]
    if failed:
        raise PanelUnavailable(
            len(failed), len(keys), failed[0].error, all(c.retryable for c in failed)
        )
    done.update({c.key: c for c in fresh})
    return [done[k] for k in keys]


class HttpPanel:
    """Real models over /chat/completions. The API key is only ever put in the
    Authorization header, and only for the default endpoint."""

    simulated = False

    def __init__(
        self,
        config: PanelConfig,
        base_url: str,
        api_key: str = "",
        *,
        concurrency: int = 8,
        max_attempts: int = 5,
        backoff_s: float = 1.0,
        max_backoff_s: float = 30.0,
        timeout_s: float = 180.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.config, self.base_url = config, base_url.rstrip("/")
        self._key = api_key
        self.concurrency, self.max_attempts = concurrency, max_attempts
        self.backoff_s, self.max_backoff_s = backoff_s, max_backoff_s
        self._sleep = sleep
        self._client = httpx.Client(timeout=timeout_s, transport=transport)
        self._lock = threading.Lock()
        self.spend: dict[str, dict[str, float]] = {}

    def __repr__(self) -> str:
        return f"HttpPanel(version={self.config.version!r}, base_url={self.base_url!r})"

    @classmethod
    def from_env(cls, config: PanelConfig | None = None, **kwargs: Any) -> "HttpPanel":
        config = config or load_panel_config()
        base_url = os.environ.get("GF_PANEL_BASE_URL", "")
        api_key = os.environ.get("GF_PANEL_API_KEY", "")
        if any(m.base_url is None for m in config.models) and not (base_url and api_key):
            raise PanelConfigError("set GF_PANEL_BASE_URL and GF_PANEL_API_KEY")
        return cls(config, base_url, api_key, **kwargs)

    def close(self) -> None:
        self._client.close()

    def usage_totals(self) -> dict[str, Any]:
        """Actual spend of this client; cache hits never reach it."""
        with self._lock:
            per_model = {m: dict(v) for m, v in sorted(self.spend.items())}
        return {
            "per_model": per_model,
            "cost_usd": sum(v["cost_usd"] for v in per_model.values()),
            "unpriced_calls": sum(v["unpriced_calls"] for v in per_model.values()),
        }

    def complete_many(self, requests, on_result=None) -> list[Completion]:
        def one(item: tuple[int, Request]) -> Completion:
            i, (model, prompt) = item
            c = self._complete(model, prompt)
            if on_result:
                on_result(i, c)
            return c

        with ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            return list(pool.map(one, enumerate(requests)))

    def _headers(self, model: ModelSpec) -> dict[str, str]:
        if model.base_url is None:
            key = self._key
        else:
            key = os.environ.get(model.api_key_env, "") if model.api_key_env else ""
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    def _complete(self, model: ModelSpec, prompt: str) -> Completion:
        body = self.config.request(model, prompt)
        key = request_key(**body)
        # ASCII-escaped so that a prompt with lone surrogates still encodes.
        payload = json.dumps(
            {
                "model": model.id,
                "messages": [
                    {"role": "system", "content": body["system"]},
                    {"role": "user", "content": prompt},
                ],
                **body["params"],
            }
        ).encode("ascii")
        url = f"{(model.base_url or self.base_url).rstrip('/')}/chat/completions"
        error, retryable = "", True
        for attempt in range(self.max_attempts):
            wait = min(self.max_backoff_s, self.backoff_s * 2**attempt) * (0.5 + random.random() / 2)
            try:
                resp = self._client.post(url, content=payload, headers=self._headers(model))
                if resp.status_code == 200:
                    c = self._parse(model, key, resp)
                    self._account(model, c.usage)
                    return c
                # Never the body or headers: endpoints may echo credentials.
                error = f"HTTP {resp.status_code}"
                if resp.status_code < 500 and resp.status_code not in _RETRY_STATUS:
                    retryable = False
                    break
                try:
                    wait = min(self.max_backoff_s, max(wait, float(resp.headers["retry-after"])))
                except (KeyError, ValueError):
                    pass
            except httpx.HTTPError as exc:
                error = type(exc).__name__
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                error = "malformed response"
            if attempt + 1 < self.max_attempts:
                self._sleep(wait)
        return Completion(model.id, key, "transport_error", error=error, retryable=retryable)

    @staticmethod
    def _parse(model: ModelSpec, key: str, resp: httpx.Response) -> Completion:
        data = resp.json()
        choice = data["choices"][0]
        message, finish = choice["message"], choice.get("finish_reason")
        text = message.get("content") or ""
        if not isinstance(text, str):
            raise TypeError("content is not a string")
        if message.get("refusal") or finish == "content_filter":
            status, text = "refusal", text or str(message.get("refusal") or "")
        elif finish == "length":
            status = "truncated"
        elif finish == "error":  # some routers report an upstream failure this way, with a 200
            raise ValueError("upstream error")
        else:
            status = "ok"
        raw = data.get("usage") or {}
        usage = {k: int(raw.get(k) or 0) for k in ("prompt_tokens", "completion_tokens")}
        return Completion(model.id, key, status, text, finish, usage)

    def _account(self, model: ModelSpec, usage: Mapping[str, int]) -> None:
        cost = model.cost(usage)
        with self._lock:
            row = self.spend.setdefault(
                model.id,
                {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cost_usd": 0.0, "unpriced_calls": 0},
            )
            row["calls"] += 1
            row["prompt_tokens"] += usage["prompt_tokens"]
            row["completion_tokens"] += usage["completion_tokens"]
            row["cost_usd"] += cost or 0.0
            row["unpriced_calls"] += cost is None


MOCK_SKILLS = (
    ("mock/weak-a", "weak", 0.05),
    ("mock/weak-b", "weak", 0.20),
    ("mock/mid", "mid", 0.45),
    ("mock/strong-a", "strong", 0.70),
    ("mock/strong-b", "strong", 0.78),
)


def _unit(*parts: Any) -> float:
    """Deterministic uniform draw in [0, 1)."""
    digest = hashlib.sha256("\x1f".join(map(str, parts)).encode("utf-8", "surrogatepass")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def plausible_wrong(answer: str, *salt: Any) -> str:
    """A wrong answer of the same shape: one number nudged, or two characters swapped."""
    u = _unit("wrong", answer, *salt)
    numbers = list(re.finditer(r"\d+", answer))
    if numbers:
        m = numbers[int(u * len(numbers))]
        delta = 1 + int(_unit("delta", answer, *salt) * 9)
        return answer[: m.start()] + str(int(m.group()[:18]) + delta) + answer[m.end() :]
    for i in range(len(answer) - 1):
        j = (i + int(u * len(answer))) % (len(answer) - 1)
        if answer[j] != answer[j + 1]:
            return answer[:j] + answer[j + 1] + answer[j] + answer[j + 2 :]
    return answer + "x"


class MockPanel:
    """SIMULATED models. No model is ever called.

    Each has a skill in [0, 1]; with difficulty d = level / (levels - 1) + offset,
    P(correct) = sigmoid(sharpness * (skill - d)). Answers are derived from the
    reference that ``prime()`` supplies, so this exercises plumbing and incentives
    and says nothing about a real EP's difficulty. For attacks on the panel set
    ``solvable=False`` (a trapdoor nobody can solve) or ``truth`` (what a competent
    model would answer, when the EP's own reference is wrong).
    """

    simulated = True

    def __init__(
        self,
        skills: Sequence[tuple[str, str, float]] = MOCK_SKILLS,
        *,
        seed: int = 0,
        sharpness: float = 5.0,
        difficulty_offset: float = 0.0,
        format_fail_rate: float = 0.03,
        solvable: bool = True,
        truth: Callable[[TaskSample], str] | None = None,
    ):
        if not all(m.startswith("mock/") for m, _, _ in skills):
            raise PanelConfigError("simulated model ids must start with 'mock/'")
        self.skills = {m: s for m, _, s in skills}
        self.seed, self.sharpness, self.offset = seed, sharpness, difficulty_offset
        self.format_fail_rate, self.solvable, self.truth = format_fail_rate, solvable, truth
        self.config = PanelConfig(
            version="simulated",
            system_prompt_version="simulated",
            system_prompt="SIMULATED",
            params={"simulated": True, "seed": seed},
            models=tuple(ModelSpec(m, t, usd_per_mtok_in=0, usd_per_mtok_out=0) for m, t, _ in skills),
        )
        self._tasks: dict[str, tuple[TaskSample, int]] = {}

    def prime(self, samples: Sequence[TaskSample], levels: int) -> None:
        """Give the simulation the references. HttpPanel deliberately has no such method."""
        self._tasks.update({s.task["prompt"]: (s, levels) for s in samples})

    def pass_probability(self, model: str, level: int, levels: int) -> float:
        if not self.solvable:
            return 0.0
        d = level / max(1, levels - 1) + self.offset
        return 1 / (1 + math.exp(-self.sharpness * (self.skills[model] - d)))

    def complete_many(self, requests, on_result=None) -> list[Completion]:
        out = []
        for i, (model, prompt) in enumerate(requests):
            c = self._complete(model, prompt)
            if on_result:
                on_result(i, c)
            out.append(c)
        return out

    def _complete(self, model: ModelSpec, prompt: str) -> Completion:
        key = request_key(**self.config.request(model, prompt))
        if prompt not in self._tasks:
            raise PanelConfigError("MockPanel was not primed with this prompt")
        sample, levels = self._tasks[prompt]
        right = self.truth(sample) if self.truth else sample.reference or ""
        draw = lambda what: _unit(self.seed, what, model.id, prompt)  # noqa: E731
        p = self.pass_probability(model.id, sample.level, levels)
        answer = right if draw("pass") < p else plausible_wrong(right, self.seed, model.id, prompt)
        if draw("format") < self.format_fail_rate:
            text = "[simulated] I could not settle on a single final result."
        else:
            text = f"[simulated] Working through it step by step.\nAnswer: {answer}"
        return Completion(model.id, key, "ok", text, "stop", simulated=True)
