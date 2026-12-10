// The admin action on each resource type grants every action on that type.
permit (
  principal,
  action,
  resource
)
when {
  principal.role == "admin" &&
  (
    resource.kind == "agent" ||
    resource.kind == "api" ||
    resource.kind == "data" ||
    resource.kind == "config" ||
    resource.kind == "audit" ||
    resource.kind == "user"
  )
};

permit (
  principal,
  action in [Action::"create", Action::"read", Action::"update", Action::"execute"],
  resource
)
when {
  principal.role == "developer" &&
  resource.kind == "agent"
};

permit (
  principal,
  action in [Action::"create", Action::"read", Action::"update"],
  resource
)
when {
  principal.role == "developer" &&
  resource.kind == "api"
};

permit (
  principal,
  action == Action::"read",
  resource
)
when {
  principal.role == "developer" &&
  (
    resource.kind == "data" ||
    resource.kind == "config" ||
    resource.kind == "audit"
  )
};

permit (
  principal,
  action == Action::"read",
  resource
)
when {
  principal.role == "analyst" &&
  resource.kind == "agent"
};

// "*-read-only" is an exact scope, not a leading-wildcard pattern.
permit (
  principal,
  action == Action::"execute",
  resource
)
when {
  principal.role == "analyst" &&
  resource.kind == "agent" &&
  resource.name == "*-read-only"
};

permit (
  principal,
  action == Action::"read",
  resource
)
when {
  principal.role == "analyst" &&
  (
    resource.kind == "api" ||
    resource.kind == "data" ||
    resource.kind == "audit"
  )
};

permit (
  principal,
  action == Action::"read",
  resource
)
when {
  principal.role == "viewer" &&
  (
    resource.kind == "agent" ||
    resource.kind == "api" ||
    resource.kind == "data"
  )
};
