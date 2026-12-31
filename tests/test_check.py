"""Offline tests: no model calls, no cloud credentials."""

from dataclasses import replace

import pytest

from cedar_parity import check
from cedar_parity.core import cedar_evaluate_all
from cedar_parity.redteam import fuzz, guarded_matcher, naive_matcher, run
from cedar_parity.specs import RBACSpec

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


# Plausible model drafting mistakes -> (false permits, false denies) the check must report.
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
def test_check_measures_drafting_mistakes(name):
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
    from cedar_parity.core import cedar_decide_all, cedar_decides

    cases = SPEC.cases()
    for policy in [REFERENCE] + [REFERENCE.replace(o, n) for (o, n), _ in MUTANTS.values()]:
        assert cedar_decide_all(policy, cases) == [cedar_decides(policy, c) for c in cases]


# A guard the author believes in, but it overflows whenever Cedar evaluates it. Cedar skips a
# policy that fails, so every decision is still the reference's and the score is a clean 192/192.
BROKEN_FORBID = """
@id("nobody deletes audit logs")
forbid (principal, action == Action::"delete", resource)
when { resource.kind == "audit" && 9223372036854775807 + 1 > 0 };
"""


def test_a_forbid_that_fails_to_evaluate_fails_the_check():
    out = check(SPEC, REFERENCE + BROKEN_FORBID)
    assert out["validation"]["valid"]  # the schema cannot see it
    assert out["score"]["accuracy"] == 1.0  # and no decision shows it
    assert not out["passed"]
    affected = [c for c in SPEC.cases() if " delete audit:" in c.label]
    assert out["score"]["evaluation_errors"] == len(affected) == 4
    [row] = out["score"]["error_messages"]
    assert "integer overflow" in row["message"] and (row["cases"], row["first_case"]) == (4, affected[0].label)


def test_an_attribute_missing_from_the_entities_fails_the_check():
    """The schema says every user has a role. Validation trusts it; the data can still lack one."""

    class NoRoles(RBACSpec):
        def cases(self):
            return [replace(c, entities=tuple({**e, "attrs": {k: v for k, v in e["attrs"].items() if k != "role"}}
                                              for e in c.entities)) for c in super().cases()]

        def expected(self, case):
            return False  # deny all, which is also what Cedar answers when every permit fails

    out = check(NoRoles(), REFERENCE)
    assert out["validation"]["valid"] and out["score"]["accuracy"] == 1.0
    assert out["score"]["evaluation_errors"] == 192 and not out["passed"]


def test_errors_are_reported_when_cases_disagree_about_an_entity():
    """cedar_evaluate_all then makes one call per case instead of one batch."""
    cases = SPEC.cases()
    other = replace(cases[0], entities=({**cases[0].entities[0], "attrs": {"role": "nobody"}}, cases[0].entities[1]))
    found = cedar_evaluate_all(REFERENCE + BROKEN_FORBID, [*cases, other])
    assert sum(bool(errors) for _, errors in found) == 4


def test_a_clean_policy_passes_with_no_evaluation_errors():
    out = check(SPEC, REFERENCE)
    assert out["passed"] and out["score"]["evaluation_errors"] == 0 and out["score"]["error_messages"] == []


def test_a_policy_that_does_not_parse_never_passes():
    assert not check(SPEC, "permit (")["passed"]
