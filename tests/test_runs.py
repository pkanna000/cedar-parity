"""Draft and decide flows with a scripted fake model: no network."""

from cedar_oracle.examples import RBACSpec
from cedar_oracle.models import Client
from cedar_oracle.runs import decide, draft

SPEC = RBACSpec()
REFERENCE = SPEC.reference.read_text()


class FakeClient(Client):
    def __init__(self, answers):
        super().__init__("fake-model", 1000, None, price=(1.0, 3.0))
        self.answers = list(answers)
        self.prompts = []

    def ask(self, system, prompt):
        self.prompts.append(prompt)
        self.meter.add(1000, 500, 0.01)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


def test_draft_passes_first_time():
    out = draft(SPEC, FakeClient([f"```cedar\n{REFERENCE}\n```"]))
    assert out["passed"] and out["rounds_used"] == 1
    assert out["usage"]["cost_usd"] == round(1000 / 1e6 * 1 + 500 / 1e6 * 3, 4)


def test_draft_repairs_with_oracle_feedback():
    wrong = REFERENCE.replace('resource.name == "*-read-only"', 'resource.name like "*-read-only"')
    client = FakeClient([f"```cedar\n{wrong}\n```", f"```cedar\n{REFERENCE}\n```"])
    out = draft(SPEC, client, repairs=1)
    assert out["passed"] and out["rounds_used"] == 2
    assert "report-read-only" in client.prompts[1]  # the mismatch was fed back


def test_draft_reports_failure_after_repairs():
    out = draft(SPEC, FakeClient(["permit(principal, action, resource);"]), repairs=1)
    assert not out["passed"]
    assert out["rounds"][-1]["score"]["false_permits"] > 0


def test_decide_always_allow_is_scored_as_false_permits():
    out = decide(SPEC, FakeClient(["ALLOW"]))
    assert out["score"]["false_permits"] == sum(not SPEC.oracle(c) for c in SPEC.cases())
