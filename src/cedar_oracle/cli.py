"""cedar-oracle command line.

  cedar-oracle check   [--example rbac] [POLICY]      score a .cedar file (default: the reference)
  cedar-oracle draft   --model M [--provider bedrock|openai]   a model writes Cedar, oracle checks
  cedar-oracle decide  --model M [--provider bedrock|openai]   a model decides alone (no Cedar)
  cedar-oracle redteam [--evaluator naive|guarded]     differential test against real Cedar
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from .core import check
from .examples import SPECS


def _client(args):
    price = tuple(float(x) for x in args.price.split(",")) if args.price else None
    if args.provider == "bedrock":
        from .models import BedrockClient

        return BedrockClient(args.model, args.region, args.max_tokens, args.effort, price)
    from .models import OpenAICompatClient

    return OpenAICompatClient(args.model, args.base_url, args.max_tokens, args.effort, price)


def _save(out: dict, args, kind: str) -> Path:
    results = Path(args.results)
    results.mkdir(parents=True, exist_ok=True)
    tag = getattr(args, "model", None) or "reference"
    tag = tag.replace(":", "_").replace("/", "_")
    path = results / f"{kind}-{tag}-{datetime.now():%Y%m%d-%H%M%S}.json"
    path.write_text(json.dumps(out, indent=1, default=str))
    return path


def _brief(out: dict) -> dict:
    def trim(d):
        if isinstance(d, dict):
            return {k: trim(v) for k, v in d.items() if k not in ("mismatches", "policies", "rows")}
        if isinstance(d, list):
            return [trim(x) for x in d]
        return d

    return trim(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cedar-oracle", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", default="results", help="where JSON results are written")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="score a Cedar policy file against the oracle")
    c.add_argument("policy", nargs="?", type=Path)
    c.add_argument("--example", default="rbac", choices=sorted(SPECS))

    for name in ("draft", "decide"):
        p = sub.add_parser(name)
        p.add_argument("--example", default="rbac", choices=sorted(SPECS))
        p.add_argument("--model", required=True, help="e.g. us.amazon.ergo-1.0 or amazon/ergo-1.0")
        p.add_argument("--provider", choices=["bedrock", "openai"], default="bedrock")
        p.add_argument("--region", default="us-east-1")
        p.add_argument("--base-url", default="https://openrouter.ai/api/v1")
        p.add_argument("--max-tokens", type=int, default=16000)
        p.add_argument("--effort", choices=["low", "medium", "high", "max"])
        p.add_argument("--price", help="USD per million tokens as IN,OUT, e.g. 1,3")
        if name == "draft":
            p.add_argument("--repairs", type=int, default=1)

    r = sub.add_parser("redteam", help="differential test of a Cedar evaluator against real Cedar")
    r.add_argument("--evaluator", choices=["naive", "guarded"], default="naive")

    args = ap.parse_args(argv)

    if args.cmd == "check":
        spec = SPECS[args.example]()
        path = args.policy or spec.reference
        out = {"experiment": "check", "spec": spec.name, "policy": str(path), **check(spec, path.read_text())}
        ok = out["validation"]["valid"] and out["score"].get("accuracy") == 1.0
    elif args.cmd == "redteam":
        from . import redteam

        fn = redteam.naive_matcher if args.evaluator == "naive" else redteam.guarded_matcher
        out = {"experiment": "redteam", "evaluator": args.evaluator, **redteam.run(fn)}
        for row in out["rows"]:
            print(f"{row['result']:11} cedar={row['cedar']!s:5} evaluator={row['evaluator']!s:5}  {row['case']}")
        ok = out["fail_open"] == 0
    else:
        from . import runs

        spec = SPECS[args.example]()
        client = _client(args)
        out = runs.draft(spec, client, args.repairs) if args.cmd == "draft" else runs.decide(spec, client)
        ok = out.get("passed", True)

    path = _save(out, args, args.cmd)
    print(json.dumps(_brief(out), indent=1, default=str))
    print(f"\nFull result: {path}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
