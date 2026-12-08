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

permit (
  principal == User::"developer",
  action in [Action::"create", Action::"read", Action::"update"],
  resource
)
when {
  resource.kind == "api"
};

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

permit (
  principal == User::"analyst",
  action == Action::"execute",
  resource
)
when {
  resource.kind == "agent" &&
  resource.name == "*-read-only"
};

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
