// Cedar port of examples/rbac/engine.py ROLE_PERMISSIONS.
// Hand-written reference. cedar-parity checks it, and any
// model-drafted version, against the Python engine on every role x resource x action case.

// Admin: Permission(<type>, ADMIN) on every resource type, and ADMIN matches every action.
permit (principal, action, resource)
when { principal.role == "admin" };

// Developer
permit (
  principal,
  action in [Action::"create", Action::"read", Action::"update", Action::"execute"],
  resource
) when { principal.role == "developer" && resource.kind == "agent" };

permit (
  principal,
  action in [Action::"create", Action::"read", Action::"update"],
  resource
) when { principal.role == "developer" && resource.kind == "api" };

permit (principal, action == Action::"read", resource)
when { principal.role == "developer" && ["data", "config", "audit"].contains(resource.kind) };

// Analyst
permit (principal, action == Action::"read", resource)
when { principal.role == "analyst" && ["agent", "api", "data", "audit"].contains(resource.kind) };

// Analyst execute on read-only agents.
// BUG-COMPATIBLE: engine.py treats scope "*-read-only" as a literal name, because its
// wildcard check only handles a trailing "*". So today no real agent ever matches.
// Intended rule (swap in once the Python bug is fixed):
//   when { principal.role == "analyst" && resource.kind == "agent" && resource.name like "*-read-only" };
permit (principal, action == Action::"execute", resource)
when { principal.role == "analyst" && resource.kind == "agent" && resource.name == "*-read-only" };

// Viewer
permit (principal, action == Action::"read", resource)
when { principal.role == "viewer" && ["agent", "api", "data"].contains(resource.kind) };
