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

permit (
  principal == User::"developer",
  action,
  resource
)
when {
  (resource.kind == "agent" &&
    (action == Action::"create" ||
     action == Action::"read" ||
     action == Action::"update" ||
     action == Action::"execute")) ||
  (resource.kind == "api" &&
    (action == Action::"create" ||
     action == Action::"read" ||
     action == Action::"update")) ||
  (resource.kind == "data" && action == Action::"read") ||
  (resource.kind == "config" && action == Action::"read") ||
  (resource.kind == "audit" && action == Action::"read")
};

permit (
  principal == User::"analyst",
  action,
  resource
)
when {
  (resource.kind == "agent" &&
    (action == Action::"read" ||
     (action == Action::"execute" && resource.name == "*-read-only"))) ||
  (resource.kind == "api" && action == Action::"read") ||
  (resource.kind == "data" && action == Action::"read") ||
  (resource.kind == "audit" && action == Action::"read")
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
