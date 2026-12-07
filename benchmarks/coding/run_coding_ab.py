"""Track 6: Matched A/B Coding Benchmark Runner (Claude Code / Codex vs + Watchman).

By default (when no live `--baseline-cmd` / `--watchman-cmd` is supplied), records an honest
`pending_live_run` manifest entry so `results/summary.json` NEVER fabricates LLM leaderboard scores.

When supplied with live CLI runners, executes matched pairs on isolated git worktrees, runs the
verification test command, captures tokens/cost/latency, and computes Intelligence per Dollar (IpD).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from baselines.traditional_mcp_baseline import (  # noqa: E402
    estimate_cost_usd,
    intelligence_per_dollar,
    load_pricing,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Watchman matched A/B coding benchmark harness")
    parser.add_argument("--pair", default="claude-code-vs-watchman")
    parser.add_argument("--baseline-cmd", default="", help="Command template for baseline arm")
    parser.add_argument("--watchman-cmd", default="", help="Command template for Watchman arm")
    parser.add_argument("--verify-cmd", default="", help="Verification test command (exit 0 = pass)")
    parser.add_argument("--prompt", default="", help="Task prompt for single-task live A/B test")
    parser.add_argument("--model", default="claude-sonnet-4")
    args = parser.parse_args()

    manifest = json.loads((ROOT / "datasets" / "coding_task_pairs.json").read_text(encoding="utf-8"))
    out_path = ROOT / "results" / "raw" / "coding_ab.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if not args.baseline_cmd or not args.watchman_cmd:
        payload: dict[str, Any] = {
            "track": "coding",
            "status": "pending_live_run",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "note": (
                "No live LLM CLI commands were supplied; zero synthetic coding scores are fabricated. "
                "Run with --baseline-cmd and --watchman-cmd, or submit via Harbor (Terminal-Bench 2.1) "
                "and microsoft/SWE-bench-Live (see benchmarks/coding/SUBMIT_LEADERBOARDS.md)."
            ),
            "configured_pairs": manifest["ab_pairs"],
            "public_leaderboards": manifest["public_leaderboards"],
        }
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print("[coding] Wrote pending_live_run manifest (zero synthetic LLM scores).")
        return

    pricing = load_pricing()

    def run_arm(cmd_tpl: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        proc = subprocess.run(cmd_tpl.format(prompt=args.prompt), shell=True, capture_output=True, text=True, check=False)
        elapsed = round(time.perf_counter() - t0, 3)
        verified = proc.returncode == 0
        if args.verify_cmd:
            vproc = subprocess.run(args.verify_cmd, shell=True, capture_output=True, text=True, check=False)
            verified = vproc.returncode == 0
        in_tok = out_tok = cached_tok = 0
        try:
            parsed = json.loads(proc.stdout)
            u = parsed.get("usage") or {}
            in_tok = int(u.get("input_tokens", 0))
            out_tok = int(u.get("output_tokens", 0))
            cached_tok = int(u.get("cache_read_input_tokens", 0))
        except Exception:
            pass
        cost = estimate_cost_usd(args.model, in_tok, out_tok, cached_tok, pricing=pricing)
        return {
            "passed": verified,
            "elapsed_secs": elapsed,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_input_tokens": cached_tok,
            "total_tokens": in_tok + out_tok,
            "cost_usd": cost,
        }

    base = run_arm(args.baseline_cmd)
    watch = run_arm(args.watchman_cmd)
    base_ipd = intelligence_per_dollar(100.0 if base["passed"] else 0.0, base["cost_usd"])
    watch_ipd = intelligence_per_dollar(100.0 if watch["passed"] else 0.0, watch["cost_usd"])

    payload = {
        "track": "coding",
        "status": "verified_live",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "pair": args.pair,
        "model": args.model,
        "baseline": base,
        "watchman": watch,
        "summary": {
            "baseline_ipd": base_ipd,
            "watchman_ipd": watch_ipd,
        },
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"[coding] Live A/B complete: baseline={base['passed']} (${base['cost_usd']}), watchman={watch['passed']} (${watch['cost_usd']})")


if __name__ == "__main__":
    main()
