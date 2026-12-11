# Security policy

cedar-parity checks authorization policy equivalence over enumerated cases; it does not
certify deployment safety. A bug that lets a mismatching policy pass the configured
checks, or lets an evaluator fail open, is a security bug. Please report it
privately.

## How to report

Use GitHub's private vulnerability reporting: open this repository's **Security** tab
and choose **Report a vulnerability**. Please don't open a public issue for a security
problem.

Include the command or code you ran, the policy and cases involved, what cedar-parity
reported, and what real Cedar or your own code decides.

## What counts

- `check` passes a policy that disagrees with the code on a case it enumerates.
- The guarded matcher in `redteam.py` allows a request that real Cedar denies.
- `ToolGuard` runs a tool call that Cedar did not permit.
- A result reports a stopped or partial run as complete, or a missing answer as a
  correct one.

Behaviour that no case exercises is a known limit, not a vulnerability: see
[Limitations](README.md#limitations).

## Supported versions

The latest release. Fixes land on `main` and ship in the next release.
