"""Model clients with a thread-safe token, latency and cost meter.

Two transports, no SDK lock-in:
  - Bedrock Converse (boto3), for any Bedrock model or inference profile.
  - Any OpenAI-compatible chat endpoint (OpenRouter, LiteLLM, vLLM, SGLang), via urllib.
"""

from __future__ import annotations

import json
import os
import random
import sys
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any

# USD per million tokens (input, output), list prices when this was written (Dec 2026).
# Pass --price IN,OUT to override or to price a model not listed.
# Reasoning tokens are assumed to bill at the output rate; confirm on your invoice.
PRICES: dict[str, tuple[float, float]] = {
    "global.amazon.ergo-1.0": (1.00, 3.00),
    "us.amazon.ergo-1.0": (1.10, 3.30),
    "amazon/ergo-1.0": (1.00, 3.00),  # OpenRouter
    # Claude API list prices. AWS sets Bedrock's prices: check the Bedrock pricing page, and
    # add 10% for regional profiles (us., eu.), which cost more than global ones on Bedrock.
    "global.anthropic.claude-sonnet-5-5": (2.00, 10.00),
    "global.anthropic.claude-haiku-5-5": (0.10, 0.50),  # prompts up to 100K tokens
}

# Cache reads per million tokens. Cache writes bill at 1.25x the input price on Bedrock.
CACHE_READ_PRICES: dict[str, float] = {
    "global.amazon.ergo-1.0": 0.03,
    "us.amazon.ergo-1.0": 0.033,
    "amazon/ergo-1.0": 0.03,
    "global.anthropic.claude-sonnet-5-5": 0.10,
    "global.anthropic.claude-haiku-5-5": 0.01,
}

# Reasoning effort levels Ergo and Claude 5-family models accept. Ergo returns 400 for
# "none" and "minimal".
EFFORTS = ("low", "medium", "high", "xhigh", "max")

# Models that reason before answering by default, spending output tokens on it: Ergo always
# does, and Claude 5-family models run adaptive thinking unless told otherwise.
REASONING_MARKERS = ("ergo", "claude-fable", "claude-mythos", "claude-opus-5", "claude-sonnet-5", "claude-haiku-5")

# Output budget per effort for reasoning models. Reasoning is billed only for tokens used,
# but Bedrock reserves the full maxTokens against your tokens-per-minute quota for every
# in-flight request, so a 128K budget at concurrency 8 can throttle a default account.
# AWS advises at least 8,192. Override with --max-tokens.
MAX_TOKENS_BY_EFFORT = {None: 16384, "low": 8192, "medium": 16384, "high": 32768, "xhigh": 49152, "max": 65536}

# A max-effort answer can take minutes. boto3's default 60 s read timeout would cut it off,
# and its default retries would then re-send the same expensive request.
READ_TIMEOUT_S = 900

# Bedrock answers these when it is overloaded or the account is over its quota. boto3 retries
# them a few times within seconds; a new account's per-minute quota needs minutes. Every call
# of the client pauses together, longer each time, about 13 minutes in all before it gives up.
TRANSIENT_CODES = {"ThrottlingException", "TooManyRequestsException", "ServiceUnavailableException",
                   "ModelNotReadyException", "ModelTimeoutException", "InternalServerException"}
THROTTLE_WAITS_S = (15, 30, 60, 120, 240, 300)


def is_transient(exc: BaseException) -> bool:
    """Throttling, overload or a dropped connection: worth asking again later, not a bad request."""
    code = ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code")
    if code in TRANSIENT_CODES:
        return True
    if getattr(exc, "code", None) in (429, 500, 502, 503, 504):  # HTTP errors from OpenAI-compatible hosts
        return True
    return type(exc).__name__ in ("ReadTimeoutError", "ConnectTimeoutError", "EndpointConnectionError",
                                  "ConnectionClosedError")


def needs_sign_in(exc: BaseException) -> bool:
    """Expired or missing AWS credentials: waiting will not help, signing in again will."""
    name = type(exc).__name__
    code = ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code")
    return (name.startswith("Login") or code in ("ExpiredTokenException", "ExpiredToken")
            or name in ("NoCredentialsError", "PartialCredentialsError", "CredentialRetrievalError",
                        "TokenRetrievalError", "SSOTokenLoadError", "UnauthorizedSSOTokenError"))


def is_reasoning(model: str) -> bool:
    return any(m in model for m in REASONING_MARKERS)


def output_budget(model: str, effort: str | None, override: int | None = None) -> int:
    """maxTokens for one call: by effort for reasoning models, at least 8,192 when overridden."""
    # An effort level means reasoning, even from a model not in REASONING_MARKERS: give it room to think.
    reasoning = is_reasoning(model) or bool(effort)
    if override:
        return max(override, 8192) if reasoning else override
    return MAX_TOKENS_BY_EFFORT.get(effort, 16384) if reasoning else 4096


def effort_not_sent(model: str) -> str:
    """Why an effort level cannot go to ``model`` on Bedrock, in one line."""
    return (f"cedar-parity does not know how {model} takes a reasoning effort on Bedrock, so the level would be"
            " dropped without a word and the result mislabeled. Run without --effort (the model's default), or add"
            " the model to REASONING_MARKERS and bedrock_effort_fields in models.py once you know its field.")


def bedrock_effort_fields(model: str, effort: str) -> dict[str, Any]:
    """The Converse ``additionalModelRequestFields`` that set reasoning effort for ``model``.

    Each family reads effort from its own field. Ergo ignores fields it does not know without
    an error, so the wrong shape silently runs every level at the model's default.
    """
    if "anthropic.claude" in model:
        return {"output_config": {"effort": effort}}  # Claude: Messages API output_config
    return {"reasoning": {"effort": effort}}  # Ergo


def _pct(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    return sorted_vals[min(len(sorted_vals) - 1, int(round(p * (len(sorted_vals) - 1))))]


@dataclass
class Meter:
    model: str
    price: tuple[float, float] | None = None
    calls: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0  # reported by the API, or estimated: output minus answer length / 4
    reasoning_estimated: bool = False
    reasoning_reported: int = 0  # calls on which the provider itself reported reasoning tokens
    empty_answers: int = 0
    truncated: int = 0
    throttled: int = 0
    retried_calls: int = 0  # calls boto3 had to send more than once (throttling, overload, timeouts)
    retry_attempts: int = 0
    latencies: list[float] = field(default_factory=list)
    server_latencies: list[float] = field(default_factory=list)  # as the provider reported it, seconds
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, inp: int, out: int, secs: float, answer: str, reasoning: int | None = None,
            cached: int = 0, cache_write: int = 0, truncated: bool = False, server_ms: float | None = None,
            retries: int = 0) -> None:
        """Record one call. ``inp`` counts uncached input only; cache reads and writes are separate.

        ``secs`` is wall time on this machine, network included. ``server_ms`` is the provider's own
        latency for the call, when it reports one, and ``retries`` how many times the SDK re-sent it.
        """
        with self._lock:
            self.calls += 1
            self.input_tokens += inp
            self.cached_input_tokens += cached
            self.cache_write_tokens += cache_write
            self.output_tokens += out
            if reasoning is None:
                reasoning = max(0, out - len(answer) // 4)
                self.reasoning_estimated = True
            else:
                self.reasoning_reported += int(reasoning > 0)
            self.reasoning_tokens += reasoning
            self.latencies.append(secs)
            if server_ms is not None:
                self.server_latencies.append(server_ms / 1000)
            self.retried_calls += int(retries > 0)
            self.retry_attempts += retries
            self.empty_answers += int(not answer.strip())
            self.truncated += int(truncated)

    def cost_usd(self) -> float | None:
        price = self.price or PRICES.get(self.model)
        if not price:
            return None
        cache_read = CACHE_READ_PRICES.get(self.model, price[0] * 0.1)
        return round(
            self.input_tokens / 1e6 * price[0]
            + self.cached_input_tokens / 1e6 * cache_read
            + self.cache_write_tokens / 1e6 * price[0] * 1.25
            + self.output_tokens / 1e6 * price[1],
            4,
        )

    def summary(self) -> dict[str, Any]:
        with self._lock:
            lat = sorted(self.latencies)
            server = sorted(self.server_latencies)
            return {
                "model": self.model,
                "calls": self.calls,
                "input_tokens": self.input_tokens,
                "cached_input_tokens": self.cached_input_tokens,
                "cache_write_tokens": self.cache_write_tokens,
                "output_tokens": self.output_tokens,
                "reasoning_tokens": self.reasoning_tokens,
                "reasoning_tokens_estimated": self.reasoning_estimated,
                "calls_reporting_reasoning": self.reasoning_reported,
                "output_tokens_per_call": round(self.output_tokens / self.calls) if self.calls else 0,
                "seconds_p50": round(_pct(lat, 0.5), 2) if lat else None,
                "seconds_p95": round(_pct(lat, 0.95), 2) if lat else None,
                "seconds_max": round(lat[-1], 2) if lat else None,
                "seconds_sum": round(sum(lat), 1),
                "server_seconds_p50": round(_pct(server, 0.5), 2) if server else None,
                "server_seconds_p95": round(_pct(server, 0.95), 2) if server else None,
                "server_seconds_max": round(server[-1], 2) if server else None,
                "retried_calls": self.retried_calls,
                "retry_attempts": self.retry_attempts,
                "empty_answers": self.empty_answers,
                "truncated": self.truncated,
                "throttled_waits": self.throttled,
                "cost_usd": self.cost_usd(),
            }


class EmptyAnswer(RuntimeError):
    """The model returned no answer text, typically because reasoning used up max_tokens."""


class Client:
    def __init__(self, model: str, max_tokens: int | None, effort: str | None, price=None):
        self.model = model
        self.reasoning = is_reasoning(model)
        self.max_tokens_override = max_tokens
        self.effort = effort
        self.meter = Meter(model, price)
        self.throttle_waits: tuple[float, ...] = THROTTLE_WAITS_S
        self._sleep = time.sleep
        self._local = threading.local()
        self._pause_lock = threading.Lock()
        self._resume_at = 0.0

    def last_call(self) -> dict[str, Any] | None:
        """Usage of the latest call made from this thread, for per-case records."""
        return getattr(self._local, "last", None)

    def _record(self, inp: int, out: int, secs: float, text: str, reasoning: int | None = None,
                cached: int = 0, cache_write: int = 0, truncated: bool = False, server_ms: float | None = None,
                retries: int = 0, request_id: str | None = None) -> None:
        self.meter.add(inp, out, secs, text, reasoning=reasoning, cached=cached, cache_write=cache_write,
                       truncated=truncated, server_ms=server_ms, retries=retries)
        self._local.last = {"input_tokens": inp, "output_tokens": out, "reasoning_tokens": reasoning,
                            "cached_input_tokens": cached, "cache_write_tokens": cache_write,
                            "seconds": round(secs, 2), "server_ms": server_ms, "retries": retries,
                            "request_id": request_id, "truncated": truncated, "answer": text[:2000]}

    def _patiently(self, call):
        """Run ``call()``. On throttling or overload, pause every call of this client, then retry."""
        for wait in (*self.throttle_waits, None):
            pause = self._resume_at - time.monotonic()
            if pause > 0:
                self._sleep(pause)
            try:
                return call()
            except Exception as exc:
                if wait is None or not is_transient(exc):
                    raise
                with self._pause_lock:
                    self.meter.throttled += 1
                    until = time.monotonic() + wait * random.uniform(0.8, 1.2)
                    extended = until > self._resume_at
                    self._resume_at = max(self._resume_at, until)
                if extended:
                    code = ((getattr(exc, "response", None) or {}).get("Error") or {}).get("Code")
                    print(f"{code or type(exc).__name__} from {self.model}: pausing all calls for about"
                          f" {wait} s, then retrying", file=sys.stderr)
        raise AssertionError("unreachable")

    def budget(self, effort: str | None) -> int:
        return output_budget(self.model, effort, self.max_tokens_override)

    def ask(self, system: str, prompt: str, effort: str | None = None, cache: bool = False) -> str:
        raise NotImplementedError


DEFAULT_REGION = "us-east-1"


def resolve_region(region: str | None = None) -> str:
    """--region, else AWS_REGION, else boto3's lookup (AWS_DEFAULT_REGION, then the profile), else us-east-1.

    boto3 itself ignores AWS_REGION, which the AWS CLI and the other SDKs honor first.
    """
    if region:
        return region
    if os.environ.get("AWS_REGION"):
        return os.environ["AWS_REGION"]
    import boto3

    return boto3.session.Session().region_name or DEFAULT_REGION


class BedrockClient(Client):
    def __init__(self, model: str, region: str | None = None, max_tokens: int | None = None, effort=None,
                 price=None, read_timeout: int = READ_TIMEOUT_S):
        import boto3
        from botocore.config import Config

        super().__init__(model, max_tokens, effort, price)
        self.region = resolve_region(region)
        # The session, not only the client, carries the region: `aws login` credentials refresh
        # every 15 minutes through a sign-in client that takes the session's region, and fail
        # with NoRegionError mid-run when the AWS profile has none.
        self._session = boto3.session.Session(region_name=self.region)
        self._rt = self._session.client(
            "bedrock-runtime",
            config=Config(
                read_timeout=read_timeout,
                connect_timeout=10,
                retries={"mode": "adaptive", "max_attempts": 6},  # throttling backoff
                max_pool_connections=64,
            ),
        )

    def request(self, system: str, prompt: str, effort: str | None, cache: bool) -> dict[str, Any]:
        effort = effort or self.effort
        if effort and not self.reasoning:
            raise ValueError(effort_not_sent(self.model))
        system_blocks: list[dict[str, Any]] = [{"text": system}]
        if cache:
            system_blocks.append({"cachePoint": {"type": "default"}})
        req: dict[str, Any] = {
            "modelId": self.model,
            "system": system_blocks,
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": self.budget(effort)},
        }
        if effort:
            req["additionalModelRequestFields"] = bedrock_effort_fields(self.model, effort)
        return req

    def ask(self, system: str, prompt: str, effort: str | None = None, cache: bool = False) -> str:
        req = self.request(system, prompt, effort, cache)

        def call():
            t = time.perf_counter()
            return self._rt.converse(**req), time.perf_counter() - t

        r, secs = self._patiently(call)
        usage = r.get("usage", {})
        meta = r.get("ResponseMetadata") or {}
        text = "".join(b.get("text", "") for b in r["output"]["message"]["content"])
        truncated = r.get("stopReason") == "max_tokens"
        self._record(usage.get("inputTokens", 0), usage.get("outputTokens", 0), secs, text,
                     cached=usage.get("cacheReadInputTokens", 0) or 0,
                     cache_write=usage.get("cacheWriteInputTokens", 0) or 0, truncated=truncated,
                     server_ms=(r.get("metrics") or {}).get("latencyMs"), retries=meta.get("RetryAttempts") or 0,
                     request_id=meta.get("RequestId"))
        if not text.strip():
            budget = req["inferenceConfig"]["maxTokens"]
            raise EmptyAnswer(f"{self.model} stopReason={r.get('stopReason')} maxTokens={budget}")
        return text


class OpenAICompatClient(Client):
    """POST {base_url}/chat/completions.

    The API key is read from ``api_key_env``. By default that is OPENROUTER_API_KEY for
    openrouter.ai and OPENAI_API_KEY for any other host, so an OpenRouter key is never sent
    to a different endpoint.
    """

    def __init__(self, model: str, base_url: str, max_tokens: int | None = None, effort=None, price=None,
                 api_key_env: str | None = None):
        super().__init__(model, max_tokens, effort, price)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._host = urllib.parse.urlparse(base_url).hostname or ""
        self.openrouter = self._host == "openrouter.ai" or self._host.endswith(".openrouter.ai")
        self.api_key_env = api_key_env or ("OPENROUTER_API_KEY" if self.openrouter else "OPENAI_API_KEY")
        self._key = os.environ.get(self.api_key_env, "")

    def body(self, system: str, prompt: str, effort: str | None) -> dict[str, Any]:
        effort = effort or self.effort
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        budget = self.budget(effort)
        if self.openrouter:
            body["max_tokens"] = budget
            if effort:
                body["reasoning"] = {"effort": effort}
        else:
            body["max_completion_tokens"] = budget
            if effort:
                body["reasoning_effort"] = effort
        return body

    def ask(self, system: str, prompt: str, effort: str | None = None, cache: bool = False) -> str:
        headers = {"Content-Type": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        req = urllib.request.Request(
            self._url, data=json.dumps(self.body(system, prompt, effort)).encode(), headers=headers
        )

        def call():
            t = time.perf_counter()
            with urllib.request.urlopen(req, timeout=READ_TIMEOUT_S) as resp:  # noqa: S310 - user-chosen endpoint
                return json.load(resp), time.perf_counter() - t

        r, secs = self._patiently(call)
        usage = r.get("usage", {}) or {}
        details = usage.get("completion_tokens_details") or {}
        prompt_details = usage.get("prompt_tokens_details") or {}
        choice = r["choices"][0]
        text = (choice["message"].get("content") or "").strip()
        cached = prompt_details.get("cached_tokens", 0) or 0  # included in prompt_tokens here
        self._record(usage.get("prompt_tokens", 0) - cached, usage.get("completion_tokens", 0), secs, text,
                     reasoning=details.get("reasoning_tokens"), cached=cached,
                     truncated=choice.get("finish_reason") == "length")
        if not text:
            raise EmptyAnswer(f"{self.model} finish_reason={choice.get('finish_reason')}")
        return text
