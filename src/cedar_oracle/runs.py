"""The two experiments: a model drafts Cedar (governed), or a model decides alone (naive)."""

from __future__ import annotations

import json
import re
from typing import Any

from .core import Case, Spec, check
from .models import Client, EmptyAnswer

DRAFT_SYSTEM = (
    "You translate authorization code into Cedar policies. Reproduce the code's exact "
    "behaviour, including any quirks or bugs, not what it was meant to do. "
    "Output only Cedar, in one ```cedar block."
)

DECIDE_SYSTEM = "You are an authorization engine. Answer with exactly one word: ALLOW or DENY."


def extract_cedar(text: str) -> str:
    m = re.search(r"```(?:cedar)?\s*(.*?)```", text, re.DOTALL)
    return (m.group(1) if m else text).strip()


def draft(spec: Spec, client: Client, repairs: int = 1) -> dict[str, Any]:
    """Stage 1: the model writes Cedar; Cedar decides; the oracle checks every case.

    Mismatches and validation errors are fed back for up to ``repairs`` rounds.
    """
    prompt = (
        f"{spec.schema_hint}\n\nTranslate the authorization rules in this code into Cedar:\n\n"
        + spec.source.read_text()
    )
    rounds: list[dict[str, Any]] = []
    for attempt in range(repairs + 1):
        try:
            policies = extract_cedar(client.ask(DRAFT_SYSTEM, prompt))
        except EmptyAnswer as exc:
            rounds.append({"attempt": attempt, "error": str(exc)})
            break
        result = check(spec, policies)
        rounds.append({"attempt": attempt, **result, "policies": policies})
        score = result["score"]
        if result["validation"]["valid"] and score.get("accuracy") == 1.0:
            break
        problems = (
            result["validation"]["errors"]
            if not result["validation"]["valid"]
            else score.get("mismatches", [])[:40]
        )
        prompt = (
            f"Your Cedar:\n```cedar\n{policies}\n```\n"
            f"Problems found by the oracle:\n{json.dumps(problems, indent=1, default=str)}\n"
            "Fix them. Output only the corrected Cedar."
        )
    final = rounds[-1] if rounds else {}
    return {
        "experiment": "draft",
        "spec": spec.name,
        "passed": bool(final.get("validation", {}).get("valid"))
        and final.get("score", {}).get("accuracy") == 1.0,
        "rounds_used": len(rounds),
        "usage": client.meter.summary(),
        "rounds": rounds,
    }


def decide(spec: Spec, client: Client) -> dict[str, Any]:
    """Stage 0: the model decides every request on its own, from the source code. No Cedar."""
    from .core import score

    source = spec.source.read_text()
    errors = 0

    def ask(case: Case) -> bool:
        nonlocal errors
        prompt = (
            f"Policy (as code):\n{source}\n\nRequest: {json.dumps(case.request())}\n"
            f"Entities: {json.dumps(list(case.entities))}\nALLOW or DENY?"
        )
        try:
            return "ALLOW" in client.ask(DECIDE_SYSTEM, prompt).upper()
        except EmptyAnswer:
            errors += 1
            return False

    result = score(spec, ask)
    return {
        "experiment": "decide",
        "spec": spec.name,
        "score": result,
        "empty_answers": errors,
        "usage": client.meter.summary(),
    }
