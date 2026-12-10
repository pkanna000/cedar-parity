// The admin role has an ADMIN permission for every defined resource kind.
// In Permission.matches, ADMIN matches every requested action.
permit (
  principal == User::"admin",
  action in [
    Action::"create",
    Action::"read",
    Action::"update",
    Action::"delete",
    Action::"execute",
    Action::"admin"
  ],
  resource
)
when {
  resource.kind == "agent" ||
  resource.kind == "api" ||
  resource.kind == "data" ||
  resource.kind == "config" ||
  resource.kind == "audit" ||
  resource.kind == "user"
};

// Developer: agent permissions.
permit (
  principal == User::"developer",
  action in [
    Action::"create",
    Action::"read",
    Action::"update",
    Action::"execute"
  ],
  resource
)
when {
  resource.kind == "agent"
};

// Developer: API permissions.
permit (
  principal == User::"developer",
  action in [Action::"create", Action::"read", Action::"update"],
  resource
)
when {
  resource.kind == "api"
};

// Developer: read-only permissions on data, config, and audit resources.
permit (
  principal == User::"developer",
  action == Action::"read",
  resource
)
when {
  resource.kind == "data" ||
  resource.kind == "config" ||
  resource.kind == "audit"
};

// Analyst: read-only permissions.
permit (
  principal == User::"analyst",
  action == Action::"read",
  resource
)
when {
  resource.kind == "agent" ||
  resource.kind == "api" ||
  resource.kind == "data" ||
  resource.kind == "audit"
};

// Analyst: execute only on an agent whose literal name is "*-read-only".
// This preserves the quirk that a leading "*" is not treated as a wildcard.
permit (
  principal == User::"analyst",
  action == Action::"execute",
  resource
)
when {
  resource.kind == "agent" &&
  resource.name == "*-read-only"
};

// Viewer: read-only permissions.
permit (
  principal == User::"viewer",
  action == Action::"read",
  resource
)
when {
  resource.kind == "agent" ||
  resource.kind == "api" ||
  resource.kind == "data"
};
