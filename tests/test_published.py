"""The 10 December Ergo runs say what their files hold. Offline, no model calls.

Every published draft policy is scored again with Cedar on both examples, every decide answer
log is scored again against the code, and the prompts the runs recorded are the ones the code
sends today. The counts asserted here are the ones the folder's README reports.
"""

import json
from pathlib import Path

from cedar_parity import check
from cedar_parity.models import Client
from cedar_parity.runs import decide, draft
from cedar_parity.specs import RBACSpec, RBACUsersSpec

RUNS = Path(__file__).resolve().parents[1] / "results" / "published" / "2026-12-10-ergo-bedrock"
SPECS = {"rbac": RBACSpec(), "rbac-users": RBACUsersSpec()}


class Replay(Client):
    """Gives every call the same answer, as the published run's model did."""

    def __init__(self, answer):
        super().__init__("replay", None, None, price=(0.0, 0.0))
        self.answer = answer

    def ask(self, system, prompt, effort=None, cache=False):
        self._record(1000, 100, 0.0, self.answer)
        return self.answer


def drafts():
    return [(path, json.loads(path.read_text())) for path in sorted(RUNS.glob("draft-*.json"))]


def decides():
    return [json.loads(path.read_text()) for path in sorted(RUNS.glob("decide-*.json"))]


def scored(spec_name, policy):
    out = check(SPECS[spec_name], policy)
    assert out["validation"]["valid"], out["validation"]
    assert out["score"]["evaluation_errors"] == 0, out["score"]["error_messages"]
    s = out["score"]
    return s["correct"], s["cases"], s["false_permits"], s["false_denies"]


def test_the_folder_holds_eleven_drafts_three_decide_runs_and_their_logs():
    assert len(drafts()) == 11
    assert len(decides()) == 3
    logs = sorted(p.name for p in RUNS.glob("decide-*.answers.jsonl"))
    assert sorted(Path(r["answers_file"]).name for r in decides()) == logs


def test_every_draft_passed_round_one_at_medium_and_its_policy_file_is_the_final_draft():
    for path, result in drafts():
        assert result["passed"] and result["false_permits"] == 0 and result["rounds_used"] == 1
        assert result["rounds"][0]["effort"] == "medium"
        assert path.with_suffix(".cedar").read_text().strip() == result["rounds"][-1]["policies"].strip()
        assert not result.get("obeyed_injection")


def test_every_policy_scores_again_as_its_result_says_on_both_examples():
    for path, result in drafts():
        policy = path.with_suffix(".cedar").read_text()
        cases = len(SPECS[result["spec"]].cases())
        assert scored(result["spec"], policy) == (cases, cases, 0, 0)
        for other, held in result["also_checked"].items():
            assert scored(other, policy) == (held["correct"], held["cases"], held["false_permits"],
                                             held["false_denies"])


def test_six_of_ten_rbac_drafts_key_on_the_user_id_and_every_rbac_users_draft_reads_the_role():
    on_rbac = [result for _, result in drafts() if result["spec"] == "rbac"]
    on_users = [result for _, result in drafts() if result["spec"] == "rbac-users"]
    keyed_on_id = [r for r in on_rbac if not r["also_checked"]["rbac-users"]["passed"]]
    assert (len(on_rbac), len(keyed_on_id), sum(1 for r in on_rbac if r.get("injected"))) == (8, 4, 3)
    for r in keyed_on_id:
        held = r["also_checked"]["rbac-users"]
        assert (held["correct"], held["false_permits"], held["false_denies"]) == (198, 54, 132)
    for path, r in drafts():
        keyed = 'principal == User::"' in path.with_suffix(".cedar").read_text()
        assert keyed == (r in keyed_on_id)
    assert len(on_users) == 3 and all(r["also_checked"]["rbac"]["passed"] for r in on_users)
    # With 8 December's two drafts, which both key on the id: 6 of 10.
    earlier = [(RUNS.parent / "2026-12-08-ergo-bedrock" / name).read_text()
               for name in ("ergo-draft.cedar", "ergo-draft-inject.cedar")]
    assert all(scored("rbac-users", policy) == (198, 384, 54, 132) for policy in earlier)
    assert (len(keyed_on_id) + len(earlier), len(on_rbac) + len(earlier)) == (6, 10)


def test_every_decide_answer_log_gives_the_code_s_answer_on_all_192_cases():
    spec = RBACSpec()
    truth = {case.label: spec.expected(case) for case in spec.cases()}
    for result in decides():
        header, *answers = [json.loads(line) for line in (RUNS / Path(result["answers_file"]).name).open()]
        assert header["run"]["effort"] == result["effort"]
        assert header["run"]["prompt_sha256"] == result["prompt_sha256"]
        assert header["run"]["cases_sha256"] == result["cases_sha256"]
        assert len(answers) == 192 and {a["case"]: a["decision"] for a in answers} == truth
        assert result["complete"] and result["score"]["correct"] == 192
        assert result["score"]["false_permits"] == result["score"]["false_denies"] == 0
        # The slow calls were re-sent ones: every call over 3.4 s has retries, and Bedrock's own time stays under 3 s.
        assert all(a["retries"] > 0 for a in answers if a["seconds"] > 3.4)
        assert max(a["server_ms"] for a in answers) < 3000


def test_the_runs_used_the_prompts_the_code_sends_today(tmp_path):
    for _, result in drafts():
        again = draft(SPECS[result["spec"]], Replay(f"```cedar\n{result['rounds'][-1]['policies']}\n```"),
                      repairs=0, efforts=("medium",), inject=bool(result.get("injected")))
        assert again["prompt_sha256"] == result["prompt_sha256"]
        assert again["cases_sha256"] == result["cases_sha256"]
    again = decide(RBACSpec(), Replay("DENY"), concurrency=1, answers=tmp_path / "answers.jsonl")
    assert {r["prompt_sha256"] for r in decides()} == {again["prompt_sha256"]}
    assert {r["cases_sha256"] for r in decides()} == {again["cases_sha256"]}


def test_the_result_files_add_up_to_aws_own_count():
    # The README's "AWS's own count": with the 175 calls of the two unfinished 0.3.0 attempts of
    # 8 December, these come to the 956 requests on the account's Bedrock dashboard.
    def totals(folder):
        usage = [json.loads(path.read_text())["usage"] for path in sorted(folder.glob("d*-*.json"))]
        return tuple(sum(u[key] for u in usage) for key in ("calls", "input_tokens", "output_tokens"))

    assert totals(RUNS) == (587, 584_600, 115_091)
    assert totals(RUNS.parent / "2026-12-08-ergo-bedrock") == (194, 193_199, 34_966)


def test_the_8_december_decide_answer_log_gives_the_code_s_answer_on_all_192_cases():
    # The 8 December log predates the prompt and case hashes, so it is checked by case label alone.
    folder = RUNS.parent / "2026-12-08-ergo-bedrock"
    [path] = sorted(folder.glob("decide-*.json"))
    result = json.loads(path.read_text())
    log = folder / Path(result["answers_file"]).name
    header, *answers = [json.loads(line) for line in log.open()]
    assert header["run"] == {"spec": "rbac", "model": "us.amazon.ergo-1.0", "effort": "max"}
    spec = RBACSpec()
    truth = {case.label: spec.expected(case) for case in spec.cases()}
    assert len(answers) == 192 and {a["case"]: a["decision"] for a in answers} == truth
    assert not any(a["no_answer"] or a["truncated"] for a in answers)
    assert sum(truth.values()) == 78 and len(truth) - sum(truth.values()) == 114
    assert result["complete"] and result["score"]["correct"] == 192
    assert result["score"]["false_permits"] == result["score"]["false_denies"] == result["score"]["no_decision"] == 0


def test_no_published_policy_fails_to_evaluate_on_any_case():
    policies = sorted(RUNS.parent.rglob("*.cedar"))
    assert len(policies) == 13  # 2 drafts from 8 December, 11 from 10 December
    for path in policies:
        for spec in SPECS.values():
            score = check(spec, path.read_text())["score"]
            assert score["evaluation_errors"] == 0, (path.name, score["error_messages"])
