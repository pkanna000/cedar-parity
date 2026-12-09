"""Mutation test of the check: change the Python rules the way real code changes, keep each published
policy as it was, and see whether the check notices that the policy has gone stale.

Offline, no model calls. From a checkout with the package installed (pip install -e .):

    python scripts/mutate_code.py derived > results/published/2026-12-09-offline-checks/mutate-derived.json
    python scripts/mutate_code.py hand > results/published/2026-12-09-offline-checks/mutate-hand.json

156 edits to the example's engine.py, in three groups:

A. 144 single-permission toggles: every role x resource kind x action, granted if absent, removed if present.
B. 6 scope edits: fix the *-read-only wildcard bug, add or narrow scoped rules.
C. 6 vocabulary edits: a new role, a new action, a new resource kind, a renamed role.

For each edit and each policy (the reference and Ergo's two drafts), "stale" means the old policy now
disagrees with the edited code somewhere in the whole input space (every role, kind and action in the
edited code, with names that exercise every scope), and "caught" means the check's own cases show at least
one mismatch. "hand" builds the cases from the 8 resources hand-written in 0.3.1; "derived" reads them
from the code, as 0.4.0 and later do.
"""

from __future__ import annotations

import copy
import fnmatch
import json
import platform
import sys
import types
from collections.abc import Callable, Iterator
from importlib import metadata
from pathlib import Path

import cedarpy

from cedar_parity import __version__, core
from cedar_parity.specs import RBACSpec

REPO = Path(__file__).resolve().parents[1]
PUBLISHED = REPO / "results" / "published" / "2026-12-08-ergo-bedrock"
ENGINE = REPO / "src" / "cedar_parity" / "examples" / "rbac" / "engine.py"
HAND = [("AGENT", "billing-agent"), ("AGENT", "report-read-only"), ("AGENT", "*-read-only"), ("API", "customer-api"),
        ("DATA", "sales-db"), ("CONFIG", "system-config"), ("AUDIT", "audit-log"), ("USER", "user-directory")]
_loaded = [0]


def policies() -> dict[str, str]:
    return {"reference": (REPO / "src/cedar_parity/examples/rbac/policies/rbac.cedar").read_text(),
            "ergo": (PUBLISHED / "ergo-draft.cedar").read_text(),
            "ergo_inject": (PUBLISHED / "ergo-draft-inject.cedar").read_text()}


def make_spec(mode: str, src: str | None = None, patch: Callable | None = None) -> RBACSpec:
    """A fresh RBACSpec on a fresh copy of the engine, edited by ``src`` or ``patch``."""
    spec = RBACSpec()
    _loaded[0] += 1
    module = types.ModuleType(f"mut_engine_{_loaded[0]}")
    sys.modules[module.__name__] = module
    exec(compile(src if src is not None else ENGINE.read_text(), f"{module.__name__}.py", "exec"), module.__dict__)
    spec.engine = module
    if patch:
        patch(module)
    if mode == "derived":
        spec.resources = spec.derive_resources()
    else:
        spec.resources = [(getattr(module.Resource, k), n) for k, n in HAND]
    return spec


def probe_names(e) -> list[str]:
    names = {"billing-agent", "report-read-only", "*-read-only", "customer-api", "sales-db", "system-config",
             "audit-log", "user-directory", "x", "hr-db", "public-config", "tmp-report", "report-x"}
    for perms in e.ROLE_PERMISSIONS.values():
        for p in perms:
            if p.scope != "*":
                names |= {p.scope, p.scope.replace("*", "report"), p.scope.replace("*", "")}
    return sorted(names)


def full_domain(e) -> list[tuple]:
    return [(r, k, n, a) for r in e.Role for k in e.Resource for n in probe_names(e) for a in e.Action]


def cedar_on(policy: str, reqs: list[tuple]) -> list[bool]:
    entities, batch = {}, []
    for r, k, n, a in reqs:
        rid = f"{k.value}:{n}"
        entities[("User", r.value)] = {"uid": {"type": "User", "id": r.value}, "attrs": {"role": r.value},
                                       "parents": []}
        entities[("Resource", rid)] = {"uid": {"type": "Resource", "id": rid},
                                       "attrs": {"kind": k.value, "name": n}, "parents": []}
        batch.append({"principal": f'User::"{r.value}"', "action": f'Action::"{a.value}"',
                      "resource": f'Resource::"{rid}"', "context": {}})
    return [x.allowed for x in cedarpy.is_authorized_batch(batch, policy, list(entities.values()))]


def toggle(role: str, kind: str, action: str) -> Callable:
    def patch(e):
        perms = e.ROLE_PERMISSIONS
        r, k, a = e.Role[role], e.Resource[kind], e.Action[action]
        new = copy.copy(perms[r])
        hit = [p for p in new if p.resource == k and p.action == a and p.scope == "*"]
        if hit:
            new.remove(hit[0])
        else:
            new.append(e.Permission(k, a))
        e.ROLE_PERMISSIONS = {**perms, r: new}
    return patch


def scoped(role: str, kind: str, action: str, scope: str, replace_existing: bool = False) -> Callable:
    def patch(e):
        r, k, a = e.Role[role], e.Resource[kind], e.Action[action]
        perms = [p for p in e.ROLE_PERMISSIONS[r] if not (replace_existing and p.resource == k and p.action == a)]
        e.ROLE_PERMISSIONS = {**e.ROLE_PERMISSIONS, r: perms + [e.Permission(k, a, scope=scope)]}
    return patch


def fix_wildcard(e) -> None:
    def matches(self, resource, action):
        if self.action != action and self.action != e.Action.ADMIN:
            return False
        return fnmatch.fnmatchcase(resource, self.scope)
    e.Permission.matches = matches


def edit(old: str, new: str) -> str:
    source = ENGINE.read_text()
    assert old in source, old
    return source.replace(old, new, 1)


def mutants() -> Iterator[tuple[str, str, str | None, Callable | None]]:
    """(group, description, edited source or None, patch or None) for all 156 edits."""
    for role in ["ADMIN", "DEVELOPER", "ANALYST", "VIEWER"]:
        for kind in ["AGENT", "API", "DATA", "CONFIG", "AUDIT", "USER"]:
            for action in ["CREATE", "READ", "UPDATE", "DELETE", "EXECUTE", "ADMIN"]:
                yield "A", f"toggle {role.lower()} {action.lower()} {kind.lower()}", None, toggle(role, kind, action)
    yield from [
        ("B", "fix the leading-wildcard bug (analyst may run every *-read-only agent)", None, fix_wildcard),
        ("B", "analyst execute scope becomes report-* (a working trailing wildcard)", None,
         scoped("ANALYST", "AGENT", "EXECUTE", "report-*", True)),
        ("B", "add developer delete on data named tmp-*", None, scoped("DEVELOPER", "DATA", "DELETE", "tmp-*")),
        ("B", "add viewer read on the config named public-config", None,
         scoped("VIEWER", "CONFIG", "READ", "public-config")),
        ("B", "narrow developer read on data to sales-*", None, scoped("DEVELOPER", "DATA", "READ", "sales-*", True)),
        ("B", "narrow viewer read on agents to public-*", None, scoped("VIEWER", "AGENT", "READ", "public-*", True)),
    ]
    new_action = ('    EXECUTE = "execute"\n    ADMIN = "admin"\n',
                  '    EXECUTE = "execute"\n    APPROVE = "approve"\n    ADMIN = "admin"\n')
    new_kind = ('    USER = "user"\n', '    USER = "user"\n    MODEL = "model"\n')
    yield from [
        ("C", "add a role, auditor, who reads audit logs",
         edit('    VIEWER = "viewer"  # Read-only access, no execution\n',
              '    VIEWER = "viewer"  # Read-only access, no execution\n    AUDITOR = "auditor"\n').replace(
             "    Role.VIEWER: [\n",
             "    Role.AUDITOR: [Permission(Resource.AUDIT, Action.READ)],\n    Role.VIEWER: [\n", 1), None),
        ("C", "add an action, approve (admin gets it automatically)", edit(*new_action), None),
        ("C", "add an action, approve, and let developers approve agents", edit(*new_action).replace(
            "        Permission(Resource.AGENT, Action.EXECUTE),\n",
            "        Permission(Resource.AGENT, Action.EXECUTE),\n"
            "        Permission(Resource.AGENT, Action.APPROVE),\n", 1), None),
        ("C", "add a kind, model (admin gets it automatically)", edit(*new_kind), None),
        ("C", "add a kind, model, and let developers read it", edit(*new_kind).replace(
            "        Permission(Resource.AUDIT, Action.READ),\n    ],\n    Role.ANALYST",
            "        Permission(Resource.AUDIT, Action.READ),\n        Permission(Resource.MODEL, Action.READ),\n"
            "    ],\n    Role.ANALYST", 1), None),
        ("C", "rename the viewer role to reader", edit('VIEWER = "viewer"', 'VIEWER = "reader"'), None),
    ]


def main(mode: str) -> dict:
    pols = policies()
    base = make_spec(mode)
    base_behaviour = {(r.value, k.value, n, a.value): base.engine.check_permission(r, k, n, a)
                      for r, k, n, a in full_domain(base.engine)}

    def evaluate(name: str, spec: RBACSpec) -> dict:
        e = spec.engine
        domain = full_domain(e)
        truth = [e.check_permission(r, k, n, a) for r, k, n, a in domain]
        changed = any(base_behaviour.get((r.value, k.value, n, a.value)) != t
                      for (r, k, n, a), t in zip(domain, truth, strict=True))
        row = {"mutant": name, "behaviour_changed": changed, "cases": len(spec.cases())}
        for p, policy in pols.items():
            got = cedar_on(policy, domain)
            wrong = [(r.value, a.value, f"{k.value}:{n}", t)
                     for (r, k, n, a), g, t in zip(domain, got, truth, strict=True) if g != t]
            result = core.check(spec, policy)["score"]
            caught = result.get("accuracy", 0) != 1.0 if "accuracy" in result else True
            row[p] = {"stale": bool(wrong), "caught": caught,
                      "false_permits_in_space": sum(1 for w in wrong if not w[3]),
                      "false_denies_in_space": sum(1 for w in wrong if w[3]),
                      "example": wrong[0][:3] if wrong else None}
        return row

    rows = [(group, evaluate(name, make_spec(mode, src, patch))) for group, name, src, patch in mutants()]
    totals: dict = {}
    for group, row in rows:
        for p in pols:
            t = totals.setdefault(f"{group}:{p}", {"mutants": 0, "behaviour_changed": 0, "stale": 0, "caught": 0,
                                                    "missed": 0, "missed_false_permit": 0})
            stale, caught = row[p]["stale"], row[p]["caught"]
            t["mutants"] += 1
            t["behaviour_changed"] += int(row["behaviour_changed"])
            t["stale"] += int(stale)
            t["caught"] += int(stale and caught)
            t["missed"] += int(stale and not caught)
            t["missed_false_permit"] += int(stale and not caught and row[p]["false_permits_in_space"] > 0)
            if caught and not stale:
                t["flagged_not_stale"] = t.get("flagged_not_stale", 0) + 1
    about = {"cedar_parity": __version__, "cedarpy": metadata.version("cedarpy"), "python": platform.python_version()}
    return {"about": about, "mode": mode, "rows": rows, "totals": totals}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1] if len(sys.argv) > 1 else "derived"), indent=1))
