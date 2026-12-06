"""Built-in example specs. Add your own by implementing core.Spec."""

from __future__ import annotations

import importlib.util
import itertools
import sys
from pathlib import Path

from .core import Case

# Shipped inside the package so `pip install` (not only editable installs) can run them.
EXAMPLES = Path(__file__).resolve().parent / "examples"


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class RBACSpec:
    """cedar_parity/examples/rbac: 4 roles x 8 resources x 6 actions = 192 cases."""

    name = "rbac"

    def __init__(self) -> None:
        self.dir = EXAMPLES / "rbac"
        self.source = self.dir / "engine.py"
        self.schema = (self.dir / "policies" / "schema.json").read_text()
        self.reference = self.dir / "policies" / "rbac.cedar"
        self.engine = _load(self.source, "cedar_parity_rbac_engine")
        self.schema_hint = (
            "Cedar schema: entity User with attribute role (String); entity Resource with "
            "attributes kind (String) and name (String); actions create, read, update, delete, "
            'execute, admin. A principal is User::"<role>". A resource is '
            'Resource::"<kind>:<name>" and carries kind and name as attributes.'
        )
        e = self.engine
        # "*-read-only" is the literal the engine actually matches (see Permission.matches).
        self.resources = [
            (e.Resource.AGENT, "billing-agent"),
            (e.Resource.AGENT, "report-read-only"),
            (e.Resource.AGENT, "*-read-only"),
            (e.Resource.API, "customer-api"),
            (e.Resource.DATA, "sales-db"),
            (e.Resource.CONFIG, "system-config"),
            (e.Resource.AUDIT, "audit-log"),
            (e.Resource.USER, "user-directory"),
        ]

    def cases(self) -> list[Case]:
        e = self.engine
        out = []
        for role, (kind, name), act in itertools.product(e.Role, self.resources, e.Action):
            rid = f"{kind.value}:{name}"
            out.append(
                Case(
                    principal=f'User::"{role.value}"',
                    action=f'Action::"{act.value}"',
                    resource=f'Resource::"{rid}"',
                    entities=(
                        {"uid": {"type": "User", "id": role.value}, "attrs": {"role": role.value}, "parents": []},
                        {
                            "uid": {"type": "Resource", "id": rid},
                            "attrs": {"kind": kind.value, "name": name},
                            "parents": [],
                        },
                    ),
                    label=f"{role.value} {act.value} {kind.value}:{name}",
                )
            )
        return out

    def expected(self, case: Case) -> bool:
        e = self.engine
        role = case.principal.split('"')[1]
        kind, name = case.resource.split('"')[1].split(":", 1)
        action = case.action.split('"')[1]
        return e.check_permission(e.Role(role), e.Resource(kind), name, e.Action(action))


SPECS = {"rbac": RBACSpec}
