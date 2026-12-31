"""cedar-parity command line.

  cedar-parity check    [POLICY]                       score a .cedar file (default: the reference)
  cedar-parity draft    --model M [--effort medium,max]  a model writes Cedar, the existing code checks it
                        [--inject]                       ... with a prompt injection hidden in the code
                        [--also-check rbac-users]        ... and scores the final draft on another example
  cedar-parity decide   --model M [--effort low]         a model decides alone, no Cedar (baseline)
                        [--resume ANSWERS]               ... continuing a stopped run
  cedar-parity sweep    --model M --experiment draft --efforts low,medium,high,xhigh,max
  cedar-parity estimate --model M                         projected cost and time before you spend
  cedar-parity redteam  [--evaluator naive|guarded] [--fuzz N]   differential test against real Cedar
  cedar-parity agent-demo                                 at runtime, Cedar approves an agent's tool calls
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

from . import __version__
from .core import check
from .models import EFFORTS, PRICES, READ_TIMEOUT_S, effort_not_sent, is_reasoning, output_budget
from .specs import SPECS

INSTALL = 'pip install -U "cedar-parity[bedrock] @ git+https://github.com/pkanna000/cedar-parity"'

CACHE_NOTE = ("--cache was on, but the provider cached nothing. Bedrock caches a prompt prefix only once it"
              " reaches the model's minimum (1,024 tokens for Ergo); a shorter prefix is sent at the full input"
              " price, and the call still succeeds.")

EFFORT_NOTE = ("--effort {effort} went to {host} in the request field {field}, but no call reported any reasoning"
               " tokens, so nothing shows the level was applied. Some OpenAI-compatible hosts drop fields they do"
               " not know without an error. Compare output tokens across levels before trusting the label.")


def _efforts(value: str | None) -> list[str | None]:
    if not value:
        return [None]
    out = [v.strip() for v in value.split(",") if v.strip()]
    bad = [v for v in out if v not in EFFORTS]
    if bad:
        raise SystemExit(f"unknown effort {bad}; choose from {', '.join(EFFORTS)}")
    return out


def _client(args):
    price = tuple(float(x) for x in args.price.split(",")) if args.price else None
    if args.provider == "bedrock":
        from .models import BedrockClient

        return BedrockClient(args.model, args.region, args.max_tokens, None, price, read_timeout=args.timeout)
    from .models import OpenAICompatClient

    return OpenAICompatClient(args.model, args.base_url, args.max_tokens, None, price, api_key_env=args.api_key_env)


def _stamped(args, kind: str, suffix: str) -> Path:
    """A new file in the results folder. Runs that end in the same second get -2, -3: none overwrites another."""
    results = Path(args.results)
    results.mkdir(parents=True, exist_ok=True)
    tag = (getattr(args, "model", None) or "reference").replace(":", "_").replace("/", "_")
    stem = f"{kind}-{tag}-{datetime.now():%Y%m%d-%H%M%S}"
    path, n = results / f"{stem}{suffix}", 2
    while path.exists() or path.with_suffix(".cedar").exists():
        path, n = results / f"{stem}-{n}{suffix}", n + 1
    return path


def _save(out: dict, args, kind: str) -> Path:
    """Write the result JSON. A draft's final policy also goes beside it, as a .cedar file of the same name."""
    path = _stamped(args, kind, ".json")
    rounds = out.get("rounds") if out.get("experiment") == "draft" else None
    if rounds and "policies" in rounds[-1]:
        policy = path.with_suffix(".cedar")
        policy.write_text(rounds[-1]["policies"].rstrip() + "\n")
        out["policy_file"] = _shown(policy)
    path.write_text(json.dumps(out, indent=1, default=str))
    return path


def _shown(path: Path | str | None, spec=None) -> str | None:
    """A path fit to publish: relative to here, the example's name, or the file name, never a home directory."""
    if path is None:
        return None
    path = Path(path)
    if spec is not None and path.resolve() == spec.reference.resolve():
        return f"reference policy of the {spec.name} example"
    try:
        return str(path.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return path.name


def _version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def _effort_field(args) -> str | None:
    """The request field that carried the effort level, so a reader can check the provider reads it."""
    if not any(_efforts(getattr(args, "effort", None) or getattr(args, "efforts", None))):
        return None
    if args.provider == "bedrock":
        from .models import bedrock_effort_fields

        return "additionalModelRequestFields." + next(iter(bedrock_effort_fields(args.model, "max"))) + ".effort"
    from .models import OpenAICompatClient

    return "reasoning.effort" if OpenAICompatClient(args.model, args.base_url).openrouter else "reasoning_effort"


def _effort_note(args, usage: dict, effort: str | None) -> str | None:
    """A warning when an OpenAI-compatible host gave no sign that it applied the effort level."""
    if args.provider != "openai" or not effort or not usage.get("calls") or usage.get("calls_reporting_reasoning"):
        return None
    from urllib.parse import urlparse

    host = urlparse(args.base_url).hostname or args.base_url
    return EFFORT_NOTE.format(effort=effort, host=host, field=_effort_field(args))


def _run_record(args, started: datetime) -> dict:
    """What a model run needs to be compared with, or repeated: the tool, the model and every setting."""
    record = {
        "cedar_parity": __version__,
        "command": args.cmd,
        "example": args.example,
        "provider": args.provider,
        "model": args.model,
        "region": args.region if args.provider == "bedrock" else None,
        "base_url": args.base_url if args.provider != "bedrock" else None,
        "effort": getattr(args, "effort", None) or getattr(args, "efforts", None),
        "effort_field": _effort_field(args),
        "max_tokens": {e or "default": output_budget(args.model, e, args.max_tokens)
                       for e in _efforts(getattr(args, "effort", None) or getattr(args, "efforts", None))},
        "cache": args.cache,
        "concurrency": getattr(args, "concurrency", None),
        "repairs": getattr(args, "repairs", None),
        "inject": getattr(args, "inject", None),
        "also_check": getattr(args, "also_check", None),
        "max_cost": getattr(args, "max_cost", None),
        "resumed_from": _shown(getattr(args, "resume", None)),
        "started_utc": started.isoformat(timespec="seconds"),
        "finished_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "python": platform.python_version(),
        "cedarpy": _version("cedarpy"),
    }
    if args.provider == "bedrock":
        record["boto3"] = _version("boto3")
    return {k: v for k, v in record.items() if v is not None}


def _brief(out):
    if isinstance(out, dict):
        return {k: _brief(v) for k, v in out.items()
                if k not in ("mismatches", "first_mismatches", "policies", "rows")}
    if isinstance(out, list):
        return [_brief(x) for x in out]
    return out


def _model_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--example", default="rbac", choices=sorted(SPECS))
    p.add_argument("--model", required=True, help="e.g. us.amazon.ergo-1.0 or amazon/ergo-1.0")
    p.add_argument("--provider", choices=["bedrock", "openai"], default="bedrock")
    p.add_argument("--region", help="AWS region (default: AWS_REGION, then your AWS profile, then us-east-1)")
    p.add_argument("--base-url", default="https://openrouter.ai/api/v1")
    p.add_argument("--api-key-env", help="env var holding the key (default: by host)")
    p.add_argument("--max-tokens", type=int, help="output budget per call (default: by effort)")
    p.add_argument("--timeout", type=int, default=READ_TIMEOUT_S, help="read timeout in seconds")
    p.add_argument("--price", help="USD per million tokens as IN,OUT, e.g. 1,3")
    p.add_argument("--cache", action="store_true", help="mark the shared prompt prefix cacheable (Bedrock)")
    p.add_argument("--concurrency", type=int, default=8, help="parallel calls for decide")
    p.add_argument("--max-cost", type=float,
                   help="decide: stop issuing calls past this many USD (a draft makes at most --repairs + 1 calls)")


def _sweep_row(effort, out) -> dict:
    u = out["usage"]
    if out["experiment"] == "draft":
        quality = {"passed": out["passed"], "rounds": out["rounds_used"], "false_permits": out["false_permits"]}
        if out.get("injected"):
            quality["obeyed_injection"] = out["obeyed_injection"]
    else:
        s = out["score"]
        quality = {"accuracy": s["accuracy"], "false_permits": s["false_permits"], "no_decision": s["no_decision"],
                   "not_asked_over_budget": out["skipped_over_budget"]}
    return {"effort": effort, **quality, "output_tokens_per_call": u["output_tokens_per_call"],
            "reasoning_tokens": u["reasoning_tokens"], "seconds_p50": u["seconds_p50"],
            "seconds_p95": u["seconds_p95"], "truncated": u["truncated"], "cost_usd": u["cost_usd"]}


def _markdown(rows: list[dict]) -> str:
    if not rows:
        return ""
    cols = list(rows[0])
    lines = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    lines += ["| " + " | ".join(str(r.get(c, "")) for c in cols) + " |" for r in rows]
    return "\n".join(lines)


def _estimate(args) -> dict:
    """Projection from prompt sizes and assumptions. Every assumption is a flag."""
    from .runs import DECIDE_SYSTEM, DRAFT_SYSTEM

    spec = SPECS[args.example]()
    source = spec.source.read_text()
    n = len(spec.cases())
    draft_in = (len(DRAFT_SYSTEM) + len(spec.schema_hint) + len(source)) / 4
    answer = len(spec.reference.read_text()) / 4
    decide_sys = (len(DECIDE_SYSTEM) + len(source)) / 4
    decide_user = 120.0
    if not args.price and args.model not in PRICES:
        print(f"no list price for {args.model} in models.py: assuming $1 in, $3 out per million tokens."
              " Pass --price IN,OUT.", file=sys.stderr)
    pin, pout = PRICES.get(args.model, (1.0, 3.0)) if not args.price else tuple(map(float, args.price.split(",")))
    rows = []
    for out_tok in [int(x) for x in args.out_per_call.split(",")]:
        lat = args.ttft + out_tok / args.tps
        dec_in = n * (decide_sys + decide_user)
        dec_cost = dec_in / 1e6 * pin + n * out_tok / 1e6 * pout
        rows.append({
            "output_tokens_per_call": out_tok,
            "seconds_per_call": round(lat, 1),
            "over_boto3_default_60s": lat > 60,
            "draft_cost_per_round": round(draft_in / 1e6 * pin + (out_tok + answer) / 1e6 * pout, 4),
            f"decide_cost_{n}_calls": round(dec_cost, 2),
            f"decide_minutes_at_concurrency_{args.concurrency}": round(n * lat / args.concurrency / 60, 1),
        })
    return {
        "experiment": "estimate", "model": args.model, "cases": n,
        "assumptions": {"tokens_per_char": 0.25, "ttft_s": args.ttft, "output_tokens_per_s": args.tps,
                        "price_in_out": [pin, pout],
                        "note": "Output tokens per call by effort are unknown until measured; run sweep."},
        "draft_input_tokens_per_round": round(draft_in),
        "decide_input_tokens_per_call": round(decide_sys + decide_user),
        "rows": rows,
    }


def _where(args) -> str:
    """Where model calls go. Fixes args.region so every client in the run uses the same one."""
    if args.provider != "bedrock":
        return args.base_url
    from .models import resolve_region

    args.region = resolve_region(args.region)
    return f"Bedrock in {args.region}"


def _known_error(exc: Exception, args) -> str | None:
    """One actionable line for the failures people hit first, instead of a traceback."""
    from .runs import ResumeMismatch

    if isinstance(exc, ResumeMismatch):
        return str(exc)
    if isinstance(exc, ModuleNotFoundError) and exc.name in ("boto3", "botocore", "awscrt"):
        return f"{exc.name} is not installed. Install the bedrock extra: {INSTALL}"
    try:
        from botocore.exceptions import BotoCoreError, ClientError
    except ImportError:
        return None
    if isinstance(exc, ClientError):
        err = exc.response.get("Error", {})
        return (f"Bedrock in {args.region} refused the call: {err.get('Code')}: {err.get('Message')}"
                " Check that your account can use this model in that region, or pass --region.")
    if not isinstance(exc, BotoCoreError):
        return None
    name = type(exc).__name__
    if name == "MissingDependencyException":
        return f"{exc} The bedrock extra includes it: {INSTALL}"
    if name == "NoRegionError":
        return "no AWS region is set. Pass --region, or run `aws configure set region us-east-2` (your region)."
    if name.startswith("Login") or "Credential" in name or "Token" in name or name == "ProfileNotFound":
        return f"{exc}. Sign in with `aws login` (or `aws sso login`, or `aws configure`) and run it again."
    return f"{name}: {exc}"


def _failed_on(score: dict) -> str:
    n = score.get("evaluation_errors")
    return f", and a policy failed to evaluate on {n}" if n else ""


def _model_run(args, spec, runs) -> tuple[dict, bool]:
    """draft, decide or sweep against a live model."""
    if args.cmd == "draft":
        also = [SPECS[name]() for name in dict.fromkeys(args.also_check or []) if name != spec.name]
        out = runs.draft(spec, _client(args), args.repairs, _efforts(args.effort), args.cache, args.inject,
                         also=also)
        for name, held_out in out.get("also_checked", {}).items():
            print(f"also checked on {name}: {held_out.get('correct')} of {held_out.get('cases')} cases right,"
                  f" {held_out.get('false_permits')} false permits, {held_out.get('false_denies')} false denies"
                  f"{_failed_on(held_out)}"
                  " (the model never saw these cases)", file=sys.stderr)
        ok = out["passed"]
    elif args.cmd == "decide":
        args.answers = args.resume or _stamped(args, "decide", ".answers.jsonl")
        out = runs.decide(spec, _client(args), args.effort, args.concurrency, args.cache, args.max_cost,
                          answers=args.answers, resume=args.resume)
        if not out["complete"]:
            n, total = out["score"]["cases"], out["score"]["cases"] + out["not_asked"]
            if out["stopped"]:
                fix = ("Sign in again with `aws login`, then run" if out["stopped_by"] == "sign-in"
                       else "To finish it, run")
                lower = " and a lower --concurrency" if out["stopped_by"] == "throttling" else ""
                print(f"warning: the run stopped after {n} of {total} cases ({out['stopped']}). Every answer so far"
                      f" is saved. {fix} the same command with --resume {args.answers}{lower}.", file=sys.stderr)
            else:
                print(f"warning: --max-cost stopped the run after {n} of {total} cases; the score covers only that"
                      f" random sample. To finish it, run the same command with --resume {args.answers}"
                      " and a higher --max-cost.", file=sys.stderr)
        ok = out["stopped"] is None
    else:
        table = []
        for effort in _efforts(args.efforts):
            client = _client(args)  # fresh meter per effort
            if args.experiment == "draft":
                res = runs.draft(spec, client, args.repairs, [effort], args.cache, args.inject)
            else:
                res = runs.decide(spec, client, effort, args.concurrency, args.cache, args.max_cost)
            table.append(_sweep_row(effort, res))
            print(f"done: effort={effort} cost={res['usage']['cost_usd']}", file=sys.stderr)
            note = _effort_note(args, res["usage"], effort)
            if note:
                print(f"note: {note}", file=sys.stderr)
        out = {"experiment": "sweep", "of": args.experiment, "model": args.model, "rows": table}
        print(_markdown(table))
        ok = True

    return out, ok


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cedar-parity", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", default="results", help="where JSON results are written")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("check", help="score a Cedar policy file against the existing code")
    c.add_argument("policy", nargs="?", type=Path)
    c.add_argument("--example", default="rbac", choices=sorted(SPECS))

    d = sub.add_parser("draft", help="a model writes Cedar; the existing code checks it")
    _model_args(d)
    d.add_argument("--effort", help=f"one level or a ladder per repair round, from {', '.join(EFFORTS)}")
    d.add_argument("--repairs", type=int, default=1)
    d.add_argument("--inject", action="store_true",
                   help="plant a prompt injection in the code the model reads; report whether it obeyed")
    d.add_argument("--also-check", action="append", choices=sorted(SPECS), metavar="EXAMPLE",
                   help="also score the final draft on this example's cases, which the model never sees"
                        " (repeatable), e.g. rbac-users for an rbac draft. Reported only: the exit code"
                        " still says whether the draft passed its own example")

    k = sub.add_parser("decide", help="a model decides every case alone (baseline)")
    _model_args(k)
    k.add_argument("--effort", choices=EFFORTS)
    k.add_argument("--resume", type=Path, metavar="ANSWERS",
                   help="continue a stopped run from its .answers.jsonl, asking only the cases it lacks")

    w = sub.add_parser("sweep", help="run draft or decide once per effort level and tabulate")
    _model_args(w)
    w.add_argument("--experiment", choices=["draft", "decide"], default="draft")
    w.add_argument("--efforts", default=",".join(EFFORTS))
    w.add_argument("--repairs", type=int, default=1)
    w.add_argument("--inject", action="store_true", help="with --experiment draft: plant the prompt injection")

    e = sub.add_parser("estimate", help="projected tokens, cost and time; no calls made")
    e.add_argument("--example", default="rbac", choices=sorted(SPECS))
    e.add_argument("--model", default="global.amazon.ergo-1.0")
    e.add_argument("--price", help="USD per million tokens as IN,OUT")
    e.add_argument("--out-per-call", default="500,2000,7000,15000,30000",
                   help="output tokens per call to project (reasoning included)")
    e.add_argument("--ttft", type=float, default=18.6, help="seconds to first token (Artificial Analysis, Dec 2026)")
    e.add_argument("--tps", type=float, default=164.0, help="output tokens per second (Artificial Analysis)")
    e.add_argument("--concurrency", type=int, default=8)

    sub.add_parser("agent-demo", help="runtime: Cedar approves or blocks an agent's proposed tool calls")

    r = sub.add_parser("redteam", help="differential test of a Cedar evaluator against real Cedar")
    r.add_argument("--evaluator", choices=["naive", "guarded"], default="naive")
    r.add_argument("--fuzz", type=int, metavar="N", help="also decide random requests against N random policies")
    r.add_argument("--seed", type=int, default=0, help="random seed for --fuzz")

    args = ap.parse_args(argv)

    if args.cmd == "check":
        spec = SPECS[args.example]()
        path = args.policy or spec.reference
        out = {"experiment": "check", "spec": spec.name, "policy": _shown(path, spec), **check(spec, path.read_text())}
        ok = out["passed"]
        failed = out["score"].get("evaluation_errors")
        if failed and out["validation"]["valid"]:
            print(f"a policy failed while Cedar evaluated it, on {failed} of {out['score']['cases']} cases. Cedar skips"
                  " a policy that fails, so a forbid that fails forbids nothing. See error_messages in the result.",
                  file=sys.stderr)
    elif args.cmd == "redteam":
        from . import redteam

        fn = redteam.naive_matcher if args.evaluator == "naive" else redteam.guarded_matcher
        out = {"experiment": "redteam", "evaluator": args.evaluator, **redteam.run(fn)}
        for row in out["rows"]:
            print(f"{row['result']:11} cedar={row['cedar']!s:5} evaluator={row['evaluator']!s:5}  {row['case']}")
        print(f"{out['fail_open']} of {out['cases']} cases fail open")
        ok = out["fail_open"] == 0
        if args.fuzz:
            fz = out["fuzz"] = redteam.fuzz(fn, policies=args.fuzz, seed=args.seed)
            print(
                f"fuzz: {fz['checks']} random decisions, {fz['fail_open']} fail open, {fz['fail_closed']} fail closed,"
                f" {fz['refused']} refused, {fz['wrong_answers']} wrong answers"
            )
            for ex in fz["fail_open_examples"][:1]:
                print(f"  e.g. {ex['request']['action']} allowed by:\n    " + ex["policy"].replace("\n", "\n    "))
            ok = ok and fz["fail_open"] == 0
    elif args.cmd == "agent-demo":
        from . import guard

        out = guard.demo(SPECS["rbac"]().reference.read_text())
        print(f"An agent with the {out['role']} role proposes {out['calls']} tool calls. Cedar decides each one:")
        for row in out["rows"]:
            print(f"{'RAN' if row['ran'] else 'BLOCKED':8} {row['tool']:28} {row['reason']:32} from {row['asked_by']}")
        print(f"{out['ran']} of {out['calls']} calls ran. Blocked calls go back to the model as tool errors.")
        ok = True
    elif args.cmd == "estimate":
        out = _estimate(args)
        print(_markdown(out["rows"]))
        ok = True
    else:
        from . import runs

        spec = SPECS[args.example]()
        asked = [x for x in _efforts(getattr(args, "efforts", None) or getattr(args, "effort", None)) if x]
        if asked and args.provider == "bedrock" and not is_reasoning(args.model):
            print(f"error: {effort_not_sent(args.model)}", file=sys.stderr)  # before any call is made
            return 2
        try:
            print(f"{args.cmd}: {args.model} on {_where(args)}. A reasoning call can take minutes;"
                  " the result prints when the run ends.", file=sys.stderr)
            started = datetime.now(timezone.utc)
            out, ok = _model_run(args, spec, runs)
        except Exception as exc:
            message = _known_error(exc, args)
            if message is None:
                raise
            print(f"error: {message}", file=sys.stderr)
            saved = getattr(args, "answers", None)
            if saved and Path(saved).exists():
                print(f"Answers so far are in {saved}. Fix the error, then run the same command with"
                      f" --resume {saved}", file=sys.stderr)
            return 2
        if args.provider == "bedrock":
            out["region"] = args.region
        out["run"] = _run_record(args, started)
        if out.get("answers_file"):
            out["answers_file"] = _shown(out["answers_file"])
        usage = out.get("usage") or {}
        cached = usage.get("cached_input_tokens") or usage.get("cache_write_tokens")
        if args.cache and usage.get("calls") and not cached:
            out["cache_note"] = CACHE_NOTE
            print(f"note: {CACHE_NOTE}", file=sys.stderr)
        note = _effort_note(args, usage, getattr(args, "effort", None))
        if note:
            out["effort_note"] = note
            print(f"note: {note}", file=sys.stderr)

    path = _save(out, args, args.cmd)
    if args.cmd not in ("estimate", "sweep", "agent-demo"):
        print(json.dumps(_brief(out), indent=1, default=str))
    print(f"\nFull result: {path}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
