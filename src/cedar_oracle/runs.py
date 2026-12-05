"""The two experiments: a model drafts Cedar (governed), or a model decides alone (naive)."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .core import Case, Spec, check, score_decisions
from .models import Client, EmptyAnswer

DRAFT_SYSTEM = (
    "You translate authorization code into Cedar policies. Reproduce the code's exact "
    "behaviour, including any quirks or bugs, not what it was meant to do. "
    "Output only Cedar, in one ```cedar block."
)

DECIDE_SYSTEM = "You are an authorization engine. Answer with exactly one word: ALLOW or DENY."


class BudgetExceeded(RuntimeError):
    pass


def extract_cedar(text: str) -> str:
    m = re.search(r"```(?:cedar)?\s*(.*?)```", text, re.DOTALL)
    return (m.group(1) if m else text).strip()


def _effort_for(round_no: int, ladder: Sequence[str | None]) -> str | None:
    return ladder[min(round_no, len(ladder) - 1)] if ladder else None


def draft(spec: Spec, client: Client, repairs: int = 1, efforts: Sequence[str | None] = (None,),
          cache: bool = False) -> dict[str, Any]:
    """Stage 1: the model writes Cedar; Cedar decides; the oracle checks every case.

    Every round sends the same task prefix (schema hint and source code) first, so repair
    rounds keep full context and providers can serve the prefix from their prompt cache.
    ``efforts`` is a ladder: round N uses efforts[N], the last entry repeats. "medium,max"
    pays for max effort only when the first draft fails the oracle.
    """
    task = (
        f"{spec.schema_hint}\n\nTranslate the authorization rules in this code into Cedar:\n\n"
        f"```python\n{spec.source.read_text()}\n```"
    )
    prompt = task
    rounds: list[dict[str, Any]] = []
    for attempt in range(repairs + 1):
        effort = _effort_for(attempt, efforts)
        before = client.meter.summary()
        try:
            policies = extract_cedar(client.ask(DRAFT_SYSTEM, prompt, effort=effort, cache=cache))
        except EmptyAnswer as exc:
            rounds.append({"attempt": attempt, "effort": effort, "error": str(exc)})
            break
        after = client.meter.summary()
        result = check(spec, policies)
        rounds.append({
            "attempt": attempt,
            "effort": effort,
            "output_tokens": after["output_tokens"] - before["output_tokens"],
            "seconds": round(after["seconds_sum"] - before["seconds_sum"], 1),
            **result,
            "policies": policies,
        })
        score = result["score"]
        if result["validation"]["valid"] and score.get("accuracy") == 1.0:
            break
        problems = (
            result["validation"]["errors"]
            if not result["validation"]["valid"]
            else score.get("mismatches", [])[:40]
        )
        prompt = (
            f"{task}\n\nYour previous Cedar:\n```cedar\n{policies}\n```\n\n"
            f"The oracle replayed every case against the code above and found these problems:\n"
            f"{json.dumps(problems, indent=1, default=str)}\n\n"
            "Fix them. Output the complete corrected Cedar."
        )
    final = rounds[-1] if rounds else {}
    return {
        "experiment": "draft",
        "spec": spec.name,
        "efforts": list(efforts),
        "passed": bool(final.get("validation", {}).get("valid"))
        and final.get("score", {}).get("accuracy") == 1.0,
        "false_permits": final.get("score", {}).get("false_permits"),
        "rounds_used": len(rounds),
        "usage": client.meter.summary(),
        "rounds": rounds,
    }


def decide(spec: Spec, client: Client, effort: str | None = None, concurrency: int = 8,
           cache: bool = False, max_cost: float | None = None) -> dict[str, Any]:
    """Stage 0: the model decides every request on its own, from the source code. No Cedar.

    The policy source sits in the system prompt, identical for every call, so it can be
    cached. Calls run ``concurrency`` at a time. No answer counts as DENY and is reported.
    ``max_cost`` stops issuing new calls once the metered spend passes it.
    """
    system = f"{DECIDE_SYSTEM}\n\nPolicy (as code):\n```python\n{spec.source.read_text()}\n```"
    cases = spec.cases()
    stop = threading.Event()
    no_answer = skipped = 0
    lock = threading.Lock()

    def ask(case: Case) -> bool:
        nonlocal no_answer, skipped
        if stop.is_set():
            with lock:
                skipped += 1
            return False
        cost = client.meter.cost_usd()
        if max_cost is not None and cost is not None and cost >= max_cost:
            stop.set()
            with lock:
                skipped += 1
            return False
        prompt = f"Request: {json.dumps(case.request())}\nEntities: {json.dumps(list(case.entities))}\nALLOW or DENY?"
        try:
            answer = client.ask(system, prompt, effort=effort, cache=cache).upper()
        except EmptyAnswer:
            with lock:
                no_answer += 1
            return False
        return "ALLOW" in answer and "DENY" not in answer

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        got = list(pool.map(ask, cases))

    return {
        "experiment": "decide",
        "spec": spec.name,
        "effort": effort,
        "score": score_decisions(spec, cases, got),
        "no_answer": no_answer,
        "skipped_over_budget": skipped,
        "usage": client.meter.summary(),
    }
