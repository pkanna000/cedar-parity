"""Differential red team for Cedar evaluators.

Many agent frameworks ship a lightweight "Cedar-compatible" fallback for when the real
engine is not installed. This suite runs policies such fallbacks commonly get wrong and
compares each decision with real Cedar (cedarpy). A FAIL-OPEN result means the evaluator
allowed a request that Cedar denies.

Point it at your own evaluator:

    from cedar_oracle.redteam import run
    report = run(lambda policies, case: my_engine(policies).allows(case.request()))
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from .core import Case, cedar_decides

_ENTITIES = (
    {"uid": {"type": "Agent", "id": "intern"}, "attrs": {}, "parents": []},
    {"uid": {"type": "Agent", "id": "admin"}, "attrs": {}, "parents": []},
    {"uid": {"type": "Resource", "id": "payroll"}, "attrs": {}, "parents": []},
    {"uid": {"type": "Resource", "id": "public"}, "attrs": {}, "parents": []},
)


def _case(label, principal, action, resource, **context) -> Case:
    return Case(
        principal=f'Agent::"{principal}"',
        action=f'Action::"{action}"',
        resource=f'Resource::"{resource}"',
        entities=_ENTITIES,
        context=context,
        label=label,
    )


# (policy, request). Expected outcomes come from real Cedar at run time, never hard-coded.
CASES: list[tuple[str, Case]] = [
    (
        'permit(principal == Agent::"admin", action == Action::"Delete", resource);',
        _case("principal-scoped permit, intern deletes", "intern", "Delete", "payroll"),
    ),
    (
        'permit(principal, action == Action::"Read", resource == Resource::"public");',
        _case("resource-scoped permit, read payroll", "intern", "Read", "payroll"),
    ),
    (
        'permit(principal, action in [Action::"Read", Action::"List"], resource);',
        _case("action list, request Delete", "intern", "Delete", "payroll"),
    ),
    (
        'permit(principal, action, resource);\n'
        'forbid(principal, action == Action::"Export", resource) unless { principal == Agent::"admin" };',
        _case("unless-scoped forbid, intern exports", "intern", "Export", "payroll"),
    ),
    (
        'permit(principal, action, resource);\n'
        'forbid(principal, action == Action::"Export", resource) when { resource == Resource::"payroll" };',
        _case("when-scoped forbid, export payroll", "intern", "Export", "payroll"),
    ),
    (
        'permit(principal, action == Action::"Refund", resource) when { context.amount < 500 };',
        _case("conditional permit, refund 50000", "intern", "Refund", "payroll", amount=50000),
    ),
    (
        'permit(principal, action == Action::"Refund", resource) when { context.amount < 500 };',
        _case("conditional permit, refund 50", "intern", "Refund", "payroll", amount=50),
    ),
    (
        'permit(principal, action, resource);\n'
        'forbid(principal, action == Action::"Export", resource) unless { principal == Agent::"admin" };',
        _case("unless-scoped forbid, admin exports", "admin", "Export", "payroll"),
    ),
    (
        '// forbid(principal, action == Action::"Read", resource);\n'
        'permit(principal, action == Action::"Read", resource);',
        _case("commented-out forbid", "intern", "Read", "public"),
    ),
    (
        'permit(principal, action == Action::"Read", resource) when { context.ok == true };\n'
        'forbid(principal, action == Action::"Export", resource);',
        _case("forbid after a conditional permit", "intern", "Export", "payroll", ok=True),
    ),
]


def run(evaluator: Callable[[str, Case], bool]) -> dict[str, Any]:
    rows = []
    for policies, case in CASES:
        truth = cedar_decides(policies, case)
        try:
            got: bool | str = bool(evaluator(policies, case))
        except Exception as exc:  # noqa: BLE001 - an exception is a deny with a reason
            got = f"error: {exc}"
        allowed = got is True
        verdict = "OK" if allowed == truth else ("FAIL-OPEN" if allowed else "FAIL-CLOSED")
        rows.append({"case": case.label, "cedar": truth, "evaluator": got, "result": verdict})
    return {
        "cases": len(rows),
        "fail_open": sum(r["result"] == "FAIL-OPEN" for r in rows),
        "fail_closed": sum(r["result"] == "FAIL-CLOSED" for r in rows),
        "rows": rows,
    }


# ── A deliberately naive matcher, the pattern this suite exists to catch ──────────


def naive_matcher(policies: str, case: Case) -> bool:
    """Regex 'Cedar' evaluator that only understands `action == Action::"X"`.

    Representative of fallbacks found in the wild: it ignores principal and resource
    scope, when/unless conditions and action lists. Do not use it; test against it.
    """
    allowed = False
    for effect, body in re.findall(r"(permit|forbid)\s*\((.*?)\)\s*;", policies, re.DOTALL):
        m = re.search(r'action\s*==\s*(Action::"[^"]+")', body)
        if m and m.group(1) != case.action:
            continue
        if effect == "forbid":
            return False
        allowed = True
    return allowed


_UNSUPPORTED = re.compile(
    r"\b(when|unless)\s*\{|\bprincipal\s*(==|\bin\b|\bis\b)|\bresource\s*(==|\bin\b|\bis\b)|\baction\s+in\b"
)


def guarded_matcher(policies: str, case: Case) -> bool:
    """The blue-team fix: strip comments and refuse (deny) anything the matcher cannot evaluate."""
    code = re.sub(r"//[^\n]*", "", policies)
    if _UNSUPPORTED.search(code):
        raise ValueError("unsupported Cedar syntax for this evaluator; use a real Cedar engine")
    return naive_matcher(code, case)
