"""Time Cedar and the existing code on the rbac example: the numbers behind the README's performance table.

Offline, no model calls. From a checkout with the package installed (pip install -e .):

    python scripts/time_cedar.py > results/published/2026-12-09-offline-checks/cedar-timing.json

Each timing runs ROUNDS rounds of RUNS repeats, after one warm-up, in this process, so none of them
makes a network call. The rounds show how much a shared machine moves the numbers: on a 4-vCPU cloud VM
a median could differ by up to 2x between runs. Compare these with a model's time per decision
only with that in mind: the model's times include the trip to the provider.
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import time
from collections.abc import Callable
from importlib import metadata
from pathlib import Path

from cedar_parity import __version__
from cedar_parity.core import cedar_decide_all, cedar_decides, check
from cedar_parity.specs import RBACSpec

RUNS = 200
ROUNDS = 3
PUBLISHED = Path(__file__).resolve().parents[1] / "results" / "published" / "2026-12-08-ergo-bedrock"
ERGO_DRAFT = PUBLISHED / "ergo-draft.cedar"


def timed(fn: Callable[[], object], runs: int = RUNS, rounds: int = ROUNDS) -> dict:
    fn()  # warm-up
    every, medians = [], []
    for _ in range(rounds):
        ms = []
        for _ in range(runs):
            start = time.perf_counter()
            fn()
            ms.append((time.perf_counter() - start) * 1000)
        medians.append(round(statistics.median(ms), 3))
        every += ms
    every.sort()
    return {"median_ms": round(statistics.median(every), 3), "p95_ms": round(every[round(0.95 * (len(every) - 1))], 3),
            "min_ms": round(every[0], 3), "max_ms": round(every[-1], 3), "round_medians_ms": medians}


def main() -> dict:
    spec = RBACSpec()
    policy = spec.reference.read_text()
    cases = spec.cases()
    n = len(cases)
    ergo = ERGO_DRAFT.read_text()
    timings = {
        f"check: schema validation, {n} Cedar decisions and {n} answers from the code": timed(
            lambda: check(spec, policy)),
        f"{n} Cedar decisions, batched (one parse)": timed(lambda: cedar_decide_all(policy, cases)),
        f"{n} Cedar decisions, one call each": timed(lambda: [cedar_decides(policy, c) for c in cases]),
        f"{n} Cedar decisions, batched, with Ergo's draft (ergo-draft.cedar)": timed(
            lambda: cedar_decide_all(ergo, cases)),
        f"{n} answers from the code (the Python engine)": timed(lambda: [spec.expected(c) for c in cases]),
    }
    batched = timings[f"{n} Cedar decisions, batched (one parse)"]["median_ms"]
    one_each = timings[f"{n} Cedar decisions, one call each"]["median_ms"]
    ergo_batched = timings[f"{n} Cedar decisions, batched, with Ergo's draft (ergo-draft.cedar)"]["median_ms"]
    return {
        "cases": n,
        "runs": RUNS,
        "rounds": ROUNDS,
        "policy": "the reference policy, unless a timing names Ergo's draft",
        "per_decision_ms": {"batched": round(batched / n, 4), "one_call_each": round(one_each / n, 4),
                            "batched_ergo_draft": round(ergo_batched / n, 4)},
        "timings": timings,
        "machine": {"system": platform.system(), "machine": platform.machine(), "cpus": os.cpu_count(),
                    "python": platform.python_version()},
        "versions": {"cedar_parity": __version__, "cedarpy": metadata.version("cedarpy")},
    }


if __name__ == "__main__":
    print(json.dumps(main(), indent=1))
