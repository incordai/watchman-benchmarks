"""Track 5: Orchestration Model-Routing & Checkpoint-Resume Cost Model (Explicit Simulation).

Honest classification: `status: "simulation"`.
Models provider spend across 25 multi-tier tasks comparing Frontier-Only (`claude-opus-4`) +
uncheckpointed crash replay vs Watchman complexity-tier routing + compact checkpoint resume.
All modeling assumptions are explicitly listed in `assumptions` and ZERO modeled numbers are
labeled as live provider billing.
"""

from __future__ import annotations

import json
import sys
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

TIER_MODEL_ROUTE = {
    "trivial": "claude-haiku-4",
    "standard": "claude-sonnet-4",
    "complex": "claude-sonnet-4",
    "architectural": "claude-opus-4",
}

ASSUMPTIONS = {
    "baseline_model": "claude-opus-4 (frontier-only for all tiers)",
    "watchman_routing": TIER_MODEL_ROUTE,
    "input_token_multiplier": 1.0,
    "note_on_input_tokens": "Set to 1.0x (equal input tokens) so routing and checkpoint-resume savings are isolated with zero assumed memory-compression multiplier.",
    "checkpoint_resume_handoff_tokens": 450,
    "checkpoint_resume_output_tokens": 120,
    "orchestrator_router_overhead_tokens_per_task": 350,
}


def main() -> None:
    ds = json.loads((ROOT / "datasets" / "orchestration_tasks.json").read_text(encoding="utf-8"))
    pricing = load_pricing()
    tasks = ds["tasks"]

    base_total_cost = 0.0
    watch_total_cost = 0.0
    base_total_tokens = 0
    watch_total_tokens = 0
    crash_tasks = 0
    base_crash_waste_tokens = 0
    watch_crash_waste_tokens = 0

    rows = []
    for t in tasks:
        tier = t["tier"]
        in_tok = int(t["input_tokens"])
        out_tok = int(t["output_tokens"])
        crash_frac = t.get("crash_at_step")

        # Baseline: Frontier model for every task; mid-run crash wastes all progress up to crash_frac.
        base_extra_in = int(in_tok * crash_frac) if crash_frac else 0
        base_extra_out = int(out_tok * crash_frac) if crash_frac else 0
        base_in = in_tok + base_extra_in
        base_out = out_tok + base_extra_out
        base_cost = estimate_cost_usd("claude-opus-4", base_in, base_out, pricing=pricing)

        # Watchman: identical base input tokens (1.0x — NO assumed 42% discount!), plus explicit router overhead,
        # routed by complexity tier, resuming crashes with a compact 450-token checkpoint handoff.
        routed_model = TIER_MODEL_ROUTE[tier]
        router_overhead_cost = estimate_cost_usd("claude-haiku-4", 350, 60, pricing=pricing)
        watch_extra_in = 450 if crash_frac else 0
        watch_extra_out = 120 if crash_frac else 0
        watch_in = in_tok + watch_extra_in
        watch_out = out_tok + watch_extra_out
        watch_cost = round(
            estimate_cost_usd(routed_model, watch_in, watch_out, pricing=pricing) + router_overhead_cost,
            6,
        )

        if crash_frac:
            crash_tasks += 1
            base_crash_waste_tokens += base_extra_in + base_extra_out
            watch_crash_waste_tokens += watch_extra_in + watch_extra_out

        base_total_cost += base_cost
        watch_total_cost += watch_cost
        base_total_tokens += base_in + base_out
        watch_total_tokens += watch_in + watch_out + 410

        rows.append(
            {
                "id": t["id"],
                "tier": tier,
                "title": t["title"],
                "baseline_model": "claude-opus-4",
                "watchman_model": routed_model,
                "had_crash": bool(crash_frac),
                "baseline_tokens": base_in + base_out,
                "watchman_tokens": watch_in + watch_out + 410,
                "baseline_cost_usd": base_cost,
                "watchman_cost_usd": watch_cost,
                "cost_savings_pct": round((1.0 - watch_cost / max(base_cost, 1e-9)) * 100.0, 2),
            }
        )

    n = len(tasks)
    cost_savings_pct = round((1.0 - watch_total_cost / base_total_cost) * 100.0, 2)
    crash_waste_reduction_pct = round(
        (1.0 - watch_crash_waste_tokens / max(base_crash_waste_tokens, 1)) * 100.0, 2
    )
    base_tpd = successful_tasks_per_dollar(n, base_total_cost)
    watch_tpd = successful_tasks_per_dollar(n, watch_total_cost)

    result = {
        "track": "orchestration",
        "status": "simulation",
        "scope": "Cost-routing & checkpoint-resume model at 1.0x equal input tokens (includes orchestrator router cost; not live provider spend)",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "assumptions": ASSUMPTIONS,
        "total_tasks": n,
        "crash_recovery_tasks": crash_tasks,
        "summary": {
            "baseline_total_cost_usd": round(base_total_cost, 4),
            "watchman_total_cost_usd": round(watch_total_cost, 4),
            "cost_reduction_pct": cost_savings_pct,
            "token_reduction_pct": round((1.0 - watch_total_tokens / base_total_tokens) * 100.0, 2),
            "crash_recovery_waste_reduction_pct": crash_waste_reduction_pct,
            "baseline_tasks_per_dollar": base_tpd,
            "watchman_tasks_per_dollar": watch_tpd,
            "efficiency_multiplier": round(watch_tpd / max(base_tpd, 1e-9), 2),
        },
        "tasks": rows,
    }

    out_path = ROOT / "results" / "raw" / "orchestration.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        f"[orchestration] simulation (equal 1.0x input tokens + router overhead): "
        f"${base_total_cost:.2f} -> ${watch_total_cost:.2f} (-{cost_savings_pct}%, "
        f"{base_tpd} -> {watch_tpd} tasks/$ | {result['summary']['efficiency_multiplier']}x)"
    )


if __name__ == "__main__":
    main()
