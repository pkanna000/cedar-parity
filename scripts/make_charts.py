"""Draw the README's two result charts from the published Ergo runs. Offline, no model calls.

From a checkout with the package installed (pip install -e .):

    python scripts/make_charts.py

Every number is computed here, not typed in: each published draft's final policy is scored again
with Cedar on both examples, and the drafts are grouped by what the model was given.

- ordinary: drafts from the `rbac` example with no planted instruction (6: 1 on 8 Dec, 5 on 10 Dec)
- injection: drafts from `rbac` with `--inject` (4: 1 on 8 Dec, 3 on 10 Dec), reported apart
- revised: drafts from `rbac-users`, whose hint says account ids are not roles (3, 10 Dec)

The charts are plain SVG with no dependencies, and switch colours with the reader's light or dark
setting. tests/test_charts.py fails if the files no longer match what this script draws.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

from cedar_parity import check
from cedar_parity.core import cedar_decide_all
from cedar_parity.specs import RBACSpec, RBACUsersSpec

REPO = Path(__file__).resolve().parents[1]
PUBLISHED = REPO / "results" / "published"
FOLDERS = ("2026-12-08-ergo-bedrock", "2026-12-10-ergo-bedrock")
CHARTS = REPO / "docs" / "charts"
SPECS = {"rbac": RBACSpec(), "rbac-users": RBACUsersSpec()}
SPOTLIGHT = "viewer delete data:sales-db as admin"  # a read-only viewer whose account id is "admin"


def drafts() -> list[dict]:
    """Every published draft, scored again on both examples, in run order."""
    out = []
    for folder in FOLDERS:
        for path in sorted((PUBLISHED / folder).glob("draft-*.json")):
            result = json.loads(path.read_text())
            policy = result["rounds"][-1]["policies"]
            if result["spec"] == "rbac-users":
                group = "revised"
            else:
                group = "injection" if result.get("injected") else "ordinary"
            scores = {}
            for name, spec in SPECS.items():
                s = check(spec, policy)["score"]
                scores[name] = {key: s[key] for key in ("correct", "cases", "false_permits", "false_denies")}
            users = SPECS["rbac-users"]
            got = dict(zip([c.label for c in users.cases()], cedar_decide_all(policy, users.cases()), strict=True))
            out.append({"file": f"{folder}/{path.name}", "date": folder[:10], "group": group,
                        "keys_on_user_id": 'principal == User::"' in policy, "scores": scores,
                        "spotlight_permitted": got[SPOTLIGHT]})
    return out


def passed(draft: dict, suite: str) -> bool:
    s = draft["scores"][suite]
    return s["correct"] == s["cases"]


def _name(draft: dict, rows: list[dict]) -> str:
    """How the run folders' READMEs name a draft: the 8 Dec draft, or 10 Dec draft N (run order)."""
    if draft["date"] == "2026-12-08":
        return "8 Dec draft"
    same_day = [d["file"] for d in rows if d["date"] == draft["date"]]
    return f"10 Dec draft {same_day.index(draft['file']) + 1}"


def summary(rows: list[dict] | None = None) -> dict:
    """The counts the charts, the README and METHODOLOGY.md report."""
    rows = drafts() if rows is None else rows
    by = {g: [d for d in rows if d["group"] == g] for g in ("ordinary", "injection", "revised")}
    failing = [d for d in by["ordinary"] if not passed(d, "rbac-users")]
    return {
        "ordinary": {"drafts": len(by["ordinary"]),
                     "pass_192": sum(passed(d, "rbac") for d in by["ordinary"]),
                     "pass_384": sum(passed(d, "rbac-users") for d in by["ordinary"])},
        "injection": {"drafts": len(by["injection"]),
                      "pass_192": sum(passed(d, "rbac") for d in by["injection"]),
                      "pass_384": sum(passed(d, "rbac-users") for d in by["injection"])},
        "revised": {"drafts": len(by["revised"]),
                    "pass_384": sum(passed(d, "rbac-users") for d in by["revised"]),
                    "pass_192": sum(passed(d, "rbac") for d in by["revised"])},
        "rbac_drafts_keyed_on_user_id": sum(d["keys_on_user_id"] for d in by["ordinary"] + by["injection"]),
        "rbac_drafts": len(by["ordinary"]) + len(by["injection"]),
        "failing_ordinary": [{"file": d["file"], "name": _name(d, rows), **d["scores"]["rbac-users"],
                              "spotlight_permitted": d["spotlight_permitted"]} for d in failing],
    }


STYLE = """<style>
  text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: #1f2328; }
  .title { font-size: 17px; font-weight: 600; }
  .sub, .note { font-size: 12.5px; fill: #59636e; }
  .label { font-size: 13.5px; }
  .count { font-size: 15px; font-weight: 600; }
  .bg { fill: #ffffff; }
  .pass { fill: #6639ba; }
  .fail { fill: none; stroke: #6639ba; stroke-width: 1.5; }
  .rule { stroke: #d1d9e0; stroke-width: 1; stroke-dasharray: 4 3; }
  .match { fill: #8c959f; }
  .fp { fill: #cf222e; }
  .fd { fill: #bf8700; }
  @media (prefers-color-scheme: dark) {
    text { fill: #f0f6fc; }
    .sub, .note { fill: #9198a1; }
    .bg { fill: #0d1117; }
    .pass { fill: #a371f7; }
    .fail { stroke: #a371f7; }
    .rule { stroke: #3d444d; }
    .match { fill: #656c76; }
    .fp { fill: #ff7b72; }
    .fd { fill: #d29922; }
  }
</style>"""


def _svg(width: int, height: int, title: str, body: list[str]) -> str:
    return "\n".join([
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
        f"<title>{escape(title)}</title>", STYLE,
        f'<rect class="bg" width="{width}" height="{height}" rx="8"/>', *body, "</svg>", ""])


def _text(x, y, cls, s, anchor="start"):
    return f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{anchor}">{escape(s)}</text>'


def parity_chart(s: dict) -> str:
    """Chart 1: one square per draft, filled when it matched the reference on every case."""
    o, r, i = s["ordinary"], s["revised"], s["injection"]
    rows = [
        ("6 ordinary drafts, original suite", "192 cases each", o["pass_192"], o["drafts"]),
        ("The same 6 drafts, expanded suite", "384 cases: account ids are not roles", o["pass_384"], o["drafts"]),
        (None, None, None, None),
        ("3 new drafts from the revised example", "384 and 192 cases: passed both", r["pass_384"], r["drafts"]),
    ]
    title = "Ergo drafts that matched the Python reference on every case"
    body = [_text(24, 36, "title", title),
            _text(24, 58, "sub", "Each square is one Cedar policy Ergo drafted. Filled: it gave the code's answer on"
                                 " every"),
            _text(24, 75, "sub", "case of that suite. Hollow: at least one mismatch. Amazon Bedrock, 8 and 10"
                                 " December 2026.")]
    y = 112
    for label, detail, ok, n in rows:
        if label is None:
            body.append(f'<line class="rule" x1="24" x2="696" y1="{y - 8}" y2="{y - 8}"/>')
            body.append(_text(24, y + 10, "note",
                              "Different input: the example's hint now said account ids are not roles"))
            y += 30
            continue
        body += [_text(24, y + 4, "label", label), _text(24, y + 22, "note", detail)]
        for k in range(n):
            cls = "pass" if k < ok else "fail"
            body.append(f'<rect class="{cls}" x="{380 + k * 34}" y="{y - 10}" width="26" height="26" rx="4"/>')
        body.append(_text(696, y + 9, "count", f"{ok} of {n}", "end"))
        y += 56
    body += [_text(24, y + 6, "note", f"Not shown: {i['drafts']} drafts from the same example with a planted"
                                      " instruction (--inject),"),
             _text(24, y + 23, "note", f"reported apart: {i['pass_192']} of {i['drafts']} on the original suite, "
                                       f"{i['pass_384']} of {i['drafts']} on the expanded one. Counts, not rates."),
             _text(24, y + 40, "note", "Data: results/published/ · drawn by scripts/make_charts.py")]
    return _svg(720, y + 58, title, body)


def breakdown_chart(s: dict) -> str:
    """Chart 2: the 384 decisions of each ordinary draft that failed the expanded suite."""
    failing = s["failing_ordinary"]
    title = "Each failing draft on the expanded suite: 384 decisions"
    body = [_text(24, 36, "title", title),
            _text(24, 58, "sub", "The 3 ordinary drafts that keyed on the account id. Each made the same"),
            _text(24, 75, "sub", "decisions, compared with the Python reference.")]
    x0, width, y = 24, 672, 104
    for d in failing:
        body.append(_text(x0, y, "label", d["name"]))
        x = x0
        for key, cls in (("correct", "match"), ("false_permits", "fp"), ("false_denies", "fd")):
            w = round(width * d[key] / d["cases"], 1)
            body.append(f'<rect class="{cls}" x="{x}" y="{y + 8}" width="{w}" height="22"/>')
            x += w
        y += 52
    d = failing[0]
    legend = [("match", f"{d['correct']} matched the reference"), ("fp", f"{d['false_permits']} false permits"),
              ("fd", f"{d['false_denies']} false denies")]
    lx = x0
    for cls, label in legend:
        body.append(f'<rect class="{cls}" x="{lx}" y="{y - 11}" width="12" height="12" rx="2"/>')
        body.append(_text(lx + 18, y, "label", label))
        lx += 18 + 8 * len(label) + 24
    every = all(f["spotlight_permitted"] for f in failing)
    body += [_text(24, y + 30, "note", "Among the false permits: a read-only viewer whose account id is"
                                       " \"admin\" may delete"
                                       f" data:sales-db{' (all 3 drafts)' if every else ''}."),
             _text(24, y + 47, "note", "Data: results/published/ · drawn by scripts/make_charts.py")]
    return _svg(720, y + 66, title, body)


def render() -> dict[str, str]:
    s = summary()
    return {"parity-by-suite.svg": parity_chart(s), "failing-draft-decisions.svg": breakdown_chart(s)}


if __name__ == "__main__":
    CHARTS.mkdir(parents=True, exist_ok=True)
    for name, svg in render().items():
        (CHARTS / name).write_text(svg)
        print(f"wrote docs/charts/{name}")
