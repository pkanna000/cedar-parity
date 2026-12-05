"""Model clients with a token, time and cost meter.

Two transports, no SDK lock-in:
  - Bedrock Converse (boto3), for any Bedrock model or inference profile.
  - Any OpenAI-compatible chat endpoint (OpenRouter, LiteLLM, vLLM, SGLang), via urllib.
"""

from __future__ import annotations

import json
import os
import time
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
    "anthropic.claude-3-5-sonnet-20241022-v2:0": (3.00, 15.00),
}

# Always-reasoning models spend output tokens on reasoning before answering.
REASONING_MARKERS = ("ergo",)


def is_reasoning(model: str) -> bool:
    return any(m in model for m in REASONING_MARKERS)


@dataclass
class Meter:
    model: str
    price: tuple[float, float] | None = None
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    latencies: list[float] = field(default_factory=list)

    def add(self, inp: int, out: int, secs: float) -> None:
        self.calls += 1
        self.input_tokens += inp
        self.output_tokens += out
        self.seconds += secs
        self.latencies.append(secs)

    def cost_usd(self) -> float | None:
        price = self.price or PRICES.get(self.model)
        if not price:
            return None
        return round(self.input_tokens / 1e6 * price[0] + self.output_tokens / 1e6 * price[1], 4)

    def summary(self) -> dict[str, Any]:
        lat = sorted(self.latencies)
        p50 = lat[len(lat) // 2] if lat else None
        return {
            "model": self.model,
            "calls": self.calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "seconds_total": round(self.seconds, 1),
            "seconds_p50": round(p50, 2) if p50 is not None else None,
            "cost_usd": self.cost_usd(),
        }


class EmptyAnswer(RuntimeError):
    """The model returned no answer text, typically because reasoning used up max_tokens."""


class Client:
    def __init__(self, model: str, max_tokens: int, effort: str | None, price=None):
        self.model = model
        # AWS advises >= 8,192 for always-reasoning models such as Ergo.
        self.max_tokens = max(max_tokens, 8192) if is_reasoning(model) else max_tokens
        self.effort = effort
        self.meter = Meter(model, price)

    def ask(self, system: str, prompt: str) -> str:
        raise NotImplementedError


class BedrockClient(Client):
    def __init__(self, model: str, region: str, max_tokens: int = 16000, effort=None, price=None):
        import boto3

        super().__init__(model, max_tokens, effort, price)
        self._rt = boto3.client("bedrock-runtime", region_name=region)

    def ask(self, system: str, prompt: str) -> str:
        req: dict[str, Any] = {
            "modelId": self.model,
            "system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": prompt}]}],
            "inferenceConfig": {"maxTokens": self.max_tokens},
        }
        if self.effort:
            # Field name per Bedrock's Ergo launch docs; adjust here if it changes.
            req["additionalModelRequestFields"] = {"reasoning_effort": self.effort}
        t = time.perf_counter()
        r = self._rt.converse(**req)
        usage = r.get("usage", {})
        self.meter.add(usage.get("inputTokens", 0), usage.get("outputTokens", 0), time.perf_counter() - t)
        text = "".join(b.get("text", "") for b in r["output"]["message"]["content"])
        if not text.strip():
            raise EmptyAnswer(f"{self.model} stopReason={r.get('stopReason')}")
        return text


class OpenAICompatClient(Client):
    """POST {base_url}/chat/completions. API key from OPENAI_API_KEY or OPENROUTER_API_KEY."""

    def __init__(self, model: str, base_url: str, max_tokens: int = 16000, effort=None, price=None):
        super().__init__(model, max_tokens, effort, price)
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._key = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("OPENAI_API_KEY", "")

    def ask(self, system: str, prompt: str) -> str:
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        if self.effort:
            body["reasoning_effort"] = self.effort
        req = urllib.request.Request(
            self._url,
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._key}"},
        )
        t = time.perf_counter()
        with urllib.request.urlopen(req, timeout=600) as resp:  # noqa: S310 - user-chosen endpoint
            r = json.load(resp)
        usage = r.get("usage", {})
        self.meter.add(usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0), time.perf_counter() - t)
        text = (r["choices"][0]["message"].get("content") or "").strip()
        if not text:
            raise EmptyAnswer(f"{self.model} finish_reason={r['choices'][0].get('finish_reason')}")
        return text
