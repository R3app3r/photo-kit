#!/usr/bin/env python3
"""Trigger eval: does the skill's description make Claude Code pick the skill for the right prompts,
and leave it alone for the wrong ones?

Reads evals/trigger_cases.json:
    {"skill": "<name>", "positive": [{"prompt": "..."}], "negative": [{"prompt": "...", "owner": "..."}]}

Each prompt runs once per --runs through `claude -p` in an empty temporary folder, with this repository
loaded as a plugin, only the Skill tool available, no MCP servers and no user or project settings. A
case is a hit when the model calls the Skill tool for this skill (the plugin copy or an installed copy
with the same name). Prints the hit rate on positive prompts and the false-trigger rate on negative ones.

This calls the model, so it costs usage and is not part of CI. Run it after changing the description:
    python .github/scripts/trigger_eval.py [--claude PATH] [--model haiku] [--runs 3] [--json]
Exit codes: 0 done (or rates at or above --min-hit / at or below --max-false), 1 below a threshold,
2 bad arguments, missing CLI or unreadable cases.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class RunError(RuntimeError):
    pass


def skill_calls(stream: str) -> list:
    """Skill names the model asked for, from stream-json output. Raises RunError when the run never
    reached the model (not logged in, API error), so a broken setup is not counted as a miss."""
    names = []
    for line in stream.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if not isinstance(ev, dict):
            continue
        if ev.get("type") == "result" and (ev.get("is_error") or ev.get("subtype") != "success"):
            raise RunError(str(ev.get("result") or ev.get("subtype") or "run failed")[:200])
        if ev.get("type") == "result" and not ev.get("total_cost_usd") and not names:
            text = str(ev.get("result") or "")
            if "not logged in" in text.lower() or "/login" in text:
                raise RunError("the Claude Code CLI is not logged in: run `claude` once and use /login")
        msg = ev.get("message")
        if ev.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        for block in msg.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == "Skill":
                names.append(str((block.get("input") or {}).get("skill", "")))
    return names


def triggered(names: list, skill: str) -> bool:
    # plugin skills are namespaced ("plugin:skill"); an installed copy is the bare name
    return any(n == skill or n.endswith(":" + skill) for n in names)


def run_prompt(claude: str, prompt: str, model: str, timeout: int) -> list:
    with tempfile.TemporaryDirectory() as cwd:
        cmd = [claude, "-p", prompt, "--output-format", "stream-json", "--verbose", "--plugin-dir", ROOT,
               "--tools", "Skill", "--strict-mcp-config", "--setting-sources", "project",
               "--no-session-persistence"]
        if model:
            cmd += ["--model", model]
        out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
        return skill_calls(out.stdout)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Trigger eval for this skill's description (calls the model).")
    ap.add_argument("--cases", default=os.path.join(ROOT, "evals", "trigger_cases.json"))
    ap.add_argument("--claude", default=os.environ.get("CLAUDE_BIN", "claude"), help="Claude Code CLI (default: claude)")
    ap.add_argument("--model", default="haiku", help="model alias or ID (default: haiku, the cheapest)")
    ap.add_argument("--runs", type=int, default=1, help="runs per prompt (default 1)")
    ap.add_argument("--limit", type=int, default=0, help="only the first N cases of each kind")
    ap.add_argument("--timeout", type=int, default=180, help="seconds per run (default 180)")
    ap.add_argument("--min-hit", type=float, default=0.0, help="exit 1 below this positive hit rate (0-1)")
    ap.add_argument("--max-false", type=float, default=1.0, help="exit 1 above this false-trigger rate (0-1)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args(argv)
    if args.runs < 1:
        ap.error("--runs must be at least 1")
    try:
        with open(args.cases, encoding="utf-8") as fh:
            cases = json.load(fh)
        skill = cases["skill"]
        pos, neg = cases["positive"], cases["negative"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.stderr.write("error: cannot read %s: %s\n" % (args.cases, exc))
        return 2
    if not (shutil.which(args.claude) or os.path.isfile(args.claude)):
        sys.stderr.write("error: Claude Code CLI not found: %s (use --claude PATH or CLAUDE_BIN)\n" % args.claude)
        return 2
    if args.limit:
        pos, neg = pos[:args.limit], neg[:args.limit]
    rows = []
    for kind, items in (("positive", pos), ("negative", neg)):
        for case in items:
            hits = 0
            seen = []
            for _ in range(args.runs):
                try:
                    names = run_prompt(args.claude, case["prompt"], args.model, args.timeout)
                except subprocess.TimeoutExpired:
                    names = ["<timeout>"]
                except RunError as exc:
                    sys.stderr.write("error: %s\n" % exc)
                    return 2
                seen.extend(n for n in names if n not in seen)
                hits += triggered(names, skill)
            rows.append({"kind": kind, "prompt": case["prompt"], "owner": case.get("owner", ""),
                         "hits": hits, "runs": args.runs, "skills_called": seen})
            if not args.json:
                ok = (hits == args.runs) if kind == "positive" else (hits == 0)
                sys.stdout.write("%s %-8s %d/%d  %s%s\n" % ("ok  " if ok else "MISS", kind, hits, args.runs,
                                 case["prompt"][:70], "  -> " + ", ".join(seen) if seen and not ok else ""))
    p_runs = sum(r["runs"] for r in rows if r["kind"] == "positive") or 1
    n_runs = sum(r["runs"] for r in rows if r["kind"] == "negative") or 1
    hit = sum(r["hits"] for r in rows if r["kind"] == "positive") / float(p_runs)
    false = sum(r["hits"] for r in rows if r["kind"] == "negative") / float(n_runs)
    result = {"skill": skill, "model": args.model, "runs": args.runs, "hit_rate": round(hit, 3),
              "false_trigger_rate": round(false, 3), "cases": rows}
    if args.json:
        sys.stdout.write(json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    else:
        sys.stdout.write("\n%s on %s: hit rate %.0f%% (%d positive), false triggers %.0f%% (%d negative)\n" % (
            skill, args.model, 100 * hit, len(pos), 100 * false, len(neg)))
    return 1 if hit < args.min_hit or false > args.max_false else 0


if __name__ == "__main__":
    sys.exit(main())
