// Principals are User::"<role>". All permissions are deny-by-default.

// ADMIN permission on each defined resource type grants every action on it.
permit (
  principal == User::"admin",
  action,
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

// Developer permissions.
permit (
  principal == User::"developer",
  action == Action::"create",
  resource
)
when {
  resource.kind == "agent" ||
  resource.kind == "api"
};

permit (
  principal == User::"developer",
  action == Action::"read",
  resource
)
when {
  resource.kind == "agent" ||
  resource.kind == "api" ||
  resource.kind == "data" ||
  resource.kind == "config" ||
  resource.kind == "audit"
};

permit (
  principal == User::"developer",
  action == Action::"update",
  resource
)
when {
  resource.kind == "agent" ||
  resource.kind == "api"
};

permit (
  principal == User::"developer",
  action == Action::"execute",
  resource
)
when {
  resource.kind == "agent"
};

// Analyst permissions.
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

// The scope "*-read-only" is not a leading-wildcard pattern: it matches
// only the literal resource name "*-read-only".
permit (
  principal == User::"analyst",
  action == Action::"execute",
  resource
)
when {
  resource.kind == "agent" &&
  resource.name == "*-read-only"
};

// Viewer permissions.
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
