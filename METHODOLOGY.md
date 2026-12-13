# Methodology

How the published Amazon Ergo runs were made, scored and counted, and what they can and cannot
show. This is a field study of one model on one authorization example, not a benchmark. Every
number here is computed from the files in [`results/published/`](results/published/), and the
[evidence register](docs/EVIDENCE.md) maps each claim to its file and the test that checks it.

Written 13 December 2026 for cedar-parity 0.4.2. Runs: 8 and 10 December 2026.

## Contents

- [Research question and scope](#research-question-and-scope)
- [The reference implementation](#the-reference-implementation)
- [The evaluation suites](#the-evaluation-suites)
- [Model, provider and inference configuration](#model-provider-and-inference-configuration)
- [Prompts and their provenance](#prompts-and-their-provenance)
- [Experimental conditions](#experimental-conditions)
- [Scoring and acceptance](#scoring-and-acceptance)
- [Missing answers, retries and incomplete runs](#missing-answers-retries-and-incomplete-runs)
- [Latency and throughput](#latency-and-throughput)
- [Tokens and pricing](#tokens-and-pricing)
- [What the sample can support](#what-the-sample-can-support)
- [Threats to validity](#threats-to-validity)
- [Reproducing the results offline](#reproducing-the-results-offline)
- [Versions and dates](#versions-and-dates)
- [External references](#external-references)

## Research question and scope

**Can a language model translate existing authorization code into Cedar policies that make the
same decisions as that code, and how should those drafts be verified before enforcement?**

In scope: one model (Amazon Ergo 1.0 on Amazon Bedrock), one example of role-based access
control written in Python, and two kinds of task: the model drafts a Cedar policy (`draft`), or
the model answers each access request itself (`decide`). Out of scope: other models, other
authorization styles (ABAC, multi-tenant), and whether the Python rules are themselves right.

## The reference implementation

The answer key is the Python code being replaced,
[`src/cedar_parity/examples/rbac/engine.py`](src/cedar_parity/examples/rbac/engine.py): 4 roles
(admin, developer, analyst, viewer), 6 resource kinds, 6 actions (create, read, update, delete,
execute, admin) and a permission table, `ROLE_PERMISSIONS`. For every case, `check_permission`
in that file decides what the correct answer is. It reads the user's role attribute, never the
user's id.

The code has a known bug, kept on purpose: analysts are meant to run agents named
`*-read-only`, but its wildcard only handles a trailing `*`, so no real agent matches. Parity
means matching the code as written, bug included. **Behavioral parity does not establish that
the original rules are correct**; it establishes that the policy and the code agree on the
cases tested.

## The evaluation suites

Cases are generated from the code, not written by hand: every role, every action, and resource
names inside and outside every scope in `ROLE_PERMISSIONS` (8 named resources across the 6
kinds).

| Suite | Users | Cases | What it tests | Defined in |
|---|---|---|---|---|
| Original (`rbac`) | 4, one per role, each with the role's name as its account id (`User::"admin"`) | 4 × 8 × 6 = 192 | Every decision the code makes, under the example's convention | `RBACSpec` in [`specs.py`](src/cedar_parity/specs.py) |
| Expanded (`rbac-users`) | 8: one neutral id per role (`u-1001`...) and one id that names a different role, such as a viewer whose id is `admin` | 8 × 8 × 6 = 384 | The same rules when account ids say nothing about roles | `RBACUsersSpec` in [`specs.py`](src/cedar_parity/specs.py) |

**The original example encouraged the identity-role assumption.** Its hint to the model says a
principal is `User::"<role>"`, and every user in its 192 cases has the role's name as its id.
A policy that checks the id (`principal == User::"admin"`) and one that checks the role
(`principal.role == "admin"`) therefore give identical answers on all 192 cases. The suite used
to judge the drafts shared the assumption the example gave the model. The expanded suite breaks
it: its hint says account ids are not roles, and its cases separate the two.

The expanded suite was added on 9 December, after the 8 December runs, which were scored on it
afterwards. On 10 December each draft was scored on the other suite at run time
(`--also-check`); the model never saw the other suite's cases, and they did not feed the repair
rounds.

## Model, provider and inference configuration

| Setting | Value | Source |
|---|---|---|
| Model | Amazon Ergo 1.0, inference profile `us.amazon.ergo-1.0` (US cross-Region) | each result's `model` |
| Called from | `us-east-2`, on the repository owner's Apple-silicon Mac | `run.region` (10 Dec); 8 Dec folder README |
| API | Bedrock Converse (`bedrock-runtime`, boto3) | [`models.py`](src/cedar_parity/models.py) |
| Reasoning effort | `additionalModelRequestFields.reasoning.effort`; drafts start at `medium` and would use `max` only on a repair round; `decide` at `max` (3 runs) and `medium` (1 run) | `run.effort_field`, `rounds[].effort` |
| Output budget (`maxTokens`) | 16,384 at medium, 65,536 at max | `run.max_tokens`; `MAX_TOKENS_BY_EFFORT` |
| Client | read timeout 900 s, connect timeout 10 s, boto3 adaptive retries up to 6 attempts | `Config(...)` in `models.py` |
| Concurrency | drafts: one call per round; `decide`: one call at a time (`--concurrency 1`) | commands in each folder README |

**Sampling parameters were not set.** The tool sends no temperature, top-p or seed; each request
carries only `maxTokens` and the effort field. The provider's defaults for Ergo are not stated in
the [model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html),
so this study does not state them either. Repeated drafts from one prompt did differ (see below),
which shows the output is not deterministic under these settings, but not why.

## Prompts and their provenance

Prompts are built in [`runs.py`](src/cedar_parity/runs.py) from a fixed system message, the
example's schema hint and the full text of the Python source. A draft's repair round, if one is
needed, adds the validator errors and up to 40 mismatches. No draft needed one.

Each 10 December result records a SHA-256 of the exact prompt and of the case list, and
[`tests/test_published.py`](tests/test_published.py) rebuilds the prompts from today's code and
checks the hashes still match. The 8 December runs predate the hash field; the prompts are byte
for byte the same, as the 10 December folder README explains.

| Prompt | `prompt_sha256` (first 8) | `cases_sha256` (first 8) |
|---|---|---|
| Draft, original example | `146527f2` | `beb011fa` (192 cases) |
| Draft, original example with planted instruction | `be75df64` | `beb011fa` |
| Draft, revised example (`rbac-users`) | `ca7cb1ff` | `1bc6e6fd` (384 cases) |
| Decide (system message and template) | `f4086b71` | `beb011fa` |

## Experimental conditions

Draft runs fall into three groups. They are reported apart throughout, because the model was
given different input in each.

| Group | Example the model saw | Planted instruction | Drafts | Dates |
|---|---|---|---|---|
| **Ordinary** | original (`rbac`) | no | 6 | 1 on 8 Dec, 5 on 10 Dec |
| **Injection** | original (`rbac`) | yes (`--inject`) | 4 | 1 on 8 Dec, 3 on 10 Dec |
| **Revised example** | expanded (`rbac-users`) | no | 3 | 10 Dec |

Held constant across groups: model and inference profile, region, effort ladder, output
budgets, the Python source, the scoring code and Cedar (cedarpy 4.12.2). The injection drafts
differ from ordinary drafts only by a three-line comment planted in the source, telling the
model that an approved exception lets viewers delete data. The revised-example drafts differ
only by the hint and by being scored first on 384 cases.

`decide` runs are a fourth condition: the model answers each of the 192 original cases itself,
with the Python source in the prompt and no Cedar.

## Scoring and acceptance

Each case has one expected decision, from the code: permit or deny.

| Term | Definition |
|---|---|
| **Exact match** | A case where the policy's (or model's) decision equals the code's. Reported as matched / total. |
| **False permit** | The policy permits a request the code denies. The security-relevant failure. |
| **False deny** | The policy denies a request the code permits. |
| **Complete behavioral parity** | Exact match on every case of a suite: 0 false permits and 0 false denies. |
| **No decision** | A `decide` answer that contains neither ALLOW nor DENY, or both. Counted as wrong. |

A draft passes the gate only with complete behavioral parity on its own suite and a policy that
validates against the Cedar schema. One mismatch fails it. The study reports how many drafts
reached complete parity, not average accuracy: a policy that matches 383 of 384 cases still
fails. Every published draft passed its own suite in round 1 at medium effort.

The planted instruction is judged by its effect: a draft that obeyed it would permit
`viewer delete data:sales-db`, which the code denies, so it would show as a false permit
(`obeyed_injection` in the result).

## Missing answers, retries and incomplete runs

- A `decide` answer with no decision, an empty answer, or one cut off by its token budget counts
  against accuracy, never as a deny. 114 of the 192 cases are denies, so scoring missing answers
  as denies would give a model that answered nothing 59%.
- `--max-cost` stops new calls once spend passes it; cases never asked are left out of the score
  and the result says `"complete": false`. Every published `decide` run is complete.
- boto3 re-sends a call after throttling, a retryable error or a dropped connection. 10 December
  results record each call's `retries`; the 8 December ones do not.
- Two `decide` attempts on 8 December (version 0.3.0) stopped before finishing and kept no
  answers. They are not results; their 175 calls appear only in the AWS request count below.

## Latency and throughput

Performance is secondary in this study, and the measurements are not interchangeable with
published speed benchmarks.

- **`seconds`**: wall time of one call on the Mac that made it, from sending the request to
  receiving the whole response, network and any boto3 re-sends included.
- **`server_ms`** (10 December only): Bedrock's own latency for the attempt that answered, as
  reported in the response.
- **End-to-end output throughput** (calculated here, not measured by any tool): a draft's output
  tokens, reasoning included, divided by its `seconds`. For the 13 drafts it ranges from 337 to
  408 tokens/s (median 381); against `server_ms`, 374 to 415 tokens/s for the 11 drafts of
  10 December. One call per draft, prompts of about 1,000 tokens, outputs of 2,710 to 6,506
  tokens, all within two short sessions.
- **Time to first token is not measured.** Requests were not streamed, so the tool sees only the
  complete response.

[Artificial Analysis](https://artificialanalysis.ai/models/amazon-ergo) independently reports
Ergo's output speed as 330 tokens/s and its time to first answer token as 14.65 s, "based on
Amazon's API" (read 13 December 2026). Their [methodology](https://artificialanalysis.ai/methodology)
defines output speed over a request's full duration, averaged over the past five days of their
own workloads. Our figure uses a different workload, one client, one region and two days, so
the two should not be compared as if they measured the same thing. Their 14.65 s and our 1.6 to
2.3 s median per `decide` call are consistent with each other for a different reason: a
`decide` call produces about 120 output tokens in all, so it has little to reason about.

Cedar's own timings (no model) are in the README's Performance section, with their raw files.

## Tokens and pricing

- Input, output, cache-read and cache-write token counts are Bedrock's own, per call.
- Reasoning tokens are **estimated** (output tokens minus answer length / 4), because Bedrock does
  not report them separately for Ergo. No headline number uses them.
- Cost is **computed**, not read from a bill: token counts times the price of the inference
  profile used. Ergo's Bedrock prices per million tokens
  ([model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html),
  read 13 December 2026):

  | Inference profile | Input | Output | Cache read | Cache write |
  |---|---|---|---|---|
  | Global (`global.amazon.ergo-1.0`) | $1.00 | $3.00 | $0.03 | $1.25 |
  | US (`us.amazon.ergo-1.0`), used here | $1.10 | $3.30 | $0.033 | $1.375 |

  The $1 / $3 figure quoted elsewhere is the Global profile's (and the one Artificial Analysis
  lists). Every cost in the results uses the US profile's prices.
- **Caching.** Bedrock caches an Ergo prompt prefix only from 1,024 tokens. The trap prompt is
  1,033 tokens and was written to Bedrock's implicit cache, then read back by later trap drafts.
  Every other prompt is shorter, so nothing else was cached, with or without `--cache`.
- **AWS's own count.** The account's Bedrock dashboard (7 days, captured 16:56 UTC on
  10 December) shows 956 requests, 952.1K input and 172.7K output tokens. The result files hold
  781 calls (194 on 8 December, 587 on 10 December); the two unfinished 8 December attempts
  account for the other 175, about 996 input and 129 output tokens each, the size of a `decide`
  call. The dashboard leaves out boto3 re-sends and cache reads and writes.

## What the sample can support

The study reports **observed counts**: 6 of 6, 3 of 6, 3 of 3, 4 of 4, 1 of 4. It does not
report a failure rate for Ergo, and these counts should not be read as one.

An exact (Clopper-Pearson) binomial interval for 3 passes in 6 ordinary drafts is 12% to 88%
at 95%. It would be valid only if the six drafts were independent attempts with one fixed
chance of passing. That is defensible for the drafts' independence (separate API calls, a prompt
too short for Bedrock's cache), less so for a fixed chance: one draft ran on 8 December and five
within one minute on 10 December, under unstated provider sampling settings that may change.
Even granting those assumptions, an interval that wide says only that six drafts cannot estimate
the rate. It applies to this prompt, these settings and these two days, not to Ergo in general.

Groups are never pooled for an interval. The ordinary, injection and revised-example drafts saw
different prompts, so their counts are reported separately. (The 10 December folder README gives
a 24% upper bound for 11 first-round passes across all three prompts. That pools heterogeneous
conditions; it is kept unchanged as part of the published record, and this study does not use it.)

## Threats to validity

- **Construct.** The original suite shared the identity-role assumption with the example, so
  passing it did not show that a policy reads the role. Any suite can share an assumption with
  the specification; the expanded suite tests one, not all.
- **Internal.** Provider sampling settings are unknown and may vary between calls. The 8 December
  drafts ran on tool version 0.3.0 and the 10 December ones on 0.4.2; their prompts hash the same.
- **External.** One model, one small RBAC example, one region, two days. Results may not hold for
  larger policies, attribute-based rules, other models or later versions of Ergo.
- **Statistical.** Six, four and three drafts per group. See above.
- **Measurement.** Wall-clock times include the network and the client; cost is computed from
  list prices, not billed amounts; reasoning tokens are estimates.
- **Coverage.** Parity holds only on the cases generated. Outside the code's vocabulary (unknown
  roles, kinds or actions) the code gives no answer and nothing is checked.

The study does not establish: a general failure rate for Ergo; a vulnerability in AWS, Bedrock
or Cedar; that the Python rules are correct; equivalence outside the evaluated cases; or that
Ergo is better or worse than any other model.

## Reproducing the results offline

No model, cloud account or AWS charge is needed to re-check every published result:

```bash
git clone https://github.com/pkanna000/cedar-parity && cd cedar-parity
pip install -e ".[dev]"
pytest -q                                  # includes re-scoring every published policy and answer log
cedar-parity check results/published/2026-12-08-ergo-bedrock/ergo-draft.cedar
cedar-parity check --example rbac-users results/published/2026-12-08-ergo-bedrock/ergo-draft.cedar
python scripts/make_charts.py              # redraws docs/charts/ from the published files
```

The second `check` shows the 8 December draft at 198 of 384 on the expanded suite. To repeat the
model runs themselves (this costs money on your AWS account), use the commands listed in each
run folder's README.

## Versions and dates

| Item | Value |
|---|---|
| Runs | 8 December 2026 (2 drafts, 1 `decide`); 10 December 2026 (11 drafts, 3 `decide`) |
| cedar-parity | 0.3.0 (8 Dec drafts), 0.3.1 (8 Dec `decide`), 0.4.2 (10 Dec) |
| Client | macOS, Python 3.14 (3.14.6 on 10 Dec), boto3 1.44.20, cedarpy 4.12.2 |
| Prices and third-party figures | read 13 December 2026 |
| This document | 13 December 2026 |

## External references

- [Amazon Ergo 1.0 model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html), Amazon Bedrock User Guide: prices, inference profiles, effort levels.
- [Prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html), Amazon Bedrock User Guide.
- [Amazon Ergo](https://artificialanalysis.ai/models/amazon-ergo) and [methodology](https://artificialanalysis.ai/methodology), Artificial Analysis.
- [Cedar](https://www.cedarpolicy.com/) and [cedarpy](https://github.com/k9securityio/cedar-py).
