# cedar-policy-oracle

**Let an LLM write your Cedar policies. Prove them against the code they replace before they ship.**

[![ci](https://github.com/pkanna000/cedar-policy-oracle/actions/workflows/ci.yml/badge.svg)](https://github.com/pkanna000/cedar-policy-oracle/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)

AI agents need authorization, and most teams still have it buried in application code:
role dictionaries, `if` chains, allow-lists. Moving that to [Cedar](https://www.cedarpolicy.com/)
makes it reviewable and analyzable, and LLMs are now good enough to do the translation.
But a model that is 99% right about authorization is a security bug, not a tool.

`cedar-policy-oracle` closes that gap with one rule:

> **The model writes the policy. The engine decides. The oracle proves it.**

Your existing authorization code becomes the oracle. Every policy a model drafts is
validated against your Cedar schema and replayed against the old code on every
principal × resource × action case. Mismatches go back to the model once. Nothing ships
unless it matches exactly, with zero false permits.

```mermaid
flowchart LR
    A[Your auth code<br/>engine.py] -->|source| M[LLM drafts Cedar]
    M --> V{Schema valid?}
    V -- no --> M
    V -- yes --> O[Replay every case:<br/>Cedar vs your code]
    O -- mismatches --> M
    O -- 100% match --> S[Ship .cedar<br/>Cedar decides at runtime]
```

## 60-second start (no model, no cloud account)

```bash
git clone https://github.com/pkanna000/cedar-policy-oracle && cd cedar-policy-oracle
pip install -e ".[dev]"

cedar-oracle check          # reference Cedar port vs the Python engine: 192/192
cedar-oracle redteam        # a naive "Cedar-compatible" matcher vs real Cedar: 5 fail-open
cedar-oracle redteam --evaluator guarded   # the fix: 0 fail-open
pytest -q                   # 13 offline tests, including drafting-mistake mutants
```

## Run it with a model

Any Bedrock model, or any OpenAI-compatible endpoint (OpenRouter, LiteLLM, vLLM, SGLang).

```bash
pip install -e ".[bedrock]"

# Stage 1, governed: the model writes Cedar, the oracle checks it (one repair round)
cedar-oracle draft  --model us.amazon.ergo-1.0 --effort medium
cedar-oracle draft  --model anthropic.claude-3-5-sonnet-20241022-v2:0

# Stage 0, naive: the model decides every request itself, no Cedar
cedar-oracle decide --model us.amazon.ergo-1.0 --effort low

# Same thing through OpenRouter
export OPENROUTER_API_KEY=...
cedar-oracle draft --provider openai --model amazon/ergo-1.0
```

Each run writes JSON to `results/` with accuracy, **false permits**, false denies, repair
rounds, tokens, latency and `cost_usd`.

## Results

First comparison: Amazon Ergo-1.0 (open-weight, released 1 Dec 2026) against a
non-reasoning baseline, on the 192-case RBAC example.

| Model | Experiment | Exact match | False permits | Repair rounds | Cost per run |
|---|---|---|---|---|---|
| Ergo-1.0 (`us.amazon.ergo-1.0`, effort medium) | draft | _pending_ | _pending_ | _pending_ | _pending_ |
| Claude 3.5 Sonnet v2 | draft | _pending_ | _pending_ | _pending_ | _pending_ |
| Ergo-1.0, effort low | decide (model alone) | _pending_ | _pending_ | n/a | _pending_ |
| Claude 3.5 Sonnet v2 | decide (model alone) | _pending_ | _pending_ | n/a | _pending_ |
| Hand-written reference | check | 192/192 | 0 | n/a | $0 |

Raw outputs are in [`results/published/`](results/). Run them yourself and open a PR with
your model's row.

## What it already found, before any model was called

1. **A latent bug in the "before" code.** `examples/rbac/engine.py` grants analysts
   `execute` on agents matching `*-read-only`, but its wildcard check only handles a
   trailing `*`, so no real agent ever matches. The reference Cedar port is
   bug-compatible; a model that "fixes" it scores 191/192 with one false permit, and the
   oracle says so. Translating code to policy surfaces bugs you did not know you had.
2. **Lightweight Cedar fallbacks can fail open.** The red-team suite compares any
   evaluator with real Cedar. A regex matcher of the kind some frameworks ship when the
   real engine is not installed allowed **5 of 10** requests that Cedar denies: it ignored
   principal and resource scope, `when`/`unless` conditions and action lists. The guarded
   version refuses unsupported syntax and fails open **0** times.
3. **Equivalence testing has a blind spot.** A drafted policy that drops a role check
   still scores 192/192 when every existing role already holds that permission. It only
   bites when a new role appears. Keep human review in the loop; the oracle narrows what
   reviewers must look at, it does not replace them.

## Use it on your own authorization code

Implement a `Spec` (see [`src/cedar_oracle/examples.py`](src/cedar_oracle/examples.py)):

```python
class MySpec:
    name = "billing"
    source = Path("app/auth/billing_rules.py")     # what the model translates
    schema = Path("policies/schema.json").read_text()
    schema_hint = "Entities: User{role}, Invoice{owner, amount}; actions view, pay, refund."

    def cases(self) -> list[Case]: ...             # enumerate principal x resource x action
    def oracle(self, case: Case) -> bool: ...      # call your existing code
```

Point `redteam.run()` at your own evaluator to check it against real Cedar:

```python
from cedar_oracle.redteam import run
print(run(lambda policies, case: my_engine(policies).is_allowed(case.request())))
```

## Cost notes

Drafting a policy set is cheap: a few cents per run on current models. Model-alone
decisions are the expensive experiment, one call per case. Always-reasoning models such
as Ergo spend output tokens on reasoning, so the client raises `max_tokens` to at least
8,192 for them and treats an empty answer as an error, never as a decision.

## Limitations

- Equivalence is only as good as the cases: enumerate the dimensions your code actually
  branches on, and add cases for roles and resources you expect to add.
- It proves the new policy matches the old behaviour, bugs included. Fixing behaviour is a
  separate, reviewed change.
- Prices in `models.py` are list prices at time of writing; pass `--price IN,OUT`.
- Reasoning-effort field names for new models can change; the Bedrock client keeps that in
  one place.

## Roadmap

- More example specs: ABAC with context conditions, multi-tenant resources.
- Cedar's symbolic analysis to catch blind spots equivalence testing cannot.
- A GitHub Action that runs `cedar-oracle check` on every policy pull request.

Contributions welcome: a new example spec, a model's results row, or a red-team case your
evaluator gets wrong.

## License

MIT. Built on [Cedar](https://github.com/cedar-policy/cedar) and
[cedarpy](https://github.com/k9securityio/cedar-py).
