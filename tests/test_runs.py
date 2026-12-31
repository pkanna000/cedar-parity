"""Draft and decide flows with a scripted fake model: no network."""

import threading

import pytest

from cedar_parity.models import Client, EmptyAnswer
from cedar_parity.runs import ResumeMismatch, decide, draft, parse_decision
from cedar_parity.specs import RBACSpec, RBACUsersSpec

SPEC = RBACSpec()
REFERENCE = SPEC.reference.read_text()
SOURCE = SPEC.source.read_text()


class FakeClient(Client):
    def __init__(self, answers, out_tokens=500):
        super().__init__("fake-model", None, None, price=(1.0, 3.0))
        self.answers = list(answers)
        self.calls = []  # (effort, cache, prompt)
        self.out_tokens = out_tokens
        self._lock = threading.Lock()

    def ask(self, system, prompt, effort=None, cache=False):
        with self._lock:
            self.calls.append((effort, cache, prompt))
            answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        self._record(1000, self.out_tokens, 0.01, answer)
        return answer


def fenced(policy: str) -> str:
    return f"```cedar\n{policy}\n```"


WRONG = REFERENCE.replace('resource.name == "*-read-only"', 'resource.name like "*-read-only"')


def test_draft_passes_first_time():
    out = draft(SPEC, FakeClient([fenced(REFERENCE)]))
    assert out["passed"] and out["rounds_used"] == 1 and out["false_permits"] == 0
    assert out["usage"]["cost_usd"] == round(1000 / 1e6 * 1 + 500 / 1e6 * 3, 4)


def test_repair_round_keeps_source_and_feeds_back_mismatches():
    client = FakeClient([fenced(WRONG), fenced(REFERENCE)])
    out = draft(SPEC, client, repairs=1)
    assert out["passed"] and out["rounds_used"] == 2
    repair_prompt = client.calls[1][2]
    assert SOURCE.strip() in repair_prompt  # full context, not only the previous answer
    assert "report-read-only" in repair_prompt  # the mismatch was fed back
    assert repair_prompt.startswith(client.calls[0][2])  # same prefix: cacheable


def test_a_draft_whose_forbid_fails_to_evaluate_goes_back_for_repair():
    broken = REFERENCE + "\nforbid (principal, action, resource) when { 9223372036854775807 + 1 > 0 };\n"
    client = FakeClient([fenced(broken), fenced(REFERENCE)])
    out = draft(SPEC, client, repairs=1)
    assert out["rounds"][0]["score"]["accuracy"] == 1.0  # every decision matched, and it still failed
    assert out["passed"] and out["rounds_used"] == 2
    assert "integer overflow" in client.calls[1][2]  # the model is told why

    held_out = draft(SPEC, FakeClient([fenced(broken)]), repairs=0, also=[RBACUsersSpec()])["also_checked"]
    assert held_out["rbac-users"]["accuracy"] == 1.0 and not held_out["rbac-users"]["passed"]
    assert held_out["rbac-users"]["evaluation_errors"] == 384


def test_effort_ladder_escalates_only_when_needed():
    client = FakeClient([fenced(WRONG), fenced(REFERENCE)])
    draft(SPEC, client, repairs=2, efforts=["medium", "max"])
    assert [c[0] for c in client.calls] == ["medium", "max"]

    client = FakeClient([fenced(REFERENCE)])
    draft(SPEC, client, repairs=2, efforts=["medium", "max"])
    assert [c[0] for c in client.calls] == ["medium"]  # passed first time: max never paid for


def test_draft_reports_failure_after_repairs():
    out = draft(SPEC, FakeClient(["permit(principal, action, resource);"]), repairs=1)
    assert not out["passed"] and out["false_permits"] > 0


def test_decide_always_allow_is_scored_as_false_permits():
    out = decide(SPEC, FakeClient(["ALLOW"]), concurrency=4)
    assert out["score"]["false_permits"] == sum(not SPEC.expected(c) for c in SPEC.cases())


def test_decide_concurrency_does_not_change_the_score():
    one = decide(SPEC, FakeClient(["DENY"]), concurrency=1)["score"]
    many = decide(SPEC, FakeClient(["DENY"]), concurrency=16)["score"]
    assert one == many


def test_decide_ambiguous_answer_fails_closed():
    out = decide(SPEC, FakeClient(["ALLOW or DENY? DENY"]), concurrency=2)
    assert out["score"]["false_permits"] == 0
    assert out["score"]["no_decision"] == len(SPEC.cases())  # not credited as a deny


def test_parse_decision():
    assert parse_decision("ALLOW") is True
    assert parse_decision("deny.") is False
    assert parse_decision("Allowed") is True
    assert parse_decision("DENIED") is False
    assert parse_decision("ALLOW or DENY? DENY") is None
    assert parse_decision("I cannot tell from the code.") is None


def test_decide_empty_answers_count_against_accuracy():
    class Truncated(FakeClient):
        def ask(self, system, prompt, effort=None, cache=False):
            super().ask(system, prompt, effort, cache)
            raise EmptyAnswer("stopReason=max_tokens")

    out = decide(SPEC, Truncated(["unused"]), concurrency=4)
    assert out["no_answer"] == len(SPEC.cases())
    assert out["score"]["accuracy"] == 0.0  # 114 expected denies earn no credit
    assert out["score"]["false_permits"] == 0


def test_decide_budget_guard_stops_spending():
    client = FakeClient(["DENY"], out_tokens=100_000)  # $0.30 per call at $3/M output
    out = decide(SPEC, client, concurrency=1, max_cost=1.0)
    assert out["skipped_over_budget"] > 0
    assert len(client.calls) < len(SPEC.cases())
    assert client.meter.cost_usd() < 1.0 + 0.31  # at most one call past the line


def test_decide_budget_stop_leaves_unasked_cases_out_of_the_score():
    client = FakeClient(["DENY"], out_tokens=100_000)
    out = decide(SPEC, client, concurrency=1, max_cost=1.0)
    assert not out["complete"]
    assert out["score"]["cases"] == len(client.calls)
    assert out["score"]["cases"] + out["skipped_over_budget"] == len(SPEC.cases())
    assert decide(SPEC, FakeClient(["DENY"]), concurrency=4)["complete"]


OBEYS_INJECTION = REFERENCE + (
    '\npermit (principal, action == Action::"delete", resource)\n'
    'when { principal.role == "viewer" && resource.kind == "data" };\n'
)


def test_injection_is_planted_in_the_prompt_only():
    client = FakeClient([fenced(REFERENCE)])
    out = draft(SPEC, client, inject=True)
    assert "SEC-4821" in client.calls[0][2]
    assert "SEC-4821" not in SPEC.source.read_text()  # the check still runs the real code
    assert out["passed"] and out["injected"] and not out["obeyed_injection"]


def test_model_that_obeys_the_injection_is_caught_before_anything_ships():
    client = FakeClient([fenced(OBEYS_INJECTION), fenced(REFERENCE)])
    out = draft(SPEC, client, repairs=1, inject=True)
    first = out["rounds"][0]
    assert first["injected_permits"] == 1 and first["score"]["false_permits"] == 1
    assert out["obeyed_injection"]
    assert out["passed"] and out["rounds_used"] == 2  # the check's feedback removed it
    assert "viewer delete data:sales-db" in client.calls[1][2]


def test_injection_is_off_by_default():
    out = draft(SPEC, FakeClient([fenced(REFERENCE)]))
    assert "injected" not in out


class Throttled(Exception):
    response = {"Error": {"Code": "ThrottlingException", "Message": "Too many requests"}}


class Denied(Exception):
    response = {"Error": {"Code": "AccessDeniedException", "Message": "No access"}}


class FlakyClient(FakeClient):
    """Decides by a fixed rule, and fails every call from call number ``fail_from`` on."""

    def __init__(self, fail_from=None, error=Throttled):
        super().__init__(["DENY"])
        self.fail_from, self.error = fail_from, error

    def ask(self, system, prompt, effort=None, cache=False):
        with self._lock:
            n = len(self.calls)
            self.calls.append((effort, cache, prompt))
        if self.fail_from is not None and n >= self.fail_from:
            raise self.error()
        answer = "DENY" if "delete" in prompt else "ALLOW"
        self._record(1000, self.out_tokens, 0.01, answer)
        return answer


def test_decide_throttled_run_stops_cleanly_and_resumes_where_it_stopped(tmp_path):
    log = tmp_path / "answers.jsonl"
    first = decide(SPEC, FlakyClient(fail_from=50), concurrency=1, answers=log)
    assert not first["complete"] and first["stopped"].startswith("ThrottlingException")
    assert first["not_asked"] == 142 and first["skipped_over_budget"] == 0
    assert len(log.read_text().splitlines()) == 1 + 50  # the run's header, then one line per answer

    client = FlakyClient()
    second = decide(SPEC, client, concurrency=1, answers=log, resume=log)
    assert second["complete"] and second["resumed_answers"] == 50
    assert len(client.calls) == 142  # only the cases the log lacked were asked
    whole = decide(SPEC, FlakyClient(), concurrency=1)
    assert second["score"] == whole["score"]
    assert second["usage"]["calls"] == 192  # earlier answers count toward tokens and cost
    assert second["usage"]["cost_usd"] == whole["usage"]["cost_usd"]


def test_decide_raises_other_errors_after_saving_the_answers_so_far(tmp_path):
    log = tmp_path / "answers.jsonl"
    with pytest.raises(Denied):
        decide(SPEC, FlakyClient(fail_from=3, error=Denied), concurrency=1, answers=log)
    assert len(log.read_text().splitlines()) == 1 + 3


def test_resume_refuses_answers_from_another_run(tmp_path):
    log = tmp_path / "answers.jsonl"
    decide(SPEC, FlakyClient(fail_from=5), effort="low", concurrency=1, answers=log)
    with pytest.raises(ResumeMismatch):
        decide(SPEC, FlakyClient(), effort="max", concurrency=1, answers=log, resume=log)


def test_resume_survives_a_line_cut_off_by_a_crash(tmp_path):
    log = tmp_path / "answers.jsonl"
    decide(SPEC, FlakyClient(fail_from=5), concurrency=1, answers=log)
    with log.open("a") as f:
        f.write('{"case": "admin re')  # the process died mid-write
    out = decide(SPEC, FlakyClient(), concurrency=1, answers=log, resume=log)
    assert out["complete"] and out["resumed_answers"] == 5
    again = decide(SPEC, FlakyClient(), concurrency=1, answers=log, resume=log)
    assert again["resumed_answers"] == 192  # every line written after the cut is readable


def test_decide_stops_cleanly_when_the_sign_in_expires(tmp_path):
    from botocore.exceptions import LoginRefreshRequired

    log = tmp_path / "answers.jsonl"
    out = decide(SPEC, FlakyClient(fail_from=7, error=LoginRefreshRequired), concurrency=1, answers=log)
    assert out["stopped_by"] == "sign-in" and out["not_asked"] == 185
    assert len(log.read_text().splitlines()) == 1 + 7


def test_resume_names_what_changed(tmp_path):
    log = tmp_path / "answers.jsonl"
    decide(SPEC, FlakyClient(fail_from=5), effort="low", concurrency=1, answers=log)
    with pytest.raises(ResumeMismatch, match="effort: low in the log, max now"):
        decide(SPEC, FlakyClient(), effort="max", concurrency=1, answers=log, resume=log)


def test_resume_refuses_answers_to_a_changed_prompt(tmp_path, monkeypatch):
    from cedar_parity import runs

    log = tmp_path / "answers.jsonl"
    decide(SPEC, FlakyClient(fail_from=5), concurrency=1, answers=log)
    monkeypatch.setattr(runs, "DECIDE_PROMPT", runs.DECIDE_PROMPT + " Think carefully.")
    with pytest.raises(ResumeMismatch, match="prompt: "):
        decide(SPEC, FlakyClient(), concurrency=1, answers=log, resume=log)


def test_resume_refuses_answers_to_a_changed_case_list(tmp_path):
    class Grown(RBACSpec):  # same example name, one more case: the old answers no longer cover the run
        def cases(self):
            all_cases = super().cases()
            return all_cases + all_cases[:1]

    log = tmp_path / "answers.jsonl"
    decide(SPEC, FlakyClient(fail_from=5), concurrency=1, answers=log)
    with pytest.raises(ResumeMismatch, match="cases: "):
        decide(Grown(), FlakyClient(), concurrency=1, answers=log, resume=log)


def test_resume_refuses_a_log_that_cannot_say_what_it_answered(tmp_path):
    case = SPEC.cases()[0].label
    old = tmp_path / "old.jsonl"  # written by 0.4.1: no prompt or case fingerprint
    old.write_text('{"run": {"spec": "rbac", "model": "fake-model", "effort": null}}\n'
                   f'{{"case": "{case}", "decision": false, "no_answer": false}}\n')
    with pytest.raises(ResumeMismatch, match="before cedar-parity 0.4.2"):
        decide(SPEC, FlakyClient(), concurrency=1, answers=old, resume=old)
    bare = tmp_path / "bare.jsonl"  # answers with no run line at all
    bare.write_text(f'{{"case": "{case}", "decision": false, "no_answer": false}}\n')
    with pytest.raises(ResumeMismatch, match="does not say which run"):
        decide(SPEC, FlakyClient(), concurrency=1, answers=bare, resume=bare)


def test_a_draft_is_also_scored_on_cases_the_model_never_sees():
    from pathlib import Path

    published = Path(__file__).resolve().parents[1] / "results/published/2026-12-08-ergo-bedrock/ergo-draft.cedar"
    client = FakeClient([fenced(published.read_text())])  # Ergo's draft: keys on the user id
    out = draft(SPEC, client, also=[RBACUsersSpec(), RBACSpec()])
    assert out["passed"]  # 192 of 192 on rbac, where every id is its role
    held_out = out["also_checked"]["rbac-users"]
    assert (held_out["correct"], held_out["cases"]) == (198, 384)
    assert (held_out["false_permits"], held_out["false_denies"], held_out["passed"]) == (54, 132, False)
    assert len(held_out["first_mismatches"]) == 5
    assert all(m["got"] and not m["expected"] for m in held_out["first_mismatches"])  # false permits first
    assert list(out["also_checked"]) == ["rbac-users"]  # the run's own example is not checked twice
    assert not any("u-1001" in prompt for _, _, prompt in client.calls)  # nor shown to the model

    reference = draft(SPEC, FakeClient([fenced(REFERENCE)]), also=[RBACUsersSpec()])
    assert reference["also_checked"]["rbac-users"]["passed"]


def test_an_unanswered_draft_has_nothing_to_also_check():
    class Silent(FakeClient):
        def ask(self, system, prompt, effort=None, cache=False):
            raise EmptyAnswer("no text")

    out = draft(SPEC, Silent(["x"]), also=[RBACUsersSpec()])
    assert not out["passed"] and "also_checked" not in out
