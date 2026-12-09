"""Request shapes and safety properties of the model clients, with no network."""

import io
import json
from unittest.mock import MagicMock, patch

import boto3
import pytest

from cedar_parity.models import MAX_TOKENS_BY_EFFORT, BedrockClient, OpenAICompatClient

ERGO_REPLY = {
    "output": {"message": {"content": [{"reasoningContent": {"reasoningText": {"text": "..."}}}, {"text": "DENY"}]}},
    "stopReason": "end_turn",
    "usage": {"inputTokens": 100, "outputTokens": 900, "cacheReadInputTokens": 1000, "cacheWriteInputTokens": 0},
}


def bedrock(model="us.amazon.ergo-1.0", **kw):
    with patch.object(boto3.session.Session, "client") as factory:
        factory.return_value = MagicMock()
        client = BedrockClient(model, "us-east-1", **kw)
        config = factory.call_args.kwargs["config"]
    client._rt.converse.return_value = ERGO_REPLY
    return client, config


def test_bedrock_records_its_own_latency_and_retries_for_each_call():
    client, _ = bedrock()
    client._rt.converse.return_value = {**ERGO_REPLY, "metrics": {"latencyMs": 1234},
                                        "ResponseMetadata": {"RequestId": "req-1", "RetryAttempts": 2}}
    client.ask("sys", "prompt", effort="max")
    last = client.last_call()
    assert (last["server_ms"], last["retries"], last["request_id"]) == (1234, 2, "req-1")
    usage = client.meter.summary()
    assert usage["server_seconds_p50"] == 1.23
    assert (usage["retried_calls"], usage["retry_attempts"]) == (1, 2)


def test_a_reply_without_latency_records_none_rather_than_a_guess():
    client, _ = bedrock()
    client.ask("sys", "prompt", effort="max")
    assert client.last_call()["server_ms"] is None
    assert client.meter.summary()["server_seconds_p50"] is None
    assert client.meter.summary()["retried_calls"] == 0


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
    client.ask("sys", "prompt")
    req = client._rt.converse.call_args.kwargs
    assert "additionalModelRequestFields" not in req
    assert req["inferenceConfig"]["maxTokens"] == 4096


@pytest.mark.parametrize("model", ["amazon.nova-pro-v1:0", "us.anthropic.claude-opus-4-8", "us.deepseek.r1-v1:0"])
def test_bedrock_refuses_an_effort_it_does_not_know_how_to_send(model):
    # Dropping it quietly would run the model at its default and label the result with the level asked for.
    client, _ = bedrock(model)
    with pytest.raises(ValueError, match="--effort"):
        client.ask("sys", "prompt", effort="max")
    client._rt.converse.assert_not_called()


def test_openai_compatible_effort_gets_room_to_reason_on_unlisted_models():
    seen = {}

    def fake_urlopen(req, timeout):
        seen["body"] = json.loads(req.data)
        reply = {"choices": [{"message": {"content": "DENY"}, "finish_reason": "stop"}],
                 "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
        return io.BytesIO(json.dumps(reply).encode())

    with patch.dict("os.environ", {}, clear=True), patch("urllib.request.urlopen", fake_urlopen):
        OpenAICompatClient("deepseek/deepseek-r1", "https://openrouter.ai/api/v1").ask("sys", "prompt", effort="high")
    assert seen["body"]["reasoning"] == {"effort": "high"}
    assert seen["body"]["max_tokens"] == MAX_TOKENS_BY_EFFORT["high"]  # not the 4,096 of a plain model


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


@pytest.fixture
def aws_config(monkeypatch, tmp_path):
    """An empty AWS setup: no region in the environment, a config file the test controls."""
    for var in ("AWS_REGION", "AWS_DEFAULT_REGION", "AWS_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    config = tmp_path / "config"
    monkeypatch.setenv("AWS_CONFIG_FILE", str(config))
    return config


def region_used(region=None):
    with patch.object(boto3.session.Session, "client"):
        client = BedrockClient("us.amazon.ergo-1.0", region)
    assert client._session.region_name == client.region  # the session carries it, not only the client
    return client.region


def test_region_falls_back_to_us_east_1(aws_config):
    assert region_used() == "us-east-1"


def test_region_comes_from_the_aws_profile(aws_config):
    aws_config.write_text("[default]\nregion = us-east-2\n")  # what `aws login` and `aws configure` write
    assert region_used() == "us-east-2"


def test_aws_region_env_wins_over_the_profile(aws_config, monkeypatch):
    aws_config.write_text("[default]\nregion = us-east-2\n")
    monkeypatch.setenv("AWS_REGION", "us-west-2")  # boto3 alone would ignore it
    assert region_used() == "us-west-2"


def test_region_flag_wins_over_everything(aws_config, monkeypatch):
    monkeypatch.setenv("AWS_REGION", "us-west-2")
    assert region_used("eu-west-1") == "eu-west-1"


def test_aws_login_refresh_finds_the_region(aws_config):
    """`aws login` credentials refresh mid-run through a sign-in client built from the session.

    With the region only on the Bedrock client, a profile without a region made that refresh
    fail with NoRegionError about 15 minutes into a run.
    """
    from botocore import UNSIGNED
    from botocore.config import Config

    client = BedrockClient("us.amazon.ergo-1.0", "us-east-2")  # no region in the environment or profile
    signin = client._session._session.create_client("signin", config=Config(signature_version=UNSIGNED))
    assert signin.meta.region_name == "us-east-2"


def throttling():
    from botocore.exceptions import ClientError

    return ClientError({"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}, "Converse")


def test_bedrock_pauses_through_throttling_then_answers():
    client, _ = bedrock()
    pauses = []
    client._sleep = pauses.append
    client.throttle_waits = (15, 30)
    client._rt.converse.side_effect = [throttling(), throttling(), ERGO_REPLY]
    assert client.ask("system", "prompt", effort="max") == "DENY"
    assert client._rt.converse.call_count == 3
    assert client.meter.calls == 1 and client.meter.throttled == 2
    assert len(pauses) == 2 and 12 <= pauses[0] <= 18 and pauses[1] > pauses[0]  # longer each time


def test_bedrock_gives_up_after_the_last_pause():
    from botocore.exceptions import ClientError

    client, _ = bedrock()
    client._sleep = lambda s: None
    client.throttle_waits = (1, 2)
    client._rt.converse.side_effect = throttling()
    with pytest.raises(ClientError):
        client.ask("system", "prompt")
    assert client._rt.converse.call_count == 3


def test_bedrock_does_not_retry_a_bad_request():
    from botocore.exceptions import ClientError

    client, _ = bedrock()
    client._sleep = lambda s: pytest.fail("a refused request is not worth waiting for")
    client._rt.converse.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException", "Message": "No access"}}, "Converse")
    with pytest.raises(ClientError):
        client.ask("system", "prompt")
    assert client._rt.converse.call_count == 1


def test_the_meter_keeps_the_slowest_call_and_counts_reported_reasoning():
    from cedar_parity.models import Meter

    meter = Meter("m", price=(1.0, 3.0))
    meter.add(10, 100, 1.2, "DENY", reasoning=80, server_ms=1100)
    meter.add(10, 100, 29.9, "ALLOW", reasoning=None, server_ms=29700)
    meter.add(10, 100, 2.5, "DENY", reasoning=0, server_ms=2400)
    summary = meter.summary()
    assert (summary["seconds_max"], summary["server_seconds_max"]) == (29.9, 29.7)
    assert summary["calls_reporting_reasoning"] == 1  # one call reported reasoning; one gave none, one said 0
    assert summary["reasoning_tokens_estimated"] is True
    empty = Meter("m").summary()
    assert empty["seconds_max"] is None and empty["server_seconds_max"] is None
