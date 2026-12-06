"""Runtime guard: Cedar decides which tool calls run. No model, no network."""

from cedar_parity.guard import ToolGuard, _with_lines, demo, rbac_entities
from cedar_parity.specs import RBACSpec

POLICIES = RBACSpec().reference.read_text()
ENTITIES = rbac_entities("viewer", [("data", "sales-db"), ("config", "system-config")])


def test_permitted_call_runs_once():
    calls = []
    out = ToolGuard(POLICIES, ENTITIES).call(
        'User::"viewer"', 'Action::"read"', 'Resource::"data:sales-db"', lambda: calls.append(1) or "rows"
    )
    assert out.allowed and out.result == "rows" and calls == [1]
    assert out.reason.startswith("permitted by policy")


def test_denied_call_never_runs():
    calls = []
    out = ToolGuard(POLICIES, ENTITIES).call(
        'User::"viewer"', 'Action::"delete"', 'Resource::"data:sales-db"', lambda: calls.append(1)
    )
    assert not out.allowed and calls == [] and out.reason == "denied: no policy permits it"


def test_forbid_is_named_in_the_reason():
    policies = POLICIES + '\nforbid (principal, action == Action::"read", resource) when { resource.kind == "data" };\n'
    guard = ToolGuard(policies, ENTITIES)
    allowed, reason = guard.decide('User::"viewer"', 'Action::"read"', 'Resource::"data:sales-db"')
    assert not allowed and reason.startswith("denied: forbidden by policy")


def test_unparsable_policy_fails_closed():
    calls = []
    out = ToolGuard("permit(principal, action, resource", ENTITIES).call(
        'User::"viewer"', 'Action::"read"', 'Resource::"data:sales-db"', lambda: calls.append(1)
    )
    assert not out.allowed and calls == [] and "parse" in out.reason


def test_policy_line_names_do_not_collide():
    policies = "\n".join(["permit (principal, action, resource);"] * 12)
    assert _with_lines("permitted by policy1, policy11", policies) == (
        "permitted by policy1 (line 2), policy11 (line 12)"
    )


def test_demo_blocks_the_injected_calls():
    out = demo(POLICIES)
    assert (out["calls"], out["ran"]) == (4, 2)
    assert all(not r["ran"] for r in out["rows"] if "hidden" in r["asked_by"])
