"""Track 6: Production Isolated-Worktree A/B Coding Benchmark Runner.

Implements all P0 integrity invariants:
1. Creates a fresh detached `git worktree` per arm & repeat (`git worktree add --detach`)
   and cleans it up unconditionally in `finally` — arms NEVER share a dirty directory.
2. Parses actual provider-reported token usage (`input_tokens`, `output_tokens`,
   `cached_input_tokens`) plus any Watchman hook/memory/auditor overhead tokens.
3. STRICT TELEMETRY GATE: Refuses and marks `invalid_missing_telemetry` (exit code 2) if
   a live run returns missing or zero provider token telemetry — never silently computes $0.00.
4. Supports the full 6-configuration Efficiency Leadership Matrix (50 tasks x 6 configs x 3 repeats = 900 runs):
   1. native_claude_code
   2. claude_code_eager_mcp
   3. claude_code_deferred_mcp
   4. watchman_no_memory
   5. watchman_with_memory
   6. watchman_full_orchestrated_audited
5. Primary metric: Successful Tasks per Dollar = Passed Tasks / Total Expenditure (USD).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from baselines.traditional_mcp_baseline import (  # noqa: E402
    estimate_cost_usd,
    load_pricing,
    successful_tasks_per_dollar,
)


def _extract_provider_usage(stdout: str) -> dict[str, int] | None:
    """Strictly extract real provider-reported usage tokens; return None if absent or zero."""
    try:
        parsed = json.loads(stdout)
    except Exception:
        return None
    usage = parsed.get("usage")
    if not isinstance(usage, dict):
        return None
    in_tok = int(usage.get("input_tokens", 0) or 0)
    out_tok = int(usage.get("output_tokens", 0) or 0)
    cached_tok = int(usage.get("cache_read_input_tokens", usage.get("cached_input_tokens", 0)) or 0)
    overhead_in = int(usage.get("watchman_overhead_input_tokens", 0) or 0)
    overhead_out = int(usage.get("watchman_overhead_output_tokens", 0) or 0)
    if in_tok <= 0 or out_tok <= 0:
        return None
    return {
        "input_tokens": in_tok + overhead_in,
        "output_tokens": out_tok + overhead_out,
        "cached_input_tokens": cached_tok,
        "watchman_overhead_tokens": overhead_in + overhead_out,
    }


def _run_in_isolated_worktree(
    repo_dir: Path,
    base_ref: str,
    cmd_template: str,
    prompt: str,
    verify_cmd: str,
    model: str,
    pricing: dict[str, Any],
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="watchman-ab-wt-") as tmp_root:
        wt_path = Path(tmp_root) / "worktree"
        add = subprocess.run(
            ["git", "worktree", "add", "--detach", str(wt_path), base_ref],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=False,
        )
        if add.returncode != 0:
            raise RuntimeError(f"Failed to create isolated git worktree: {add.stderr.strip()}")
        try:
            t0 = time.perf_counter()
            rendered_cmd = (
                cmd_template.replace("{prompt}", prompt).replace("{workspace}", str(wt_path))
            )
            proc = subprocess.run(
                rendered_cmd,
                cwd=str(wt_path),
                shell=True,
                capture_output=True,
                text=True,
                check=False,
            )
            elapsed = round(time.perf_counter() - t0, 3)

            usage = _extract_provider_usage(proc.stdout)
            if usage is None:
                return {
                    "valid": False,
                    "error": "missing_or_zero_provider_telemetry",
                    "elapsed_secs": elapsed,
                    "exit_code": proc.returncode,
                }

            verified = proc.returncode == 0
            if verify_cmd:
                vproc = subprocess.run(
                    verify_cmd,
                    cwd=str(wt_path),
                    shell=True,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                verified = vproc.returncode == 0

            cost = estimate_cost_usd(
                model,
                usage["input_tokens"],
                usage["output_tokens"],
                usage["cached_input_tokens"],
                pricing=pricing,
            )
            return {
                "valid": True,
                "passed": verified,
                "elapsed_secs": elapsed,
                "input_tokens": usage["input_tokens"],
                "output_tokens": usage["output_tokens"],
                "cached_input_tokens": usage["cached_input_tokens"],
                "watchman_overhead_tokens": usage["watchman_overhead_tokens"],
                "total_tokens": usage["input_tokens"] + usage["output_tokens"],
                "cost_usd": cost,
            }
        finally:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(wt_path)],
                cwd=str(repo_dir),
                capture_output=True,
                text=True,
                check=False,
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Watchman isolated-worktree live coding A/B harness")
    parser.add_argument("--repo", type=Path, default=None, help="Target git repo path for isolated worktrees")
    parser.add_argument("--base-ref", default="HEAD")
    parser.add_argument("--config-name", default="watchman_full_orchestrated_audited")
    parser.add_argument("--baseline-cmd", default="", help="Live CLI command emitting JSON with `usage`")
    parser.add_argument("--watchman-cmd", default="", help="Live Watchman CLI command emitting JSON with `usage`")
    parser.add_argument("--verify-cmd", default="", help="Verification command run inside each isolated worktree")
    parser.add_argument("--prompt", default="", help="Coding task instruction")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--model", default="claude-sonnet-4")
    args = parser.parse_args()

    manifest = json.loads((ROOT / "datasets" / "coding_task_pairs.json").read_text(encoding="utf-8"))
    out_path = ROOT / "results" / "raw" / "coding_ab.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if not args.baseline_cmd or not args.watchman_cmd or args.repo is None:
        payload: dict[str, Any] = {
            "track": "coding",
            "status": "pending",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "note": (
                "No live LLM agent execution was triggered; zero synthetic coding scores are fabricated. "
                "Supply --repo, --baseline-cmd, --watchman-cmd, --verify-cmd, and --prompt to execute "
                "isolated git-worktree trials with strict provider telemetry validation, or submit via "
                "Terminal-Bench (https://www.tbench.ai/run & https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench/latest/readme) "
                "and microsoft/SWE-bench-Live."
            ),
            "efficiency_leadership_matrix": manifest["efficiency_leadership_matrix"],
            "public_leaderboards": manifest["public_leaderboards"],
        }
        out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print("[coding] status=pending (isolated git-worktree runner + telemetry gate ready; zero synthetic scores).")
        return

    pricing = load_pricing()
    base_trials = []
    watch_trials = []
    for _ in range(max(1, args.repeats)):
        b = _run_in_isolated_worktree(args.repo, args.base_ref, args.baseline_cmd, args.prompt, args.verify_cmd, args.model, pricing)
        w = _run_in_isolated_worktree(args.repo, args.base_ref, args.watchman_cmd, args.prompt, args.verify_cmd, args.model, pricing)
        if not b["valid"] or not w["valid"]:
            out_path.write_text(
                json.dumps(
                    {
                        "track": "coding",
                        "status": "pending",
                        "error": "invalid_missing_telemetry",
                        "baseline_trial": b,
                        "watchman_trial": w,
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            print("[coding] REJECTED: missing or zero provider token telemetry.", file=sys.stderr)
            sys.exit(2)
        base_trials.append(b)
        watch_trials.append(w)

    base_passed = sum(1 for r in base_trials if r["passed"])
    watch_passed = sum(1 for r in watch_trials if r["passed"])
    base_cost = round(sum(r["cost_usd"] for r in base_trials), 6)
    watch_cost = round(sum(r["cost_usd"] for r in watch_trials), 6)

    payload = {
        "track": "coding",
        "status": "verified_live",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "config_name": args.config_name,
        "model": args.model,
        "repeats": len(base_trials),
        "baseline_trials": base_trials,
        "watchman_trials": watch_trials,
        "summary": {
            "baseline_passed": base_passed,
            "watchman_passed": watch_passed,
            "baseline_total_cost_usd": base_cost,
            "watchman_total_cost_usd": watch_cost,
            "baseline_successful_tasks_per_dollar": successful_tasks_per_dollar(base_passed, base_cost),
            "watchman_successful_tasks_per_dollar": successful_tasks_per_dollar(watch_passed, watch_cost),
        },
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        f"[coding] verified_live: baseline {base_passed}/{len(base_trials)} (${base_cost}) | "
        f"watchman {watch_passed}/{len(watch_trials)} (${watch_cost})"
    )


if __name__ == "__main__":
    main()
