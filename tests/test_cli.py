"""The command line reports AWS problems in one line and records where a run went. No network."""

import json
from unittest.mock import patch

import boto3
from botocore.exceptions import ClientError, LoginRefreshRequired, NoCredentialsError

from cedar_parity import cli
from cedar_parity.models import BedrockClient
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
