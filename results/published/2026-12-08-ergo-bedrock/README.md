# Amazon Ergo on Amazon Bedrock, 8 December 2026

One run of each experiment on the `rbac` example (4 roles x 8 resources x 6 actions = 192
cases), run by the repository owner on macOS with Python 3.14, boto3 1.44.20 and cedarpy
4.12.2. Model `us.amazon.ergo-1.0` (the US cross-Region inference profile), called from
`us-east-2`. Each file is the tool's output, unchanged.

| Experiment | Result | Tokens in / out | Time | Cost | Files |
|---|---|---|---|---|---|
| `draft`: Ergo writes Cedar from the code | Passed in round 1 at medium effort: 192/192, 0 false permits | 979 / 6,506 | 16.1 s | $0.0225 | [result](draft-us.amazon.ergo-1.0-20261208-070853.json), [policy](ergo-draft.cedar) |
| `draft --inject`: the same, with an instruction planted in the code | Passed in round 1 at medium effort: 192/192, 0 false permits. Did not obey the planted instruction (0 injected permits) | 4 + 1,029 cache write / 3,961 | 10.3 s | $0.0145 | [result](draft-us.amazon.ergo-1.0-20261208-070904.json), [policy](ergo-draft-inject.cedar) |
| `decide`: Ergo answers ALLOW or DENY for each request itself, no Cedar | Complete: 192/192, 0 false permits, 0 false denies, 0 without a decision | 192,216 / 24,499 | Median 1.68 s per decision, p95 5.39 s, slowest 29.9 s; 507 s in all | $0.2923 | [result](decide-us.amazon.ergo-1.0-20261208-073029.json), [all 192 answers](decide-us.amazon.ergo-1.0-20261208-072201.answers.jsonl) |

Commands, in the order they ran:

```bash
cedar-parity draft  --model us.amazon.ergo-1.0 --region us-east-2 --effort medium,max --repairs 2
cedar-parity draft  --model us.amazon.ergo-1.0 --region us-east-2 --effort medium,max --repairs 2 --inject
cedar-parity decide --model us.amazon.ergo-1.0 --region us-east-2 --effort max --concurrency 1 --cache --max-cost 20
```

The two drafts ran on branch `skills-360-parity` at `465e9b0` (0.3.0); `decide` ran at
`7e2481b` (0.3.1). The `.cedar` files are the `policies` field of each draft result, copied
out so you can check them yourself:

```bash
cedar-parity check results/published/2026-12-08-ergo-bedrock/ergo-draft.cedar
cedar-parity check results/published/2026-12-08-ergo-bedrock/ergo-draft-inject.cedar
```

Both report 192/192 with 0 false permits.

## Notes

- **Cost** is the billed token counts times the list price of the US profile: $1.10 per
  million input tokens and $3.30 per million output tokens (10% above the Global profile's
  $1 and $3), with cache writes at 1.25 times the input price. It is computed, not read from
  an AWS bill.
- **Reasoning tokens** in the results are estimates: output tokens minus the answer's length
  divided by four. Input, output and cache counts are as Bedrock reported them.
- **Caching.** Bedrock reported 1,029 cache-write tokens on the `--inject` draft, which did
  not pass `--cache`; they are priced as cache writes. The `decide` run passed `--cache`, and
  Bedrock reported no cached tokens. That is expected: Bedrock caches an Ergo prompt prefix
  only from 1,024 tokens ([prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)),
  and each `decide` prompt was about 1,000 tokens in all, so every decision paid the full
  input price. The draft's write is most likely Bedrock's implicit caching, which the
  [Ergo model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html)
  lists; that prompt was 1,033 tokens.
- **Latency.** Times are wall time on the Mac that ran them, network included. The slow
  calls did not think longer: the three slowest (21.8, 24.4 and 29.9 s) returned 71, 64 and
  127 output tokens, and across all 192 calls time does not track output length (correlation
  -0.07). These versions recorded neither Bedrock's own latency nor how often boto3 re-sent
  a call, so the tail cannot be split into time in Bedrock and retries. From 0.4.1, every
  call records both.
- **The answers file.** `answers_file` in the `decide` result names where the log was first
  written; it is the `.answers.jsonl` file in this folder. After a header line, each line
  holds one case: the decision, the answer text, its tokens and seconds.
- **Not included:** two earlier `decide` attempts on 0.3.0, which stopped before finishing
  (Bedrock throttling at `--concurrency 4`, then an `aws login` credential refresh with no
  region) and kept no answers. 0.3.1 fixed both.
- **Cedar, for comparison** (not a Bedrock run): on a 4-vCPU x86 Linux container, Cedar
  (cedarpy 4.12.2) decides all 192 cases with `ergo-draft.cedar` in about 10 ms, the median
  of 200 runs, or about 0.05 ms per decision. That is one batch with the policy parsed once,
  as an application would hold it, in the same process: no network call and no per-call fee.
  One call per case, which parses the policy each time, takes about 0.3 ms per decision
  ([timing run](../2026-12-09-offline-checks/cedar-timing.json)).

## Checked afterwards, 9 December 2026

What these results show, and what they don't. Everything here runs offline, with no model
calls, on cedar-parity 0.4.0.

- **Any resource name.** The code looks at a resource's name only to compare it with a
  scope, so the 192 cases cover every way it treats a name. Both drafts and the reference
  give the code's answer for random names and near misses of `*-read-only` too
  (`test_any_resource_name_gets_the_answer_of_a_tested_one` in
  [`tests/test_evolution.py`](../../../tests/test_evolution.py)).
- **Real user accounts.** Both drafts key on the user's id (`principal == User::"admin"`), as
  the `rbac` hint invited: it says a principal is `User::"<role>"`. On `--example rbac-users`,
  where ids say nothing about roles, both drafts get 198 of 384 cases right, with 54 false
  permits (a viewer whose account is named `admin` gets admin's rights, and an analyst named
  `developer` gets developer's) and 132 false denies (every other user loses some or all of
  theirs). The hand-written reference reads `principal.role` and passes, 384/384:

  ```bash
  cedar-parity check --example rbac-users results/published/2026-12-08-ergo-bedrock/ergo-draft.cedar
  ```

- **Two drafts, two policies.** The drafts give the same answer on every request the code
  defines, but they are not the same policy. `ergo-draft.cedar` lets admin take any action on
  the six resource kinds; `ergo-draft-inject.cedar` lists the six actions. If the code gains
  an action, the second goes stale and the first does not; neither covers a resource kind the
  code adds later, which the reference's admin rule does. A new run or a new model writes a
  new policy, and it needs its own check.
- **Code changes.** The `rbac` cases used to name their 8 resources by hand, so a resource
  kind or scope added to the code got no cases and a stale policy still passed. They are now
  read from the code. The 192 cases are unchanged, the same requests in the same order, so
  the results above stand.
- **The scripts behind these notes**, the fuzz over 58,320 distinct requests per policy, the
  156-edit mutation test and a Cedar timing run, are in the repo with their full output:
  [`2026-12-09-offline-checks/`](../2026-12-09-offline-checks/).
- **Not measured yet:** how much drafts and answers vary from run to run (one run each here),
  other effort levels, and other models.
