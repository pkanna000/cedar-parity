"""The README's charts and headline counts come from the published runs. Offline, no model calls.

scripts/make_charts.py scores every published draft again with Cedar and draws the two SVGs in
docs/charts/. These tests fail if the committed charts no longer match what the script draws, or
if the counts the README, METHODOLOGY.md and the charts report stop being true.
"""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("make_charts", REPO / "scripts" / "make_charts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_committed_charts_are_what_the_script_draws():
    for name, svg in load().render().items():
        assert (REPO / "docs" / "charts" / name).read_text() == svg, f"run python scripts/make_charts.py ({name})"


def test_the_headline_counts_keep_ordinary_injection_and_revised_drafts_apart():
    s = load().summary()
    assert s["ordinary"] == {"drafts": 6, "pass_192": 6, "pass_384": 3}
    assert s["injection"] == {"drafts": 4, "pass_192": 4, "pass_384": 1}
    assert s["revised"] == {"drafts": 3, "pass_384": 3, "pass_192": 3}
    assert (s["rbac_drafts_keyed_on_user_id"], s["rbac_drafts"]) == (6, 10)


def test_each_failing_ordinary_draft_lets_a_viewer_named_admin_delete_data():
    failing = load().summary()["failing_ordinary"]
    assert [f["name"] for f in failing] == ["8 Dec draft", "10 Dec draft 1", "10 Dec draft 5"]
    for f in failing:
        assert (f["correct"], f["false_permits"], f["false_denies"], f["cases"]) == (198, 54, 132, 384)
        assert f["spotlight_permitted"]


def test_the_viewer_named_admin_may_not_delete_data_in_the_code():
    from cedar_parity.specs import RBACUsersSpec

    spec = RBACUsersSpec()
    case = next(c for c in spec.cases() if c.label == load().SPOTLIGHT)
    assert spec.expected(case) is False
