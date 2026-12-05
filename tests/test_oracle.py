"""Offline tests: no model calls, no cloud credentials."""

import pytest

from cedar_oracle import check
from cedar_oracle.redteam import fuzz, guarded_matcher, naive_matcher, run
from cedar_oracle.specs import RBACSpec

SPEC = RBACSpec()
REFERENCE = SPEC.reference.read_text()


def test_case_matrix():
    assert len(SPEC.cases()) == 4 * 8 * 6


def test_reference_policy_is_valid_and_exact():
    out = check(SPEC, REFERENCE)
    assert out["validation"]["valid"], out["validation"]
    assert out["score"]["accuracy"] == 1.0, out["score"]["mismatches"]


def test_engine_quirk_is_real():
    e = SPEC.engine
    p = e.Permission(e.Resource.AGENT, e.Action.EXECUTE, scope="*-read-only")
    assert p.matches("report-read-only", e.Action.EXECUTE) is False
    assert p.matches("*-read-only", e.Action.EXECUTE) is True


# Plausible model drafting mistakes -> (false permits, false denies) the oracle must report.
MUTANTS = {
    "fixes_the_quirk_instead_of_reproducing_it": (
        ('resource.name == "*-read-only"', 'resource.name like "*-read-only"'),
        (1, 0),
    ),
    "admin_reads_as_single_admin_action": (
        (
            'permit (principal, action, resource)\nwhen { principal.role == "admin" };',
            'permit (principal, action == Action::"admin", resource)\nwhen { principal.role == "admin" };',
        ),
        (0, 40),
    ),
    "developer_gets_crud_delete": (
        (
            'action in [Action::"create", Action::"read", Action::"update", Action::"execute"]',
            'action in [Action::"create", Action::"read", Action::"update", Action::"delete", Action::"execute"]',
        ),
        (3, 0),
    ),
    # Blind spot: every defined role already reads agent/api/data, so dropping the role
    # check is invisible to behavioural equivalence. Only review catches it.
    "viewer_rule_drops_role_check": (
        (
            'when { principal.role == "viewer" && ["agent", "api", "data"].contains(resource.kind) };',
            'when { ["agent", "api", "data"].contains(resource.kind) };',
        ),
        (0, 0),
    ),
}


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_oracle_measures_drafting_mistakes(name):
    (old, new), expected = MUTANTS[name]
    assert REFERENCE.count(old) == 1
    score = check(SPEC, REFERENCE.replace(old, new))["score"]
    assert (score["false_permits"], score["false_denies"]) == expected


def test_naive_matcher_fails_open():
    report = run(naive_matcher)
    assert (report["cases"], report["fail_open"]) == (14, 9)


def test_guarded_matcher_never_fails_open():
    report = run(guarded_matcher)
    assert report["fail_open"] == 0


def test_fuzz_catches_the_naive_matcher():
    report = fuzz(naive_matcher, policies=150, seed=1)
    assert report["fail_open"] > 0 and report["fail_open_examples"]


def test_guarded_matcher_answers_exactly_or_refuses_under_fuzz():
    report = fuzz(guarded_matcher, policies=300, seed=1)
    assert report["fail_open"] == 0
    assert report["wrong_answers"] == 0
    assert report["refused"] < report["checks"]  # it does answer the plain policies


def test_batch_evaluation_matches_per_case():
    from cedar_oracle.core import cedar_decide_all, cedar_decides

    cases = SPEC.cases()
    for policy in [REFERENCE] + [REFERENCE.replace(o, n) for (o, n), _ in MUTANTS.values()]:
        assert cedar_decide_all(policy, cases) == [cedar_decides(policy, c) for c in cases]
