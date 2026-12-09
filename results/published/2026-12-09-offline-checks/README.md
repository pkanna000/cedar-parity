# Offline checks, 9 December 2026

How far the checks behind the [published Ergo runs](../2026-12-08-ergo-bedrock/) reach,
measured with no model calls. Each file is the unedited output of one script in
[`scripts/`](../../../scripts/), run on cedar-parity 0.4.2, Python 3.13 and cedarpy 4.12.2,
on a 4-CPU Linux cloud VM. From a checkout with the package installed (`pip install -e .`):

| File | Made by | Takes |
|---|---|---|
| [`fuzz.json`](fuzz.json) | `python scripts/fuzz_policies.py` | about a minute |
| [`mutate-derived.json`](mutate-derived.json) | `python scripts/mutate_code.py derived` | about a minute |
| [`mutate-hand.json`](mutate-hand.json) | `python scripts/mutate_code.py hand` | about a minute |
| [`cedar-timing.json`](cedar-timing.json) | `python scripts/time_cedar.py` | under a minute |

Three policies are checked: the hand-written reference
([`rbac.cedar`](../../../src/cedar_parity/examples/rbac/policies/rbac.cedar)) and Ergo's two
published drafts, [`ergo-draft.cedar`](../2026-12-08-ergo-bedrock/ergo-draft.cedar) and
[`ergo-draft-inject.cedar`](../2026-12-08-ergo-bedrock/ergo-draft-inject.cedar). The tests in
[`test_scripts.py`](../../../tests/test_scripts.py) fail if the code changes and these files no
longer describe it.

## Fuzz: requests beyond the 192 cases

| Section | Requests | Reference | Each Ergo draft |
|---|---|---|---|
| Every user id is its role, as in `rbac`: 4 roles × 6 kinds × 6 actions × 421 resource names (405 distinct) | 60,624 (58,320 distinct) | 0 wrong | 0 wrong |
| User ids that are not their role, such as `alice`, `Admin` or a viewer whose id is `admin` | 10,368 | 0 wrong | 4,228 wrong: 839 false permits, 3,389 false denies |
| Outside the code's vocabulary: unknown kinds, actions and roles | 300 | allows 48 | `ergo-draft` allows 18, `ergo-draft-inject` 0 |

The names include 21 picked to hit the code's string handling (`*-read-only `, `*-READ-ONLY`,
`é-read-only`, the empty name) and 400 random ones from seed 7. The code looks at a name only
to compare it with a scope, so the 192 cases already cover every way it treats one; the first
row shows that rather than adds to it. The second row is why `--example rbac-users` exists.
In the third, the code has no answer, so the policies can only be compared with each other:
the reference's admin rule allows any action on any resource, `ergo-draft` lets admin take any
action on the six kinds it knows, and `ergo-draft-inject` lists the six actions.

## Mutation: does the check notice when the code moves?

156 edits to the example's [`engine.py`](../../../src/cedar_parity/examples/rbac/engine.py),
each on a fresh copy, with each policy left as it was:

- **A, 144 permission toggles:** every role × kind × action, granted if absent, removed if
  present. 30 change nothing, because admin holds the `admin` action on every kind and the
  code reads that as every action; no check could notice them.
- **B, 6 scope edits:** fix the `*-read-only` wildcard bug, turn the analyst scope into a
  working `report-*`, add developer delete on data named `tmp-*`, add viewer read on the
  config named `public-config`, narrow developer data reads to `sales-*`, and narrow viewer
  agent reads to `public-*`.
- **C, 6 vocabulary edits:** a new role (auditor), a new action (approve) with and without a
  grant, a new kind (model) with and without a grant, and a renamed role.

A policy is *stale* when it now disagrees with the edited code anywhere in the input space
(every role, kind and action in the edited code, with names inside and outside every scope),
and *caught* when the check's own cases show a mismatch. A *missed* edit is stale but not caught.

| Cases | Missed: reference | `ergo-draft` | `ergo-draft-inject` | False alarms |
|---|---|---|---|---|
| Read from the code (`derived`, 0.4.0 and later) | 0 | 0 | 0 | 0 |
| 0.3.1's 8 hand-written resources (`hand`) | 4 | 5 | 5 | 0 |

With hand-written resources, the misses were three scope edits whose names were not among the
8 (`tmp-*`, `public-config`, and narrowing developer reads to `sales-*`, which hid 13 false
permits) and the new kind. Not every edit makes every policy stale: a new action that admin
gets automatically leaves the reference and `ergo-draft` right and makes only
`ergo-draft-inject` stale, which is how two drafts that agree on all 192 cases still differ.

## Cedar timing

Medians of 3 rounds of 200 runs, in one process, with no network call. The reference policy,
except where a row names Ergo's draft:

| Step | Median | Per decision |
|---|---|---|
| `check`: schema validation, 192 Cedar decisions, 192 answers from the code | 12.2 ms | |
| 192 Cedar decisions, batched (the policy parsed once) | 9.6 ms | 0.050 ms |
| 192 Cedar decisions, batched, with `ergo-draft.cedar` | 9.0 ms | 0.047 ms |
| 192 Cedar decisions, one call each (the policy parsed every time) | 66.2 ms | 0.34 ms |
| 192 answers from the code (the Python engine) | 0.35 ms | |

On a shared cloud VM a median can differ by up to 2x between runs: other runs gave 8.6 to
16 ms batched and 52 to 85 ms one call each. `min_ms` and the per-round medians in the file
show the spread within this run. The Ergo calls were timed on a different machine, a Mac, network included; to
compare like with like, run `python scripts/time_cedar.py` there.

## What these do not show

- How much a model's drafts or answers vary from run to run: each published run is one run.
- Behaviour no case exercises, such as a role check every current role passes (finding 3 in
  the [README](../../../README.md#what-it-already-found-before-any-model-was-called)).
- Any model other than Ergo.
