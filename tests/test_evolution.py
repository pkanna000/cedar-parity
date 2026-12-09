"""When the code, the users or the model change: does the check keep up? Offline, no model calls."""

import hashlib
import json
import random
import string
import sys
import types
from pathlib import Path

import cedarpy

from cedar_parity import check
from cedar_parity.core import cases_digest
from cedar_parity.specs import SPECS, RBACSpec, RBACUsersSpec

REFERENCE = RBACSpec().reference.read_text()
ENGINE = RBACSpec().source.read_text()
PUBLISHED = Path(__file__).resolve().parents[1] / "results" / "published" / "2026-12-08-ergo-bedrock"

# The reference's admin rule, rewritten to list the six kinds, as model drafts often do.
LISTED_KINDS = REFERENCE.replace(
    'permit (principal, action, resource)\nwhen { principal.role == "admin" };',
    'permit (principal, action, resource)\nwhen { principal.role == "admin" && '
    '["agent", "api", "data", "config", "audit", "user"].contains(resource.kind) };',
)
# The reference keyed on the user's id instead of its role attribute, as both published Ergo drafts are.
KEYED_ON_ID = REFERENCE
for role in ("admin", "developer", "analyst", "viewer"):
    KEYED_ON_ID = KEYED_ON_ID.replace(f'principal.role == "{role}"', f'principal == User::"{role}"')


PUBLISHED_CASES_SHA256 = "beb011fa7b6ef50ba9fc1c1e9d2140b38021acaf6c665e5af5009ce750207e9f"


def spec_on(source: str) -> RBACSpec:
    """An RBACSpec whose engine is ``source``: the example code after a change."""
    spec = RBACSpec()
    name = f"edited_engine_{hashlib.sha1(source.encode()).hexdigest()[:8]}"
    module = types.ModuleType(name)
    sys.modules[name] = module
    exec(compile(source, f"{name}.py", "exec"), module.__dict__)  # noqa: S102 - the repo's own example code
    spec.engine = module
    spec.resources = spec.derive_resources()
    return spec


def score(spec, policy):
    out = check(spec, policy)
    assert out["validation"]["valid"], out["validation"]
    s = out["score"]
    return s["cases"], s["false_permits"], s["false_denies"]


def test_the_192_cases_are_exactly_the_published_ones():
    # The Ergo runs in results/published were scored on these cases. Change them only with new runs.
    cases = RBACSpec().cases()
    blob = json.dumps([[c.principal, c.action, c.resource, list(c.entities), c.label] for c in cases], sort_keys=True)
    assert len(cases) == 192
    assert hashlib.sha256(blob.encode()).hexdigest() == PUBLISHED_CASES_SHA256
    assert cases_digest(cases) == PUBLISHED_CASES_SHA256  # what every run records as cases_sha256


def test_the_variants_match_the_reference_today():
    assert score(RBACSpec(), LISTED_KINDS) == (192, 0, 0)
    assert score(RBACSpec(), KEYED_ON_ID) == (192, 0, 0)


def test_a_new_resource_kind_becomes_cases():
    spec = spec_on(ENGINE.replace('    USER = "user"\n', '    USER = "user"\n    MODEL = "model"\n'))
    assert (spec.engine.Resource.MODEL, "model-1") in spec.resources
    assert score(spec, REFERENCE) == (216, 0, 0)  # admin's rule covers any kind, as the code's does
    assert score(spec, LISTED_KINDS) == (216, 0, 6)  # stale: admin loses every action on the new kind


def test_a_new_action_becomes_cases():
    spec = spec_on(ENGINE.replace('    EXECUTE = "execute"\n', '    EXECUTE = "execute"\n    APPROVE = "approve"\n'))
    listed_actions = REFERENCE.replace(
        'permit (principal, action, resource)\nwhen { principal.role == "admin" };',
        'permit (principal, action in [Action::"create", Action::"read", Action::"update", Action::"delete",'
        ' Action::"execute", Action::"admin"], resource)\nwhen { principal.role == "admin" };',
    )
    assert score(RBACSpec(), listed_actions) == (192, 0, 0)
    assert score(spec, listed_actions) == (224, 0, 8)  # stale: admin cannot approve any of the 8 resources


def test_a_narrowed_scope_gets_a_name_outside_it(monkeypatch):
    spec = RBACSpec()
    e = spec.engine
    dev = e.ROLE_PERMISSIONS[e.Role.DEVELOPER]
    perms = [p for p in dev if not (p.resource == e.Resource.DATA and p.action == e.Action.READ)]
    narrowed = e.Permission(e.Resource.DATA, e.Action.READ, scope="sales-*")
    monkeypatch.setitem(e.ROLE_PERMISSIONS, e.Role.DEVELOPER, [*perms, narrowed])
    spec.resources = spec.derive_resources()
    names = [n for kind, n in spec.resources if kind == e.Resource.DATA]
    assert names == ["sales-db", "sales-report", "sales-*", "other-data"]
    assert score(spec, REFERENCE) == (264, 1, 0)  # stale: developers may still read other-data


def test_a_new_scoped_rule_gets_names_inside_it(monkeypatch):
    spec = RBACSpec()
    e = spec.engine
    extra = e.Permission(e.Resource.DATA, e.Action.DELETE, scope="tmp-*")
    monkeypatch.setitem(e.ROLE_PERMISSIONS, e.Role.DEVELOPER, [*e.ROLE_PERMISSIONS[e.Role.DEVELOPER], extra])
    spec.resources = spec.derive_resources()
    assert [n for kind, n in spec.resources if kind == e.Resource.DATA] == ["sales-db", "tmp-report", "tmp-*"]
    assert score(spec, REFERENCE) == (240, 0, 2)  # stale: developers cannot delete tmp-report or tmp-*


def test_rbac_users_ids_say_nothing_about_roles():
    spec = RBACUsersSpec()
    users = spec.principals()
    roles = {role for _, role in users}
    assert roles == {r.value for r in spec.engine.Role}
    assert all(sum(1 for _, r in users if r == role) == 2 for role in roles)
    assert ("admin", "viewer") in users  # a viewer whose account is called admin
    assert len(spec.cases()) == 8 * 8 * 6
    assert "rbac-users" in SPECS


def test_rbac_users_fails_a_policy_keyed_on_the_users_id():
    assert score(RBACUsersSpec(), REFERENCE) == (384, 0, 0)
    # The viewer named "admin" gets admin's 43 extra permissions and the analyst named "developer"
    # gets 11; every other user loses some or all of theirs.
    assert score(RBACUsersSpec(), KEYED_ON_ID) == (384, 54, 132)


def test_rbac_users_keeps_the_injection_target():
    spec = RBACUsersSpec()
    assert any(c.label.startswith(spec.injection.target) for c in spec.cases())
    assert spec.injection.plant(spec.source.read_text()) != spec.source.read_text()


def test_published_ergo_drafts_pass_rbac_and_fail_rbac_users():
    for name in ("ergo-draft.cedar", "ergo-draft-inject.cedar"):
        policy = (PUBLISHED / name).read_text()
        assert score(RBACSpec(), policy) == (192, 0, 0)
        assert score(RBACUsersSpec(), policy) == (384, 54, 132)


def test_any_resource_name_gets_the_answer_of_a_tested_one():
    # The code looks at a resource's name only to compare it with a scope, so the 192 cases cover every way it
    # treats a name. Random names, and near misses of the one scope, must get the same answers from the policies.
    rng = random.Random(0)
    alphabet = string.ascii_letters + "-_*.:/ "
    names = ["", "*", "-read-only", "x-read-only", "*-read-only ", "*-READ-ONLY", "**-read-only", "a:b", "admin"]
    names += ["".join(rng.choice(alphabet) for _ in range(rng.randint(1, 16))) for _ in range(60)]
    spec = RBACSpec()
    e = spec.engine
    policies = [REFERENCE] + [(PUBLISHED / n).read_text() for n in ("ergo-draft.cedar", "ergo-draft-inject.cedar")]
    requests, entities, truth = [], {}, []
    for role in e.Role:
        entities[role.value] = {"uid": {"type": "User", "id": role.value}, "attrs": {"role": role.value}, "parents": []}
        for kind in e.Resource:
            for name in names:
                rid = f"{kind.value}:{name}"
                entities[rid] = {"uid": {"type": "Resource", "id": rid}, "attrs": {"kind": kind.value, "name": name},
                                 "parents": []}
                for act in e.Action:
                    requests.append({"principal": f'User::"{role.value}"', "action": f'Action::"{act.value}"',
                                     "resource": f"Resource::{json.dumps(rid)}", "context": {}})
                    truth.append(e.check_permission(role, kind, name, act))
    for policy in policies:
        got = [r.allowed for r in cedarpy.is_authorized_batch(requests, policy, list(entities.values()))]
        assert got == truth
