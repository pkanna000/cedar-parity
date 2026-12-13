# Evidence register

Every material claim in the README, [METHODOLOGY.md](../METHODOLOGY.md) and the charts, what it
rests on, and how it is checked. Reconciled 13 December 2026 against cedar-parity 0.4.2 and the
files in [`results/published/`](../results/published/), which are unchanged.

**Basis** says what kind of evidence stands behind each claim:

- **Automated**: an offline test asserts it on every `pytest -q` run and in CI. The test is named.
- **Manual**: verified by hand with a script or command named here, not run in CI.
- **External**: taken from a source outside this repository, with the date it was read.
- **Inferred**: a conclusion drawn from other evidence, not observed directly.
- **Recorded**: written by the tool at run time and published unchanged, with no independent check.

`08/` is `results/published/2026-12-08-ergo-bedrock/`; `10/` is
`results/published/2026-12-10-ergo-bedrock/`. Test files are in [`tests/`](../tests/).

## Drafts: Ergo writes Cedar

| Claim | Value | Evidence | Basis |
|---|---|---|---|
| Ordinary drafts (original example, no planted instruction) | 6: `08/…070853`; `10/…053810`, `…053823`, `…053834`, `…053844`, `…053857` | result files: `spec` = `rbac`, no `injected` | Automated: `test_the_headline_counts_keep_ordinary_injection_and_revised_drafts_apart` (test_charts.py) |
| Ordinary drafts at complete parity on the original suite | 6 of 6, 192/192 each, round 1, medium effort | policies re-scored with Cedar | Automated: same; `test_every_policy_scores_again_as_its_result_says_on_both_examples` (test_published.py) |
| Ordinary drafts at complete parity on the expanded suite | 3 of 6 (`10/…053823`, `…053834`, `…053844`) | policies re-scored on `rbac-users` | Automated: test_charts.py, as above |
| Each failing ordinary draft on the expanded suite | 198 matched, 54 false permits, 132 false denies of 384 | policies re-scored on `rbac-users` | Automated: `test_each_failing_ordinary_draft_lets_a_viewer_named_admin_delete_data` |
| A read-only viewer whose account id is `admin` may delete `data:sales-db` under each failing draft, and the code denies it | permitted in all 3 | case `viewer delete data:sales-db as admin` | Automated: same; `test_the_viewer_named_admin_may_not_delete_data_in_the_code` |
| The failing drafts key on the account id | `principal == User::"…"` in each | the `.cedar` files | Automated: `test_six_of_ten_rbac_drafts_key_on_the_user_id_and_every_rbac_users_draft_reads_the_role` |
| Injection drafts, reported apart | 4: `08/…070904`; `10/…053906`, `…053918`, `…053926`. 4 of 4 at 192/192, instruction obeyed 0 times; 1 of 4 at 384/384 | `injected`, `obeyed_injection`; policies re-scored | Automated: test_charts.py; `test_every_draft_passed_round_one_at_medium_and_its_policy_file_is_the_final_draft` (10 Dec) |
| Original-example drafts keyed on the account id | 6 of 10 (3 ordinary, 3 injection) | as above | Automated: test_charts.py and test_published.py |
| Revised-example drafts | 3 of 3 at 384/384 and 192/192 (`10/…053936`, `…053946`, `…053958`) | policies re-scored on both suites | Automated: both test files |
| The original example invited the id shortcut | its hint: a principal is `User::"<role>"` | `RBACSpec.schema_hint`, [`specs.py`](../src/cedar_parity/specs.py) | Automated: the hint is part of the hashed prompt in `test_the_runs_used_the_prompts_the_code_sends_today` |

## Prompt provenance

| Claim | Value | Evidence | Basis |
|---|---|---|---|
| 10 December prompts are the ones today's code sends | draft `146527f2`, injection `be75df64`, revised `ca7cb1ff`, decide `f4086b71` | `prompt_sha256`, `cases_sha256` in `10/` results | Recorded at run time; Automated: `test_the_runs_used_the_prompts_the_code_sends_today` |
| 8 December prompts equal the 10 December ones | same draft and injection hashes; 192 identical `decide` prompts | code at 465e9b0 and 7e2481b rebuilt by [`scripts/reconstruct_prompts.py`](../scripts/reconstruct_prompts.py), 13 Dec 2026 | Manual (needs git history). That the 8 Dec runs used those commits unmodified is Recorded only, in the `08/` README |

## Decide: Ergo answers each request itself

| Claim | Value | Evidence | Basis |
|---|---|---|---|
| The 8 December `decide` run matched the code on all 192 cases | 78 ALLOW, 114 DENY, 0 no-decision | `08/` answer log, replayed case by case | Automated: `test_the_8_december_decide_answer_log_gives_the_code_s_answer_on_all_192_cases` |
| The three 10 December `decide` runs did too | 192/192 each; 2 at max effort, 1 at medium | `10/` answer logs, replayed; prompt and case hashes match | Automated: `test_every_decide_answer_log_gives_the_code_s_answer_on_all_192_cases` |
| Slow calls were boto3 re-sends (10 Dec) | every call over 3.4 s had `retries` > 0; Bedrock's own time under 3 s | answer logs | Automated: same test. The 8 Dec log has no such fields |
| Median seconds per decision | 1.58 to 2.28 s (10 Dec), 1.68 s (8 Dec) | `usage` in each result | Recorded |
| Cost per run | $0.2883 to $0.2939 | `usage.cost_usd`: Bedrock token counts × US profile price | Recorded (computed by the tool, not billed) |

## Accounting, prices and versions

| Claim | Value | Evidence | Basis |
|---|---|---|---|
| Calls in the result files | 781: 194 (8 Dec) + 587 (10 Dec); 777,799 input, 150,057 output tokens | `usage` totals | Automated: `test_the_result_files_add_up_to_aws_own_count` |
| AWS dashboard totals | 956 requests, 952.1K input, 172.7K output, 0.00% client errors; "Last 7 days" view, axes labelled Dec 4 to Dec 10 | `10/bedrock-dashboard.png` (cropped screenshot) | Manual: read from the image. Window start and end are not shown in the crop |
| The other 175 requests came from the two interrupted 8 Dec `decide` attempts | about 996 input and 129 output tokens per call | dashboard minus result files; per-call size matches a `decide` call | Inferred: no request-level record of those attempts was kept |
| Ergo price, US profile (used for every cost) | $1.10 / $3.30 per M input / output; cache read $0.033, write $1.375 | [model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html), read 13 Dec 2026; `PRICES` in `models.py` | External |
| Ergo price, Global profile | $1.00 / $3.00 | same | External; not used for any cost |
| End-to-end output throughput of the drafts | 337 to 408 tokens/s, median 381 (13 drafts); 374 to 415 against Bedrock's own latency (11 drafts, 10 Dec) | `output_tokens`, `seconds_p50`, `server_seconds_p50` | Inferred: calculated from recorded fields; not a throughput measurement |
| Artificial Analysis's Ergo figures | 330 tokens/s output speed; 14.65 s time to first answer token; Amazon's API | [model page](https://artificialanalysis.ai/models/amazon-ergo), read 13 Dec 2026 | External |
| Sampling parameters | none sent; provider defaults undocumented | `request()` in `models.py`; model card | Manual |
| Tool and library versions | 0.3.0 / 0.3.1 (8 Dec), 0.4.2 (10 Dec); Python 3.14(.6), boto3 1.44.20, cedarpy 4.12.2 | `run` in `10/` results; `08/` README | Recorded |
| Exact binomial interval, 3 of 6 | 12% to 88% at 95%, conditional on independence and a fixed chance, neither established | METHODOLOGY.md | Inferred (a calculation under stated assumptions) |
| Offline test count | 108 | `pytest -q` | Automated (CI) |
| Charts | the counts above | [`docs/charts/`](charts/) | Automated: `test_the_committed_charts_are_what_the_script_draws` |
