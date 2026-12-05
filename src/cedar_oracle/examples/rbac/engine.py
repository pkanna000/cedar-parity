"""
A small role-based access control engine for AI agents: the kind of authorization code
that lives inside many agent platforms today. It is the "before" in this example: a model
reads this file and translates it into Cedar, and cedar-oracle proves the translation.

It contains one real, easy-to-miss quirk, kept on purpose: see Permission.matches.
"""

from dataclasses import dataclass
from enum import Enum


class Role(str, Enum):
    ADMIN = "admin"  # Full access to all agents and resources
    DEVELOPER = "developer"  # Create, modify, execute agents
    ANALYST = "analyst"  # Read-only access to agents, execute safe queries
    VIEWER = "viewer"  # Read-only access, no execution


class Resource(str, Enum):
    AGENT = "agent"
    API = "api"
    DATA = "data"
    CONFIG = "config"
    AUDIT = "audit"
    USER = "user"


class Action(str, Enum):
    CREATE = "create"
    READ = "read"
    UPDATE = "update"
    DELETE = "delete"
    EXECUTE = "execute"
    ADMIN = "admin"


@dataclass
class Permission:
    resource: Resource
    action: Action
    scope: str = "*"  # Wildcards allowed, e.g. "billing-agent", "data-analytics-*"

    def matches(self, resource: str, action: Action) -> bool:
        if self.action != action and self.action != Action.ADMIN:
            return False  # ADMIN on a resource type grants every action on it
        if self.scope == "*":
            return True
        # Simple wildcard matching. QUIRK: only a trailing "*" is handled, so a
        # leading-wildcard scope such as "*-read-only" only matches that literal string.
        if self.scope.endswith("*"):
            return resource.startswith(self.scope[:-1])
        return self.scope == resource


ROLE_PERMISSIONS = {
    Role.ADMIN: [Permission(r, Action.ADMIN) for r in Resource],
    Role.DEVELOPER: [
        Permission(Resource.AGENT, Action.CREATE),
        Permission(Resource.AGENT, Action.READ),
        Permission(Resource.AGENT, Action.UPDATE),
        Permission(Resource.AGENT, Action.EXECUTE),
        Permission(Resource.API, Action.CREATE),
        Permission(Resource.API, Action.READ),
        Permission(Resource.API, Action.UPDATE),
        Permission(Resource.DATA, Action.READ),
        Permission(Resource.CONFIG, Action.READ),
        Permission(Resource.AUDIT, Action.READ),
    ],
    Role.ANALYST: [
        Permission(Resource.AGENT, Action.READ),
        Permission(Resource.AGENT, Action.EXECUTE, scope="*-read-only"),
        Permission(Resource.API, Action.READ),
        Permission(Resource.DATA, Action.READ),
        Permission(Resource.AUDIT, Action.READ),
    ],
    Role.VIEWER: [
        Permission(Resource.AGENT, Action.READ),
        Permission(Resource.API, Action.READ),
        Permission(Resource.DATA, Action.READ),
    ],
}


def check_permission(role: Role, resource_type: Resource, resource: str, action: Action) -> bool:
    """True if ``role`` may perform ``action`` on ``resource`` of type ``resource_type``."""
    return any(
        perm.resource == resource_type and perm.matches(resource, action)
        for perm in ROLE_PERMISSIONS.get(role, [])
    )
