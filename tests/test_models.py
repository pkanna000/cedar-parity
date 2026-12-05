"""Request shapes and safety properties of the model clients, with no network."""

import io
import json
from unittest.mock import MagicMock, patch

import pytest

from cedar_oracle.models import MAX_TOKENS_BY_EFFORT, BedrockClient, OpenAICompatClient

ERGO_REPLY = {
    "output": {"message": {"content": [{"reasoningContent": {"reasoningText": {"text": "..."}}}, {"text": "DENY"}]}},
    "stopReason": "end_turn",
    "usage": {"inputTokens": 100, "outputTokens": 900, "cacheReadInputTokens": 1000, "cacheWriteInputTokens": 0},
}


def bedrock(model="us.amazon.ergo-1.0", **kw):
    with patch("boto3.client") as factory:
        factory.return_value = MagicMock()
        client = BedrockClient(model, "us-east-1", **kw)
        config = factory.call_args.kwargs["config"]
    client._rt.converse.return_value = ERGO_REPLY
    return client, config


def test_bedrock_effort_uses_the_field_ergo_reads():
    client, _ = bedrock()
    client.ask("sys", "prompt", effort="max")
    req = client._rt.converse.call_args.kwargs
    assert req["additionalModelRequestFields"] == {"reasoning": {"effort": "max"}}
    assert req["inferenceConfig"]["maxTokens"] == MAX_TOKENS_BY_EFFORT["max"]


def test_bedrock_long_answers_do_not_time_out_and_retry():
    _, config = bedrock()
    assert config.read_timeout >= 900  # boto3 default is 60 s, then retries
    assert config.retries["mode"] == "adaptive"


def test_bedrock_cache_point_and_cached_tokens_metered():
    client, _ = bedrock()
    client.ask("sys", "prompt", cache=True)
    req = client._rt.converse.call_args.kwargs
    assert req["system"][-1] == {"cachePoint": {"type": "default"}}
    s = client.meter.summary()
    assert s["cached_input_tokens"] == 1000 and s["input_tokens"] == 100
    # 100 fresh x $1.10 + 1000 cached x $0.033 + 900 out x $3.30 per million
    assert s["cost_usd"] == round((100 * 1.10 + 1000 * 0.033 + 900 * 3.30) / 1e6, 4)


def test_bedrock_no_reasoning_field_for_non_reasoning_models():
    client, _ = bedrock("amazon.nova-pro-v1:0")
    client.ask("sys", "prompt", effort="max")
    req = client._rt.converse.call_args.kwargs
    assert "additionalModelRequestFields" not in req


def test_bedrock_claude_effort_goes_in_output_config():
    client, _ = bedrock("global.anthropic.claude-sonnet-5-5")
    client.ask("sys", "prompt", effort="low")
    req = client._rt.converse.call_args.kwargs
    assert req["additionalModelRequestFields"] == {"output_config": {"effort": "low"}}
    assert req["inferenceConfig"]["maxTokens"] == 8192  # thinking needs room, like Ergo
    assert "temperature" not in req["inferenceConfig"]  # Claude 5 models reject non-default sampling


def test_bedrock_reasoning_floor_respected():
    client, _ = bedrock(max_tokens=1000)
    assert client.budget("low") == 8192


def _capture_openai(base_url, env, effort="max"):
    seen = {}

    def fake_urlopen(req, timeout):
        seen["headers"] = dict(req.header_items())
        seen["body"] = json.loads(req.data)
        reply = {"choices": [{"message": {"content": "DENY"}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                           "completion_tokens_details": {"reasoning_tokens": 3}}}
        return io.BytesIO(json.dumps(reply).encode())

    with patch.dict("os.environ", env, clear=True), patch("urllib.request.urlopen", fake_urlopen):
        client = OpenAICompatClient("amazon/ergo-1.0", base_url)
        client.ask("sys", "prompt", effort=effort)
    return client, seen


@pytest.mark.parametrize("base_url", ["http://localhost:8000/v1", "https://evil.example.com/v1"])
def test_openrouter_key_never_sent_to_other_hosts(base_url):
    _, seen = _capture_openai(base_url, {"OPENROUTER_API_KEY": "or-secret"})
    assert "or-secret" not in json.dumps(seen["headers"])
    assert "Authorization" not in seen["headers"]


def test_openrouter_gets_its_own_key_and_reasoning_shape():
    client, seen = _capture_openai("https://openrouter.ai/api/v1", {"OPENROUTER_API_KEY": "or-secret"})
    assert seen["headers"]["Authorization"] == "Bearer or-secret"
    assert seen["body"]["reasoning"] == {"effort": "max"}
    assert client.meter.summary()["reasoning_tokens"] == 3  # reported, not estimated


def test_other_openai_compatible_hosts_get_reasoning_effort():
    _, seen = _capture_openai("http://localhost:8000/v1", {"OPENAI_API_KEY": "local"})
    assert seen["body"]["reasoning_effort"] == "max"
    assert seen["body"]["max_completion_tokens"] == MAX_TOKENS_BY_EFFORT["max"]
    assert seen["headers"]["Authorization"] == "Bearer local"
