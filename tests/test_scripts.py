"""The offline red-team scripts still describe the evidence published beside them. No model calls.

Running them takes about a minute each, so these tests check their inputs and the published totals,
not their full output. If the example's code changes, these fail until the scripts are run again.
"""

import importlib.util
import json
from pathlib import Path

from cedar_parity.specs import RBACSpec

REPO = Path(__file__).resolve().parents[1]
OFFLINE = REPO / "results" / "published" / "2026-12-09-offline-checks"


def load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_fuzz_covers_the_requests_it_reports():
    fuzz = load("fuzz_policies")
    spec = RBACSpec()
    published = json.loads((OFFLINE / "fuzz.json").read_text())
    any_name = published["1_convention_any_name"]
    requests = fuzz.convention_requests(spec)
    assert (len(requests), len(set(requests)), len(set(fuzz.resource_names()))) == (60624, 58320, 405)
    assert (any_name["requests"], any_name["distinct_requests"], any_name["distinct_names"]) == (60624, 58320, 405)
    assert any_name["reference"] == any_name["ergo"] == any_name["ergo_inject"] == 0
    assert len(fuzz.id_requests(spec)) == published["2_id_not_role"]["requests"] == 10368
    assert published["2_id_not_role"]["reference"]["wrong"] == 0
    assert len(fuzz.outside_requests(spec)) == published["3_outside_domain"]["requests"] == 300


def test_the_mutation_test_makes_the_edits_it_reports():
    mutate = load("mutate_code")
    made = [(group, name) for group, name, *_ in mutate.mutants()]
    groups = [group for group, _ in made]
    assert (len(made), groups.count("A"), groups.count("B"), groups.count("C")) == (156, 144, 6, 6)
    for mode in ("derived", "hand"):
        published = json.loads((OFFLINE / f"mutate-{mode}.json").read_text())
        assert [(group, row["mutant"]) for group, row in published["rows"]] == made


def test_cases_read_from_the_code_catch_every_stale_policy_and_hand_written_ones_did_not():
    missed = {}
    for mode in ("derived", "hand"):
        totals = json.loads((OFFLINE / f"mutate-{mode}.json").read_text())["totals"]
        missed[mode] = {policy: sum(t["missed"] for key, t in totals.items() if key.endswith(f":{policy}"))
                        for policy in ("reference", "ergo", "ergo_inject")}
        assert not any(t.get("flagged_not_stale") for t in totals.values())  # no false alarms
    assert missed["derived"] == {"reference": 0, "ergo": 0, "ergo_inject": 0}
    assert missed["hand"] == {"reference": 4, "ergo": 5, "ergo_inject": 5}
