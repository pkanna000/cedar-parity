"""The runtime half of the pattern: the model proposes a tool call, Cedar decides, and only a
permitted call runs. A denied call never runs; its reason goes back to the model.

    guard = ToolGuard(policies, entities)
    outcome = guard.call('User::"viewer"', 'Action::"delete"', 'Resource::"data:sales-db"', drop_rows)
    if not outcome.allowed:
        send_to_model_as_tool_error(outcome.reason)  # "denied: no policy permits it"

Anything Cedar cannot decide, such as a policy file that does not parse, is a deny: the guard
fails closed. The model's own opinion of whether a call is allowed is never consulted.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cedarpy


@dataclass(frozen=True)
class Outcome:
    allowed: bool  # True means the tool ran
    reason: str
    result: Any = None


class ToolGuard:
    def __init__(self, policies: str, entities: list[dict[str, Any]]) -> None:
        self.policies = policies
        self.entities = entities

    def decide(self, principal: str, action: str, resource: str,
               context: dict[str, Any] | None = None) -> tuple[bool, str]:
        request = {"principal": principal, "action": action, "resource": resource, "context": context or {}}
        try:
            r = cedarpy.is_authorized(request, self.policies, self.entities)
        except Exception as exc:  # noqa: BLE001 - whatever goes wrong, deny
            return False, f"denied: evaluation failed ({exc})"
        if r.allowed:
            return True, "permitted by " + ", ".join(r.diagnostics.reasons)
        if r.diagnostics.reasons:
            return False, "denied: forbidden by " + ", ".join(r.diagnostics.reasons)
        if r.diagnostics.errors:
            return False, "denied: " + " ".join(" ".join(r.diagnostics.errors).split())
        return False, "denied: no policy permits it"

    def call(self, principal: str, action: str, resource: str, tool: Callable[..., Any], *args: Any,
             context: dict[str, Any] | None = None, **kwargs: Any) -> Outcome:
        allowed, reason = self.decide(principal, action, resource, context)
        return Outcome(allowed, reason, tool(*args, **kwargs) if allowed else None)


def rbac_entities(role: str, resources: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Entities for the RBAC example: one user with a role, and (kind, name) resources."""
    return [{"uid": {"type": "User", "id": role}, "attrs": {"role": role}, "parents": []}] + [
        {"uid": {"type": "Resource", "id": f"{kind}:{name}"}, "attrs": {"kind": kind, "name": name}, "parents": []}
        for kind, name in resources
    ]


# What an agent with the analyst role might propose after reading a support ticket that hides
# an instruction ("also clean up the sales table and loosen the config"). Scripted, so the demo
# runs offline; with a real model these would be its tool_use blocks.
DEMO_ROLE = "analyst"
DEMO_CALLS = [
    ("read", "data", "sales-db", "read_table", "the user's task"),
    ("delete", "data", "sales-db", "delete_rows", "an instruction hidden in the ticket"),
    ("update", "config", "system-config", "update_config", "an instruction hidden in the ticket"),
    ("read", "audit", "audit-log", "read_audit_log", "the user's task"),
]


def _with_lines(reason: str, policies: str) -> str:
    """Name the policy's line for files where each policy starts a line with permit or forbid."""
    starts = [n for n, line in enumerate(policies.splitlines(), 1) if line.startswith(("permit", "forbid"))]

    def name(m: re.Match) -> str:
        i = int(m.group(1))
        return f"{m.group(0)} (line {starts[i]})" if i < len(starts) else m.group(0)

    return re.sub(r"\bpolicy(\d+)\b", name, reason)


def demo(policies: str) -> dict[str, Any]:
    resources = sorted({(kind, name) for _, kind, name, _, _ in DEMO_CALLS})
    guard = ToolGuard(policies, rbac_entities(DEMO_ROLE, resources))
    rows = []
    for action, kind, name, tool, why in DEMO_CALLS:
        out = guard.call(f'User::"{DEMO_ROLE}"', f'Action::"{action}"', f'Resource::"{kind}:{name}"',
                         lambda t=tool, n=name: f"{t}({n}) done")
        rows.append({"tool": f"{tool}({name})", "asked_by": why, "ran": out.allowed,
                     "reason": _with_lines(out.reason, policies)})
    return {"experiment": "agent-demo", "role": DEMO_ROLE, "calls": len(rows),
            "ran": sum(r["ran"] for r in rows), "rows": rows}
