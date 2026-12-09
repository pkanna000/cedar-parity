"""Differential fuzz: the published policies against the Python engine, beyond the 192 cases.

Offline, no model calls. From a checkout with the package installed (pip install -e .):

    python scripts/fuzz_policies.py > results/published/2026-12-09-offline-checks/fuzz.json

Three policies are compared with what the code decides: the hand-written reference and Ergo's two
published drafts. Real Cedar decides each request on its own, with its own two entities.

1. Inside the rbac convention, where a user's id is its role: every role, resource kind and action,
   with 421 resource names, 405 of them distinct (21 picked to hit the code's string handling, then
   400 random ones from a fixed seed; the random ones repeat 16 names, mostly the empty one).
2. User ids that are not roles: alice, u-7f3a, case and space variants of role names, and role names
   given to other roles, such as a viewer whose id is "admin".
3. Outside the code's domain: unknown kinds, actions and roles. The code has no answer there, so the
   policies are only compared with each other.
"""

from __future__ import annotations

import json
import platform
import random
import string
from importlib import metadata
from pathlib import Path

import cedarpy

from cedar_parity import __version__
from cedar_parity.specs import RBACSpec

REPO = Path(__file__).resolve().parents[1]
PUBLISHED = REPO / "results" / "published" / "2026-12-08-ergo-bedrock"
SEED = 7
TRICKY = ["", "*", "*-read-only", "x-read-only", "read-only", "-read-only", "*-read-only ", " *-read-only",
          "*-READ-ONLY", "*-read-only*", "**-read-only", "a:b", "agent:billing-agent", "admin", "é-read-only",
          "billing-agent", "report-read-only", "sales-db", "system-config", "audit-log", "user-directory"]
IDS = ["alice", "bob", "u-7f3a", "Admin", "ADMIN", "admin ", "admin", "developer", "analyst", "viewer"]
UNKNOWN_KINDS = ["model", "billing", "", "AGENT", "agent "]
UNKNOWN_ACTIONS = ["approve", "Read", "*"]
UNKNOWN_ROLES = ["auditor", "ADMIN", "root"]


def policies(spec: RBACSpec) -> dict[str, str]:
    return {"reference": spec.reference.read_text(),
            "ergo": (PUBLISHED / "ergo-draft.cedar").read_text(),
            "ergo_inject": (PUBLISHED / "ergo-draft-inject.cedar").read_text()}


def resource_names(seed: int = SEED) -> list[str]:
    rng = random.Random(seed)
    alphabet = string.ascii_letters + string.digits + "-_*.:/ "
    return TRICKY + ["".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24))) for _ in range(400)]


def convention_requests(spec: RBACSpec) -> list[tuple[str, str, str, str, str]]:
    """(principal id, role attribute, kind, name, action), with every id equal to its role."""
    e = spec.engine
    return [(r.value, r.value, k.value, n, a.value)
            for r in e.Role for k in e.Resource for n in resource_names() for a in e.Action]


def id_requests(spec: RBACSpec) -> list[tuple[str, str, str, str, str]]:
    """Ids that are not the user's role, on the names the 192 cases use."""
    e = spec.engine
    names = sorted({n for _, n in spec.resources})
    return [(pid, r.value, k.value, n, a.value)
            for pid in IDS for r in e.Role for k in e.Resource for n in names for a in e.Action if pid != r.value]


def outside_requests(spec: RBACSpec) -> list[tuple[str, str, str, str, str]]:
    e = spec.engine
    roles, kinds, acts = [r.value for r in e.Role], [k.value for k in e.Resource], [a.value for a in e.Action]
    return ([(r, r, k, "x", a) for r in roles for k in UNKNOWN_KINDS for a in acts]
            + [(r, r, k, "x", a) for r in roles for k in kinds for a in UNKNOWN_ACTIONS]
            + [(r, r, k, "x", a) for r in UNKNOWN_ROLES for k in kinds for a in acts])


def cedar(policy: str, reqs: list[tuple[str, str, str, str, str]]) -> list[bool]:
    out = []
    for pid, role, kind, name, act in reqs:
        rid = f"{kind}:{name}"
        entities = [{"uid": {"type": "User", "id": pid}, "attrs": {"role": role}, "parents": []},
                    {"uid": {"type": "Resource", "id": rid}, "attrs": {"kind": kind, "name": name}, "parents": []}]
        request = {"principal": f"User::{json.dumps(pid, ensure_ascii=False)}",
                   "action": f"Action::{json.dumps(act, ensure_ascii=False)}",
                   "resource": f"Resource::{json.dumps(rid, ensure_ascii=False)}", "context": {}}
        out.append(cedarpy.is_authorized(request, policy, entities).allowed)
    return out


def engine(spec: RBACSpec, role: str, kind: str, name: str, act: str) -> bool | None:
    e = spec.engine
    try:
        return e.check_permission(e.Role(role), e.Resource(kind), name, e.Action(act))
    except ValueError:
        return None  # outside the code's domain


def main() -> dict:
    spec = RBACSpec()
    pols = policies(spec)
    summary: dict = {"about": {"cedar_parity": __version__, "cedarpy": metadata.version("cedarpy"),
                               "python": platform.python_version(), "seed": SEED}}

    reqs = convention_requests(spec)
    expected = [engine(spec, *q[1:]) for q in reqs]
    got = {p: cedar(pols[p], reqs) for p in pols}
    summary["1_convention_any_name"] = {
        "requests": len(reqs), "distinct_requests": len(set(reqs)), "distinct_names": len(set(resource_names())),
        **{p: sum(g != x for g, x in zip(got[p], expected, strict=True)) for p in pols}}

    reqs2 = id_requests(spec)
    expected2 = [engine(spec, *q[1:]) for q in reqs2]
    section2: dict = {"requests": len(reqs2), "distinct_requests": len(set(reqs2))}
    for p in pols:
        answers = cedar(pols[p], reqs2)
        fp = [q for g, x, q in zip(answers, expected2, reqs2, strict=True) if g and not x]
        fd = [q for g, x, q in zip(answers, expected2, reqs2, strict=True) if x and not g]
        section2[p] = {"wrong": len(fp) + len(fd), "false_permits": len(fp), "false_denies": len(fd),
                       "false_permit_ids": sorted({q[0] for q in fp}), "false_deny_ids": sorted({q[0] for q in fd})}
    summary["2_id_not_role"] = section2
    examples = [("admin", "viewer", "user", "user-directory", "delete"),
                ("alice", "admin", "config", "system-config", "update")]
    summary["2_examples"] = {
        f"id={q[0]} role={q[1]} {q[4]} {q[2]}:{q[3]} (code says {engine(spec, *q[1:])})":
            {p: cedar(pols[p], [q])[0] for p in pols} for q in examples}

    reqs3 = outside_requests(spec)
    got3 = {p: cedar(pols[p], reqs3) for p in pols}
    differ = {}
    for i, q in enumerate(reqs3):
        answers = tuple(got3[p][i] for p in pols)
        if len(set(answers)) > 1:
            differ[f"{q[1]} {q[4]} kind={q[2]!r}"] = dict(zip(pols, answers, strict=True))
    summary["3_outside_domain"] = {"requests": len(reqs3), "disagreements": len(differ),
                                   "allowed": {p: sum(got3[p]) for p in pols},
                                   "sample": dict(list(differ.items())[:12])}
    return summary


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
