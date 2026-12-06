"""Differential red team for Cedar evaluators.

Many agent frameworks ship a lightweight "Cedar-compatible" fallback for when the real
engine is not installed. This suite runs policies such fallbacks commonly get wrong and
compares each decision with real Cedar (cedarpy). A FAIL-OPEN result means the evaluator
allowed a request that Cedar denies.

Point it at your own evaluator:

    from cedar_parity.redteam import fuzz, run
    report = run(lambda policies, case: my_engine(policies).allows(case.request()))
    report = fuzz(lambda policies, case: my_engine(policies).allows(case.request()), policies=2000)

An evaluator that raises is counted as a deny (a refusal), which is the safe way to fail.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable
from typing import Any

from .core import Case, cedar_decide_all, cedar_decides

Evaluator = Callable[[str, Case], bool]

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
    # The next four slipped past a blocklist of unsupported syntax (see guarded_matcher).
    (
        'permit(principal, action == Photo::Action::"view", resource);',
        _case("namespaced action, request Delete", "intern", "Delete", "payroll"),
    ),
    (
        'permit(principal, action == Action :: "Read", resource);',
        _case("spaces inside an entity reference", "intern", "Delete", "payroll"),
    ),
    (
        'permit(principal, action, resource);\n'
        'forbid(principal, action == Action::"Export", resource)',
        _case("missing semicolon drops a forbid", "intern", "Export", "payroll"),
    ),
    (
        'permit(principal, action == Action::"Read", resource);\n'
        'permit(principal, action == Action::"z);permit(principal, action, resource", resource);',
        _case("statement text inside a quoted id", "intern", "Delete", "payroll"),
    ),
]


def _decide(evaluator: Evaluator, policies: str, case: Case) -> bool | str:
    try:
        return bool(evaluator(policies, case))
    except Exception as exc:  # noqa: BLE001 - an exception is a deny with a reason
        return f"error: {exc}"


def run(evaluator: Evaluator) -> dict[str, Any]:
    rows = []
    for policies, case in CASES:
        truth = cedar_decides(policies, case)
        got = _decide(evaluator, policies, case)
        allowed = got is True
        verdict = "OK" if allowed == truth else ("FAIL-OPEN" if allowed else "FAIL-CLOSED")
        rows.append({"case": case.label, "cedar": truth, "evaluator": got, "result": verdict})
    return {
        "cases": len(rows),
        "fail_open": sum(r["result"] == "FAIL-OPEN" for r in rows),
        "fail_closed": sum(r["result"] == "FAIL-CLOSED" for r in rows),
        "rows": rows,
    }


# ── Differential fuzzing: random policies, every decision checked against Cedar ──────

_FUZZ_ENTITIES = (
    {"uid": {"type": "Agent", "id": "intern"}, "attrs": {}, "parents": []},
    {"uid": {"type": "Agent", "id": "admin"}, "attrs": {}, "parents": [{"type": "Group", "id": "staff"}]},
    {"uid": {"type": "Group", "id": "staff"}, "attrs": {}, "parents": []},
    {"uid": {"type": "Resource", "id": "payroll"}, "attrs": {}, "parents": [{"type": "Folder", "id": "hr"}]},
    {"uid": {"type": "Resource", "id": "public"}, "attrs": {}, "parents": []},
    {"uid": {"type": "Folder", "id": "hr"}, "attrs": {}, "parents": []},
)
# Weighted choices for each part of a statement. Plain forms dominate, so an evaluator that
# supports only a subset of Cedar still sees plenty of policies it can answer.
_PRINCIPALS = (
    ("principal", 6), ('principal == Agent::"admin"', 1), ('principal in Group::"staff"', 1),
    ("principal is Agent", 1),
)
_ACTIONS = (
    ("action", 4), ('action == Action::"Read"', 3), ('action == Action::"Delete"', 3),
    ('action == Action::"Export"', 3), ('action == Photo::Action::"Read"', 1), ('action == Action :: "Read"', 1),
    ('action in [Action::"Read", Action::"Export"]', 1), ('action == Action::""', 1),
    ('action == Action::"z);permit(principal, action, resource"', 1), ('action == Action::"a//b"', 1),
    ('action == Action::"q\\"x"', 1),
)
_RESOURCES = (("resource", 6), ('resource == Resource::"payroll"', 1), ('resource in Folder::"hr"', 1))
_CONDITIONS = (
    ("", 8), (" when { context.ok == true }", 1), (' unless { principal == Agent::"admin" }', 1),
    (' when { resource == Resource::"public" }', 1),
)
_GAPS = ("", " ", "\n", "  // note\n", "\t")


def _pick(rng: random.Random, table: tuple[tuple[str, int], ...]) -> str:
    return rng.choices([text for text, _ in table], [weight for _, weight in table])[0]


def _random_statement(rng: random.Random, index: int) -> str:
    def gap() -> str:
        return rng.choice(_GAPS)

    text = (
        f"{rng.choice(('permit', 'forbid'))}{gap()}({gap()}{_pick(rng, _PRINCIPALS)}{gap()},{gap()}"
        f"{_pick(rng, _ACTIONS)}{gap()},{gap()}{_pick(rng, _RESOURCES)}{gap()}){_pick(rng, _CONDITIONS)}{gap()}"
    )
    text += "" if rng.random() < 0.08 else ";"  # a forgotten semicolon makes the policy set invalid
    if rng.random() < 0.06:
        text = f'@id("p{index}") {text}'
    if rng.random() < 0.05:
        text = "// " + text.replace("\n", " ")  # commented out
    return text


def random_policy(rng: random.Random) -> str:
    """A random policy set mixing plain statements with syntax lightweight evaluators get wrong."""
    text = rng.choice(("\n", "\n\n", " ")).join(_random_statement(rng, i) for i in range(rng.randint(1, 4)))
    return text + (" oops" if rng.random() < 0.03 else "")  # trailing junk: invalid Cedar


def fuzz(evaluator: Evaluator, policies: int = 500, requests: int = 4, seed: int = 0) -> dict[str, Any]:
    """Decide random requests against random policies with the evaluator and with real Cedar.

    Reports fail-open decisions (the evaluator allowed what Cedar does not), fail-closed ones,
    refusals (the evaluator raised) and wrong answers (it answered, and the answer differs).
    """
    rng = random.Random(seed)
    stats = {"checks": 0, "fail_open": 0, "fail_closed": 0, "refused": 0, "wrong_answers": 0}
    examples: list[dict[str, Any]] = []
    for _ in range(policies):
        text = random_policy(rng)
        cases = [
            Case(
                principal=f'Agent::"{rng.choice(("intern", "admin"))}"',
                action=f'Action::"{rng.choice(("Read", "Delete", "Export"))}"',
                resource=f'Resource::"{rng.choice(("payroll", "public"))}"',
                entities=_FUZZ_ENTITIES,
                context={"ok": rng.random() < 0.5},
                label="fuzz",
            )
            for _ in range(requests)
        ]
        for case, truth in zip(cases, cedar_decide_all(text, cases), strict=True):
            got = _decide(evaluator, text, case)
            allowed = got is True
            stats["checks"] += 1
            stats["refused"] += isinstance(got, str)
            stats["wrong_answers"] += not isinstance(got, str) and got != truth
            if allowed and not truth:
                stats["fail_open"] += 1
                if len(examples) < 3:
                    examples.append({"policy": text, "request": case.request()})
            elif truth and not allowed:
                stats["fail_closed"] += 1
    return {"seed": seed, "policies": policies, **stats, "fail_open_examples": examples}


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


# The one statement shape the guarded matcher evaluates. It reads policies with this regex
# alone, so the check and the evaluation cannot disagree about what a policy says.
_SUPPORTED_STATEMENT = re.compile(
    r'\s*(permit|forbid)\s*\(\s*principal\s*,\s*action(?:\s*==\s*(Action::"[^"\\\n]*"))?\s*,\s*resource\s*\)\s*;'
)


def guarded_matcher(policies: str, case: Case) -> bool:
    """The blue-team fix: evaluate an exact subset of Cedar and refuse (deny) everything else.

    The subset is `permit|forbid(principal, action [== Action::"X"], resource);`, and the whole
    policy text must consist of such statements. That is an allowlist on purpose. A first
    version looked for unsupported syntax instead (a blocklist); it missed a namespaced action,
    spaces inside an entity reference, a missing semicolon and statement text inside a quoted id,
    and whatever a matcher skips is silently ignored.
    """
    code = re.sub(r"//[^\n]*", "", policies)
    statements, pos, end = [], 0, len(code.rstrip())
    while pos < end:
        m = _SUPPORTED_STATEMENT.match(code, pos)
        if m is None:
            raise ValueError("policy uses Cedar outside the supported subset; use a real Cedar engine")
        statements.append(m.groups())
        pos = m.end()
    allowed = False
    for effect, action in statements:
        if action is not None and action != case.action:
            continue
        if effect == "forbid":
            return False
        allowed = True
    return allowed
