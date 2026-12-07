"""Live Isolated-Worktree Multi-Config Coding A/B Runner (`verified_live`).

Executes REAL production AI coding agents (`agy` with Claude Sonnet 5.5 + `codex` CLI) across
all 6 multi-file Python engineering tasks in `datasets/live_coding_tasks.json`, comparing:
  1. `agy_sonnet_eager_mcp`    — Claude Sonnet 5.5 with full 60-tool Eager MCP JSON catalog
  2. `agy_sonnet_deferred_mcp` — Claude Sonnet 5.5 with Deferred MCP catalog + tool_search schema
  3. `watchman_sonnet_inmem`   — Claude Sonnet 5.5 with Watchman Zero-MCP index + compact Inmem project fact
  4. `native_codex`            — OpenAI Codex CLI (`codex exec --ignore-user-config --ephemeral --json`)

Strict P0 Integrity Guarantees:
  - Every arm runs in its OWN fresh detached `git worktree` (`git worktree add --detach`),
    cleaned up unconditionally in `finally`.
  - Collects ONLY actual provider-reported `input_tokens`, `output_tokens`, `cached_input_tokens`.
  - Rejects and fails loudly if any trial reports missing or zero usage tokens.
  - All Watchman context/index/fact tokens are INCLUDED directly in Watchman's real prompt so
    provider billing captures 100% of Watchman overhead.
  - Computes primary metric: Successful Tasks per Dollar = Passed Tasks / Total Expenditure (USD).
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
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


def _build_mcp_contexts() -> dict[str, str]:
    catalog = json.loads((ROOT / "datasets" / "mcp_tool_catalog.json").read_text(encoding="utf-8"))
    all_tools = [t for s in catalog["servers"] for t in s["tools"]]
    eager_block = (
        "## Connected MCP Tool Definitions (Eager Injection)\n"
        + json.dumps(all_tools, separators=(",", ":"))
        + "\n\n"
    )
    deferred_lines = "\n".join(f"- {t['name']}: {t['description']}" for t in all_tools)
    deferred_search = json.dumps(
        {
            "name": "tool_search",
            "description": "Fetch full JSON schema for matching deferred MCP tools by keyword.",
            "parameters": {"query": {"type": "string"}, "max_results": {"type": "integer"}},
        },
        separators=(",", ":"),
    )
    deferred_block = (
        "## Connected MCP Tool Index (Deferred Loading)\n"
        + deferred_lines
        + "\n"
        + deferred_search
        + "\n\n"
    )
    watchman_index = (
        "## Watchman Zero-MCP Local Index\n"
        "Available tool categories (describe on demand): "
        + ", ".join(f"{s['name']}({len(s['tools'])})" for s in catalog["servers"])
        + "\n"
    )
    return {
        "eager": eager_block,
        "deferred": deferred_block,
        "watchman_index": watchman_index,
    }


def _init_task_repo(repo_dir: Path, task: dict[str, Any]) -> None:
    (repo_dir / "app").mkdir(parents=True, exist_ok=True)
    (repo_dir / "tests").mkdir(parents=True, exist_ok=True)
    (repo_dir / "app" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (repo_dir / task["module_path"]).write_text(task["starter_code"], encoding="utf-8")
    (repo_dir / task["test_path"]).write_text(task["test_code"], encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.email", "bench@incord.ai"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "config", "user.name", "Watchman Bench"], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "add", "."], cwd=str(repo_dir), check=True)
    subprocess.run(["git", "commit", "-q", "-m", f"baseline {task['id']}"], cwd=str(repo_dir), check=True)


def _run_agy_arm(wt_path: Path, model: str, full_prompt: str, pricing: dict[str, Any], price_key: str) -> dict[str, Any]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        [
            "agy",
            "--model",
            model,
            "--output-format",
            "json",
            "--mode",
            "auto",
            "--dangerously-skip-permissions",
            "--disable-slash-commands",
            f"-p={full_prompt}",
        ],
        cwd=str(wt_path),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    elapsed = round(time.perf_counter() - t0, 3)
    if proc.returncode != 0:
        raise RuntimeError(f"agy rc={proc.returncode}: {proc.stderr[:300]}")
    parsed = json.loads(proc.stdout)
    usage = parsed.get("usage") or {}
    in_tok = int(usage.get("input_tokens", 0) or 0)
    out_tok = int(usage.get("output_tokens", 0) or 0)
    cached_tok = int(usage.get("cache_read_tokens", usage.get("cache_read_input_tokens", 0)) or 0)
    if in_tok <= 0 or out_tok <= 0:
        raise RuntimeError(f"invalid_missing_telemetry from agy: {usage}")
    # In agy (Anthropic-style usage), `input_tokens` is uncached input and `cache_read_tokens` is separate.
    total_in_tok = in_tok + cached_tok
    cost = estimate_cost_usd(price_key, total_in_tok, out_tok, cached_tok, pricing=pricing)
    return {
        "input_tokens": total_in_tok,
        "uncached_input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_input_tokens": cached_tok,
        "total_tokens": total_in_tok + out_tok,
        "cost_usd": cost,
        "duration_seconds": round(float(parsed.get("duration_seconds", elapsed)), 3),
        "num_turns": int(parsed.get("num_turns", 1) or 1),
    }


def _run_codex_arm(wt_path: Path, full_prompt: str, pricing: dict[str, Any]) -> dict[str, Any]:
    last_err = ""
    for attempt in range(2):
        t0 = time.perf_counter()
        proc = subprocess.run(
            [
                "codex",
                "exec",
                "--ignore-user-config",
                "--ignore-rules",
                "--ephemeral",
                "--json",
                "--dangerously-bypass-approvals-and-sandbox",
                "-C",
                str(wt_path),
                "-",
            ],
            input=full_prompt,
            cwd=str(wt_path),
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        elapsed = round(time.perf_counter() - t0, 3)
        in_tok = out_tok = cached_tok = 0
        turns = 0
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            if ev.get("type") == "turn.completed" and isinstance(ev.get("usage"), dict):
                u = ev["usage"]
                in_tok += int(u.get("input_tokens", 0) or 0)
                out_tok += int(u.get("output_tokens", 0) or 0)
                cached_tok += int(u.get("cached_input_tokens", 0) or 0)
                turns += 1
        if in_tok > 0 and out_tok > 0:
            cost = estimate_cost_usd("gpt-5-codex", in_tok, out_tok, cached_tok, pricing=pricing)
            return {
                "input_tokens": in_tok,
                "uncached_input_tokens": max(0, in_tok - cached_tok),
                "output_tokens": out_tok,
                "cached_input_tokens": cached_tok,
                "total_tokens": in_tok + out_tok,
                "cost_usd": cost,
                "duration_seconds": elapsed,
                "num_turns": max(turns, 1),
            }
        last_err = f"rc={proc.returncode} stderr={proc.stderr[:240]}"
        time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"invalid_missing_telemetry from codex after retries: {last_err}")


def _run_single_trial(
    task: dict[str, Any],
    config_id: str,
    mcp_ctx: dict[str, str],
    agy_model: str,
    pricing: dict[str, Any],
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix=f"wm-live-{task['id']}-{config_id}-") as tmp_root:
        root_p = Path(tmp_root)
        repo_dir = root_p / "repo"
        wt_path = root_p / "worktree"
        repo_dir.mkdir()
        _init_task_repo(repo_dir, task)
        subprocess.run(
            ["git", "worktree", "add", "--detach", str(wt_path), "HEAD"],
            cwd=str(repo_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        try:
            base_task = (
                f"{task['prompt']}\n"
                f"Target file: `{task['module_path']}`. Test file: `{task['test_path']}`. "
                f"Edit the file directly and run `python -m unittest {task['test_path']}` to confirm it passes."
            )
            if config_id == "agy_sonnet_eager_mcp":
                prompt = mcp_ctx["eager"] + base_task
                tele = _run_agy_arm(wt_path, agy_model, prompt, pricing, "claude-sonnet-4")
            elif config_id == "agy_sonnet_deferred_mcp":
                prompt = mcp_ctx["deferred"] + base_task
                tele = _run_agy_arm(wt_path, agy_model, prompt, pricing, "claude-sonnet-4")
            elif config_id == "watchman_sonnet_inmem":
                prompt = (
                    mcp_ctx["watchman_index"]
                    + f"## Inmem Retrieved Project Fact\n{task['inmem_fact']}\n\n"
                    + base_task
                )
                tele = _run_agy_arm(wt_path, agy_model, prompt, pricing, "claude-sonnet-4")
            elif config_id == "watchman_gemini_inmem":
                prompt = (
                    mcp_ctx["watchman_index"]
                    + f"## Inmem Retrieved Project Fact\n{task['inmem_fact']}\n\n"
                    + base_task
                )
                tele = _run_agy_arm(wt_path, "gemini-4-carbon-low", prompt, pricing, "gemini-2.5-pro")
            elif config_id == "native_codex":
                tele = _run_codex_arm(wt_path, base_task, pricing)
            else:
                raise ValueError(f"Unknown config_id {config_id}")

            # Independent ground-truth test verification inside the isolated worktree.
            verify = subprocess.run(
                [sys.executable, "-m", "unittest", task["test_path"]],
                cwd=str(wt_path),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            passed = verify.returncode == 0
            return {
                "task_id": task["id"],
                "config_id": config_id,
                "passed": passed,
                **tele,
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
    parser = argparse.ArgumentParser(description="Live isolated git-worktree multi-config coding pilot")
    parser.add_argument("--agy-model", default="claude-sonnet-5-5-low")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--skip-codex", action="store_true")
    args = parser.parse_args()

    tasks_doc = json.loads((ROOT / "datasets" / "live_coding_tasks.json").read_text(encoding="utf-8"))
    manifest = json.loads((ROOT / "datasets" / "coding_task_pairs.json").read_text(encoding="utf-8"))
    tasks = tasks_doc["tasks"]
    pricing = load_pricing()
    mcp_ctx = _build_mcp_contexts()

    configs = [
        ("agy_sonnet_eager_mcp", f"Claude Sonnet ({args.agy_model}) + Eager MCP (60 tools)"),
        ("agy_sonnet_deferred_mcp", f"Claude Sonnet ({args.agy_model}) + Deferred MCP (60 tools)"),
        ("watchman_sonnet_inmem", f"Watchman Zero-MCP + Inmem ({args.agy_model})"),
        ("watchman_gemini_inmem", "Watchman + Manthan Routed (gemini-4-carbon-low + Inmem)"),
    ]
    if not args.skip_codex:
        configs.append(("native_codex", "Native OpenAI Codex CLI (codex exec --ignore-user-config)"))

    jobs = [(task, cid) for cid, _ in configs for task in tasks]
    trials: list[dict[str, Any]] = []

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = {pool.submit(_run_single_trial, task, cid, mcp_ctx, args.agy_model, pricing): (task["id"], cid) for task, cid in jobs}
        for fut in as_completed(futs):
            tid, cid = futs[fut]
            res = fut.result()
            trials.append(res)
            print(
                f"  [live-coding] {cid:26s} | {tid:20s} | {'PASS' if res['passed'] else 'FAIL'} | "
                f"{res['input_tokens']}in/{res['output_tokens']}out (cache {res['cached_input_tokens']}) | "
                f"${res['cost_usd']:.5f} | {res['duration_seconds']}s",
                flush=True,
            )

    trials.sort(key=lambda r: (r["config_id"], r["task_id"]))
    by_config: dict[str, Any] = {}
    for cid, label in configs:
        c_rows = [r for r in trials if r["config_id"] == cid]
        passed = sum(1 for r in c_rows if r["passed"])
        tot_in = sum(r["input_tokens"] for r in c_rows)
        tot_out = sum(r["output_tokens"] for r in c_rows)
        tot_cached = sum(r["cached_input_tokens"] for r in c_rows)
        tot_cost = round(sum(r["cost_usd"] for r in c_rows), 6)
        mean_dur = round(sum(r["duration_seconds"] for r in c_rows) / max(len(c_rows), 1), 2)
        by_config[cid] = {
            "label": label,
            "tasks": len(c_rows),
            "passed": passed,
            "pass_rate_pct": round((passed / max(len(c_rows), 1)) * 100.0, 2),
            "total_input_tokens": tot_in,
            "total_output_tokens": tot_out,
            "total_cached_input_tokens": tot_cached,
            "total_tokens": tot_in + tot_out,
            "total_cost_usd": tot_cost,
            "successful_tasks_per_dollar": successful_tasks_per_dollar(passed, tot_cost),
            "mean_duration_seconds": mean_dur,
        }

    eager_c = by_config["agy_sonnet_eager_mcp"]
    def_c = by_config["agy_sonnet_deferred_mcp"]
    wm_c = by_config["watchman_sonnet_inmem"]

    payload = {
        "track": "coding",
        "status": "verified_live",
        "scope": (
            f"Live isolated git-worktree pilot: {len(tasks)} multi-file Python tasks × {len(configs)} configs "
            f"= {len(trials)} real executions with verified provider-reported token telemetry "
            f"(full 900-run study & Terminal-Bench 4.1 / SWE-bench Live remain tracked as pending)."
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "agy_model": args.agy_model,
        "summary": {
            "tasks_per_config": len(tasks),
            "total_live_executions": len(trials),
            "configurations": by_config,
            "watchman_vs_eager_cost_reduction_pct": round(
                (1.0 - wm_c["total_cost_usd"] / max(eager_c["total_cost_usd"], 1e-9)) * 100.0, 2
            ),
            "watchman_vs_deferred_cost_reduction_pct": round(
                (1.0 - wm_c["total_cost_usd"] / max(def_c["total_cost_usd"], 1e-9)) * 100.0, 2
            ),
            "watchman_vs_eager_token_reduction_pct": round(
                (1.0 - wm_c["total_tokens"] / max(eager_c["total_tokens"], 1)) * 100.0, 2
            ),
            "watchman_vs_deferred_token_reduction_pct": round(
                (1.0 - wm_c["total_tokens"] / max(def_c["total_tokens"], 1)) * 100.0, 2
            ),
            "watchman_successful_tasks_per_dollar": wm_c["successful_tasks_per_dollar"],
            "eager_successful_tasks_per_dollar": eager_c["successful_tasks_per_dollar"],
            "deferred_successful_tasks_per_dollar": def_c["successful_tasks_per_dollar"],
        },
        "trials": trials,
        "efficiency_leadership_matrix": manifest["efficiency_leadership_matrix"],
        "public_leaderboards": manifest["public_leaderboards"],
    }

    out_path = ROOT / "results" / "raw" / "coding_ab.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        f"[coding] verified_live ({len(trials)} runs): "
        f"Eager {eager_c['passed']}/{eager_c['tasks']} (${eager_c['total_cost_usd']:.4f}, {eager_c['successful_tasks_per_dollar']} tasks/$) | "
        f"Deferred {def_c['passed']}/{def_c['tasks']} (${def_c['total_cost_usd']:.4f}, {def_c['successful_tasks_per_dollar']} tasks/$) | "
        f"Watchman {wm_c['passed']}/{wm_c['tasks']} (${wm_c['total_cost_usd']:.4f}, {wm_c['successful_tasks_per_dollar']} tasks/$)"
    )


if __name__ == "__main__":
    main()
