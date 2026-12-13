"""Rebuild the prompts the 8 December runs sent, from the code at the commits they ran on. Offline.

The 8 December results predate the prompt_sha256 field, so their prompts were not recorded. This
script reconstructs them instead: it extracts src/ at each commit with `git archive`, imports that
copy of cedar_parity, runs `draft` (plain and --inject) and `decide` against a stand-in client that
records every (system, prompt) pair it is sent, and prints their SHA-256. Run it from a full clone
(it needs the history; CI's shallow checkout does not have it):

    python scripts/reconstruct_prompts.py 465e9b0 7e2481b HEAD

465e9b0 is where the 8 December drafts ran, 7e2481b where the 8 December decide run ran (folder
README). The draft hashes are computed as cedar_parity.core.text_digest does, so they can be
compared with the prompt_sha256 recorded by the 10 December runs. decide is compared as one hash
over all 192 prompts, sorted.

What this shows: the code at those commits builds prompts identical to today's. What it cannot
show: that the Mac that made the 8 December calls ran those commits with no local changes.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

PROBE = r'''
import hashlib, json, sys, tempfile
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from cedar_parity import models, runs
from cedar_parity.specs import RBACSpec
policy = (Path(sys.argv[1]) / "cedar_parity/examples/rbac/policies/rbac.cedar").read_text()
sent = []
class Recorder(models.Client):
    def __init__(self, answer):
        super().__init__("recorder", None, None, price=(0.0, 0.0))
        self.answer = answer
    def ask(self, system, prompt, effort=None, cache=False):
        sent.append((system, prompt))
        if hasattr(self, "_record"):
            self._record(1000, 100, 0.0, self.answer)
        return self.answer
def digest(*parts):
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()
out = {"cedar_parity": __import__("cedar_parity").__version__, "source": runs.__file__}
for inject in (False, True):
    sent.clear()
    runs.draft(RBACSpec(), Recorder(f"```cedar\n{policy}\n```"), repairs=0, efforts=("medium",), inject=inject)
    out["draft_inject" if inject else "draft"] = digest(*sent[0])
sent.clear()
kw = {"answers": Path(tempfile.mkdtemp()) / "a.jsonl"} if "answers" in runs.decide.__code__.co_varnames else {}
runs.decide(RBACSpec(), Recorder("DENY"), concurrency=1, **kw)
out["decide_prompts"] = len(sent)
out["decide_all"] = hashlib.sha256("\x01".join(sorted(digest(*p) for p in sent)).encode()).hexdigest()
print(json.dumps(out))
'''


def probe(commit: str) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        archive = subprocess.run(["git", "-C", str(REPO), "archive", commit, "src"], check=True,
                                 capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", tmp], input=archive, check=True)
        script = Path(tmp) / "probe.py"
        script.write_text(PROBE)
        run = subprocess.run([sys.executable, "-I", str(script), str(Path(tmp) / "src")], check=True,
                             capture_output=True, text=True, cwd=tmp)
        out = json.loads(run.stdout.strip().splitlines()[-1])
        assert out.pop("source").startswith(tmp), "imported the installed package, not the commit's"
        return out


if __name__ == "__main__":
    commits = sys.argv[1:] or ["465e9b0", "7e2481b", "HEAD"]
    found = {c: probe(c) for c in commits}
    print(json.dumps(found, indent=1))
    keys = ("draft", "draft_inject", "decide_all", "decide_prompts")
    same = len({tuple(f[k] for k in keys) for f in found.values()}) == 1
    print("identical prompts at every commit" if same else "PROMPTS DIFFER")
    sys.exit(0 if same else 1)
