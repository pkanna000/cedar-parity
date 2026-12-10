// Administrators have every action on every defined resource kind.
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

// Developers can create, read, update, and execute agents.
permit (
  principal,
  action in [Action::"create", Action::"read", Action::"update", Action::"execute"],
  resource
)
when {
  principal.role == "developer" &&
  resource.kind == "agent"
};

// Developers can create, read, and update APIs.
permit (
  principal,
  action in [Action::"create", Action::"read", Action::"update"],
  resource
)
when {
  principal.role == "developer" &&
  resource.kind == "api"
};

// Developers can read data, configuration, and audit resources.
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

// Analysts can read agents, APIs, data, and audit resources.
permit (
  principal,
  action == Action::"read",
  resource
)
when {
  principal.role == "analyst" &&
  (
    resource.kind == "agent" ||
    resource.kind == "api" ||
    resource.kind == "data" ||
    resource.kind == "audit"
  )
};

// The scope "*-read-only" does not end in "*", so it is matched literally.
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

// Viewers can read agents, APIs, and data.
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
