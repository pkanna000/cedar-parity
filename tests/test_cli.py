"""The command line reports AWS problems in one line and records where a run went. No network."""

import json
from pathlib import Path
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError, LoginRefreshRequired, NoCredentialsError

import cedar_parity
from cedar_parity import cli
from cedar_parity.core import cases_digest
from cedar_parity.models import BedrockClient, OpenAICompatClient
from cedar_parity.specs import SPECS

DRAFT = ["draft", "--model", "us.amazon.ergo-1.0", "--region", "us-east-2", "--repairs", "0"]


def run(tmp_path, answer=None, error=None):
    ask = {"side_effect": error} if error else {"return_value": answer}
    with patch.object(boto3.session.Session, "client"), patch.object(BedrockClient, "ask", **ask):
        return cli.main(["--results", str(tmp_path), *DRAFT])


def test_missing_credentials_get_one_line_not_a_traceback(tmp_path, capsys):
    assert run(tmp_path, error=NoCredentialsError()) == 2
    err = capsys.readouterr().err
    assert "Bedrock in us-east-2" in err  # the run says where it is going before it calls
    assert "aws login" in err
    assert "Traceback" not in err


def test_a_refused_call_names_the_region(tmp_path, capsys):
    denied = ClientError({"Error": {"Code": "AccessDeniedException", "Message": "No access."}}, "Converse")
    assert run(tmp_path, error=denied) == 2
    err = capsys.readouterr().err
    assert "AccessDeniedException" in err
    assert "us-east-2" in err


def test_the_result_records_the_region(tmp_path, capsys):
    reference = SPECS["rbac"]().reference.read_text()
    assert run(tmp_path, answer=f"```cedar\n{reference}\n```") == 0
    saved = json.loads(next(tmp_path.glob("draft-*.json")).read_text())
    assert saved["region"] == "us-east-2"
    assert saved["passed"] is True


def test_a_model_run_records_the_tool_its_settings_the_prompt_and_the_cases(tmp_path, capsys):
    reference = SPECS["rbac"]().reference.read_text()
    assert run(tmp_path, answer=f"```cedar\n{reference}\n```") == 0
    saved = json.loads(next(tmp_path.glob("draft-*.json")).read_text())
    rec = saved["run"]
    assert rec["cedar_parity"] == cedar_parity.__version__
    assert (rec["model"], rec["region"], rec["cache"], rec["repairs"]) == ("us.amazon.ergo-1.0", "us-east-2", False, 0)
    assert rec["max_tokens"] == {"default": 16384}
    assert rec["started_utc"] <= rec["finished_utc"]
    assert saved["cases_sha256"] == cases_digest(SPECS["rbac"]().cases())
    assert len(saved["prompt_sha256"]) == 64


def test_the_prompt_fingerprint_tells_an_injected_run_apart(tmp_path, capsys):
    reference = SPECS["rbac"]().reference.read_text()
    answer = f"```cedar\n{reference}\n```"
    with patch.object(boto3.session.Session, "client"), patch.object(BedrockClient, "ask", return_value=answer):
        cli.main(["--results", str(tmp_path / "plain"), *DRAFT])
        cli.main(["--results", str(tmp_path / "inject"), *DRAFT, "--inject"])
    plain, inject = (json.loads(next((tmp_path / d).glob("draft-*.json")).read_text()) for d in ("plain", "inject"))
    assert plain["prompt_sha256"] != inject["prompt_sha256"]
    assert plain["cases_sha256"] == inject["cases_sha256"]


def test_a_check_result_never_holds_a_home_directory(tmp_path, capsys, monkeypatch):
    policy = tmp_path / "elsewhere" / "mine.cedar"
    policy.parent.mkdir()
    policy.write_text(SPECS["rbac"]().reference.read_text())
    (tmp_path / "work").mkdir()
    monkeypatch.chdir(tmp_path / "work")
    assert cli.main(["--results", "out", "check", str(policy)]) == 0
    assert cli.main(["--results", "ref", "check"]) == 0
    mine = json.loads(next(Path("out").glob("check-*.json")).read_text())
    ref = json.loads(next(Path("ref").glob("check-*.json")).read_text())
    assert mine["policy"] == "mine.cedar"
    assert ref["policy"] == "reference policy of the rbac example"


def test_an_empty_cache_is_explained_not_left_to_look_like_caching(tmp_path, capsys):
    def ask(self, system, prompt, effort=None, cache=False):
        self._record(1000, 120, 1.5, "DENY")  # Bedrock reports no cache read or write
        return "DENY"

    with patch.object(boto3.session.Session, "client"), patch.object(BedrockClient, "ask", ask):
        cli.main(["--results", str(tmp_path), "decide", "--model", "us.amazon.ergo-1.0", "--region", "us-east-2",
                  "--effort", "max", "--concurrency", "1", "--cache"])
    saved = json.loads(next(tmp_path.glob("decide-*.json")).read_text())
    assert "1,024 tokens for Ergo" in saved["cache_note"]
    assert "cached nothing" in capsys.readouterr().err
    assert saved["run"]["cache"] is True
    assert not saved["answers_file"].startswith("/")  # a results folder outside here shows only the file name


def test_a_throttled_decide_run_says_how_to_resume(tmp_path, capsys):
    throttled = ClientError({"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}, "Converse")
    with patch.object(boto3.session.Session, "client"), patch.object(BedrockClient, "ask", side_effect=throttled):
        code = cli.main(["--results", str(tmp_path), "decide", "--model", "us.amazon.ergo-1.0",
                         "--region", "us-east-2", "--concurrency", "1"])
    err = capsys.readouterr().err
    assert code == 1
    log = next(tmp_path.glob("decide-*.answers.jsonl"))
    assert f"--resume {log}" in err


def test_an_expired_sign_in_stops_decide_cleanly_and_says_how_to_resume(tmp_path, capsys):
    with patch.object(boto3.session.Session, "client"), \
            patch.object(BedrockClient, "ask", side_effect=LoginRefreshRequired()):
        code = cli.main(["--results", str(tmp_path), "decide", "--model", "us.amazon.ergo-1.0",
                         "--region", "us-east-2", "--concurrency", "1"])
    err = capsys.readouterr().err
    assert code == 1
    assert "aws login" in err and "--resume" in err
    saved = json.loads(next(tmp_path.glob("decide-*[0-9].json")).read_text())
    assert saved["stopped_by"] == "sign-in" and not saved["complete"]


def test_an_effort_a_bedrock_model_would_drop_is_refused_before_any_call(tmp_path, capsys):
    with patch.object(boto3.session.Session, "client") as factory, patch.object(BedrockClient, "ask") as ask:
        code = cli.main(["--results", str(tmp_path), "draft", "--model", "us.amazon.nova-pro-v1:0",
                         "--region", "us-east-2", "--effort", "max"])
        sweep = cli.main(["--results", str(tmp_path), "sweep", "--model", "us.amazon.nova-pro-v1:0",
                          "--region", "us-east-2"])
    assert code == sweep == 2
    assert "--effort" in capsys.readouterr().err
    ask.assert_not_called()
    factory.assert_not_called()
    assert not list(tmp_path.iterdir())  # no result saved under a level that was never sent


def test_check_exits_1_and_says_why_when_a_policy_fails_to_evaluate(tmp_path, capsys):
    policy = tmp_path / "mine.cedar"
    broken = "\nforbid (principal, action, resource) when { 9223372036854775807 + 1 > 0 };\n"
    policy.write_text(SPECS["rbac"]().reference.read_text() + broken)
    assert cli.main(["--results", str(tmp_path / "out"), "check", str(policy)]) == 1
    assert "a policy failed while Cedar evaluated it, on 192 of 192 cases" in capsys.readouterr().err


def test_estimate_says_when_it_assumes_a_price(tmp_path, capsys):
    assert cli.main(["--results", str(tmp_path), "estimate", "--model", "us.anthropic.claude-opus-4-8"]) == 0
    assert "no list price" in capsys.readouterr().err
    assert cli.main(["--results", str(tmp_path), "estimate", "--model", "us.amazon.ergo-1.0"]) == 0
    assert "no list price" not in capsys.readouterr().err


def test_a_draft_saves_its_policy_and_is_scored_on_rbac_users_too(tmp_path, capsys):
    published = Path(__file__).resolve().parents[1] / "results/published/2026-12-08-ergo-bedrock/ergo-draft.cedar"
    policy = published.read_text()
    with patch.object(boto3.session.Session, "client"), \
            patch.object(BedrockClient, "ask", return_value=f"```cedar\n{policy}\n```"):
        code = cli.main(["--results", str(tmp_path), *DRAFT, "--effort", "medium", "--also-check", "rbac-users"])
    assert code == 0  # it passes the example it was asked about
    err = capsys.readouterr().err
    assert "also checked on rbac-users: 198 of 384 cases right, 54 false permits, 132 false denies" in err
    saved = json.loads(next(tmp_path.glob("draft-*.json")).read_text())
    assert saved["also_checked"]["rbac-users"]["false_permits"] == 54
    assert saved["run"]["also_check"] == ["rbac-users"]
    assert saved["run"]["effort_field"] == "additionalModelRequestFields.reasoning.effort"
    assert not saved["policy_file"].startswith("/")
    assert (tmp_path / saved["policy_file"]).read_text().strip() == policy.strip()
    assert saved["policy_file"] == next(tmp_path.glob("draft-*.json")).with_suffix(".cedar").name


def _openai_draft(tmp_path, reasoning):
    reference = SPECS["rbac"]().reference.read_text()

    def ask(self, system, prompt, effort=None, cache=False):
        self._record(1000, 400, 2.0, "x", reasoning=reasoning)
        return f"```cedar\n{reference}\n```"

    with patch.object(OpenAICompatClient, "ask", ask):
        code = cli.main(["--results", str(tmp_path), "draft", "--provider", "openai", "--model", "some/model",
                         "--base-url", "http://localhost:8000/v1", "--effort", "max", "--repairs", "0"])
    assert code == 0
    return json.loads(next(tmp_path.glob("draft-*.json")).read_text())


def test_an_openai_compatible_host_that_shows_no_reasoning_gets_a_note(tmp_path, capsys):
    saved = _openai_draft(tmp_path / "silent", reasoning=None)
    assert "reasoning_effort" in saved["effort_note"] and "localhost" in saved["effort_note"]
    assert "nothing shows the level was applied" in capsys.readouterr().err
    assert saved["run"]["effort_field"] == "reasoning_effort"
    assert "effort_note" not in _openai_draft(tmp_path / "reported", reasoning=350)


def test_runs_that_end_in_the_same_second_keep_their_own_files(tmp_path, capsys, monkeypatch):
    from datetime import datetime

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 10, 9, 0, 0, tzinfo=tz)

    monkeypatch.setattr(cli, "datetime", Frozen)
    reference = SPECS["rbac"]().reference.read_text()
    with patch.object(boto3.session.Session, "client"), \
            patch.object(BedrockClient, "ask", return_value=f"```cedar\n{reference}\n```"):
        for _ in range(3):
            assert cli.main(["--results", str(tmp_path), *DRAFT]) == 0
    stem = "draft-us.amazon.ergo-1.0-20261210-090000"
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == sorted(f"{stem}{n}{ext}" for n in ("", "-2", "-3") for ext in (".json", ".cedar"))
    policies = [json.loads((tmp_path / f"{stem}{n}.json").read_text())["policy_file"] for n in ("", "-2", "-3")]
    assert policies == [f"{stem}.cedar", f"{stem}-2.cedar", f"{stem}-3.cedar"]
