#!/usr/bin/env python3
"""Canonical GitHub chart data manager for `data/charts.json`.

Updates Terminal-Bench 4.1 or Memory Benchmark entries in `data/charts.json` directly
from verified Harbor job outputs so `incord.ai` automatically refreshes from GitHub
without redeploying the website.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

# Topic: chart data schema validation
# Repository root path used to resolve default benchmark chart datasets.
REPO_ROOT = Path(__file__).resolve().parent.parent
# Topic: chart data schema validation
# Default path to the canonical GitHub chart dataset consumed by incord.ai.
DEFAULT_CHARTS_PATH = REPO_ROOT / "data" / "charts.json"


# Topic: chart data schema validation
def validate_charts_data(payload: dict[str, Any]) -> list[str]:
    """Validate `data/charts.json` structure, URLs, and positive numeric axes."""
    errors: list[str] = []
    if payload.get("schema_version") != 1:
        errors.append(f"unexpected schema_version: {payload.get('schema_version')!r}")

    tb = payload.get("terminal_bench") or {}
    tb_entries = tb.get("entries") or []
    if len(tb_entries) < 10:
        errors.append(f"terminal_bench.entries needs >= 10 entries, got {len(tb_entries)}")
    seen_tb: set[str] = set()
    for row in tb_entries:
        rid = str(row.get("id") or "")
        if not rid or rid in seen_tb:
            errors.append(f"duplicate or missing terminal_bench id: {rid!r}")
        seen_tb.add(rid)
        cost = float(row.get("cost_per_rollout_usd") or 0)
        res = float(row.get("resolution_pct") or 0)
        if cost <= 0:
            errors.append(f"terminal_bench/{rid}: cost_per_rollout_usd must be > 0")
        if not (0 <= res <= 100):
            errors.append(f"terminal_bench/{rid}: resolution_pct out of range: {res}")
        if not str(row.get("source_url") or "").startswith("https://"):
            errors.append(f"terminal_bench/{rid}: source_url must be https://")

    mb = payload.get("memory_bench") or {}
    mb_entries = mb.get("entries") or []
    if len(mb_entries) < 4:
        errors.append(f"memory_bench.entries needs >= 4 entries, got {len(mb_entries)}")
    seen_mb: set[str] = set()
    for row in mb_entries:
        rid = str(row.get("id") or "")
        if not rid or rid in seen_mb:
            errors.append(f"duplicate or missing memory_bench id: {rid!r}")
        seen_mb.add(rid)
        lat = float(row.get("latency_ms") or 0)
        acc = float(row.get("accuracy_pct") or 0)
        if lat <= 0:
            errors.append(f"memory_bench/{rid}: latency_ms must be > 0")
        if not (0 <= acc <= 100):
            errors.append(f"memory_bench/{rid}: accuracy_pct out of range: {acc}")
        if not str(row.get("source_url") or "").startswith("https://"):
            errors.append(f"memory_bench/{rid}: source_url must be https://")

    return errors


# Topic: harbor job aggregation into terminal_bench chart entry
def summarize_harbor_job(job_dir: Path) -> dict[str, Any]:
    """Compute exact resolution_pct, avg cost_per_rollout_usd, and tasks_per_dollar from a Harbor job dir."""
    trials = sorted(p for p in job_dir.iterdir() if p.is_dir() and (p / "result.json").is_file())
    if not trials:
        raise ValueError(f"No completed trial directories found in {job_dir}")

    passed = 0
    total_cost = 0.0
    for td in trials:
        rew_path = td / "verifier" / "reward.txt"
        if rew_path.is_file():
            try:
                if float(rew_path.read_text(encoding="utf-8").strip()) >= 1.0:
                    passed += 1
            except ValueError:
                pass
        res = json.loads((td / "result.json").read_text(encoding="utf-8"))
        total_cost += float((res.get("agent_result") or {}).get("cost_usd") or 0.0)

    n = len(trials)
    resolution_pct = round(100.0 * passed / n, 1)
    cost_per_rollout = round(total_cost / n, 4) if n else 0.0
    tasks_per_dollar = round((resolution_pct / 100.0) / cost_per_rollout, 3) if cost_per_rollout > 0 else 0.0
    return {
        "n_trials": n,
        "passed": passed,
        "resolution_pct": resolution_pct,
        "total_cost_usd": round(total_cost, 4),
        "cost_per_rollout_usd": cost_per_rollout,
        "tasks_per_dollar": tasks_per_dollar,
    }


# Topic: chart data CLI
def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint to validate data/charts.json or upsert a finished Harbor TB 4.1 job."""
    parser = argparse.ArgumentParser(description="Validate or update data/charts.json from Harbor jobs.")
    parser.add_argument("--charts-file", type=Path, default=DEFAULT_CHARTS_PATH)
    parser.add_argument("--validate", action="store_true", help="Validate charts.json and print derived Tasks/$ table.")
    parser.add_argument("--upsert-tb-job", type=Path, help="Harbor job directory to ingest into terminal_bench.")
    parser.add_argument("--id", help="Entry ID for upsert (e.g. wm-tb41-official).")
    parser.add_argument("--label", help="Full display label.")
    parser.add_argument("--short-label", help="Short SVG dot label.")
    parser.add_argument("--coding-model", default="Gemini 4 Hydrogen (high)")
    parser.add_argument("--auditor-model", default="Gemini 4 Carbon (high)")
    parser.add_argument("--rank", default="Official")
    parser.add_argument("--source-label", default="Harbor Hub")
    parser.add_argument("--source-url", default="https://github.com/incordai/watchman-benchmarks/blob/main/data/charts.json")
    args = parser.parse_args(argv)

    payload = json.loads(args.charts_file.read_text(encoding="utf-8"))

    if args.upsert_tb_job:
        if not args.id or not args.label:
            parser.error("--upsert-tb-job requires --id and --label")
        stats = summarize_harbor_job(args.upsert_tb_job)
        entry = {
            "id": args.id,
            "label": args.label,
            "short_label": args.short_label or args.label,
            "company": "Incord",
            "brand_key": "Incord Watchman",
            "color": "#d97757",
            "model": f"{args.coding_model} + {args.auditor_model}",
            "coding_model": args.coding_model,
            "auditor_model": args.auditor_model,
            "agent_harness": "Watchman",
            "cost_per_rollout_usd": stats["cost_per_rollout_usd"],
            "resolution_pct": stats["resolution_pct"],
            "y_display": f"{stats['resolution_pct']:.1f}% ({stats['passed']}/{stats['n_trials']})",
            "detail": f"Verified Harbor TB 4.1 run · {stats['passed']}/{stats['n_trials']} passed · {stats['tasks_per_dollar']:.2f} solved tasks/$",
            "suite_cost": f"${stats['total_cost_usd']:.2f} ({stats['n_trials']} rollouts)",
            "tokens": "Zero-MCP + Insi + Memory",
            "rank": args.rank,
            "status": "verified_live",
            "source_label": args.source_label,
            "source_url": args.source_url,
            "is_incord": True,
            "base_model_id": "tb-gemini-hydrogen",
            "boost_chain_ids": ["tb-gemini-hydrogen", "tb-gemini-carbon"],
            "label_dx": 15,
            "label_dy": -8,
            "label_anchor": "start",
        }
        entries = payload["terminal_bench"]["entries"]
        replaced = False
        for i, existing in enumerate(entries):
            if existing.get("id") == args.id:
                entries[i] = entry
                replaced = True
                break
        if not replaced:
            entries.insert(0, entry)
        payload["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        args.charts_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Upserted {args.id}: {stats}")

    errors = validate_charts_data(payload)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1

    if args.validate or not args.upsert_tb_job:
        print(f"CHARTS_JSON_OK ({len(payload['terminal_bench']['entries'])} TB 4.1 entries, {len(payload['memory_bench']['entries'])} memory entries)")
        for row in payload["terminal_bench"]["entries"]:
            tpd = (row["resolution_pct"] / 100.0) / row["cost_per_rollout_usd"]
            cps = row["cost_per_rollout_usd"] / (row["resolution_pct"] / 100.0)
            print(f"  {row['short_label']:32s}  res={row['resolution_pct']:5.1f}%  rollout=${row['cost_per_rollout_usd']:5.2f}  tasks/$={tpd:5.2f}  $/solved=${cps:5.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
