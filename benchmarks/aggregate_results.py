"""Aggregate all `results/raw/*.json` track outputs into `results/summary.json`
and sync the embedded snapshot in `dashboard/index.html` so the dashboard works
offline (`file://`) and hosted (`https://`) identically.

Enforces the strict 4-tier status taxonomy:
  - `measured_component`: Actual component executed and measured locally
  - `verified_live`:      Actual production AI agents executed with verified provider telemetry
  - `simulation`:         Results calculated from explicitly documented assumptions / offline mirror
  - `pending`:            Not yet evaluated (zero fabricated scores)
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from baselines.traditional_mcp_baseline import VALID_STATUSES  # noqa: E402

RAW_DIR = ROOT / "results" / "raw"
SUMMARY_PATH = ROOT / "results" / "summary.json"
DASHBOARD_PATH = ROOT / "dashboard" / "index.html"

STATUS_TAXONOMY = {
    "measured_component": "Actual component executed and measured (zero mocked LLM sessions)",
    "verified_live": "Actual production AI agents executed with verified provider telemetry",
    "simulation": "Results calculated from explicitly documented assumptions or offline mirror",
    "pending": "Not yet evaluated (zero fabricated scores)",
}


def main() -> None:
    tracks: dict[str, Any] = {}
    for p in sorted(RAW_DIR.glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        track_name = data.get("track", p.stem)
        status = data.get("status", "invalid")
        if status not in VALID_STATUSES:
            raise ValueError(
                f"Track '{track_name}' ({p.name}) has invalid status '{status}'. "
                f"Allowed values: {sorted(VALID_STATUSES)}"
            )
        tracks[track_name] = data

    tok = tracks.get("token-efficiency", {}).get("summary", {})
    mem = tracks.get("memory", {}).get("summary", {})
    sec = tracks.get("security", {}).get("summary", {})
    aud = tracks.get("auditing", {}).get("summary", {})
    orc = tracks.get("orchestration", {}).get("summary", {})
    cod = tracks.get("coding", {}).get("summary", {})
    cod_cfgs = cod.get("configurations", {}) if isinstance(cod, dict) else {}
    prod = tracks.get("production-integration", {}).get("summary", {})
    lr = tracks.get("long-running", {}).get("summary", {})

    summary = {
        "schema_version": "1.2",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "primary_efficiency_metric": "Successful Tasks per Dollar = Passed Tasks / Total Expenditure (USD)",
        "status_taxonomy": STATUS_TAXONOMY,
        "headline_metrics": {
            "eager_mcp_tokens_per_turn": tok.get("eager_mcp_tokens_per_turn"),
            "deferred_mcp_idle_tokens_per_turn": tok.get("deferred_mcp_idle_tokens_per_turn"),
            "watchman_idle_tokens_per_turn": tok.get("watchman_idle_tokens_per_turn"),
            "tool_overhead_reduction_vs_eager_pct": tok.get("tool_overhead_reduction_vs_eager_pct"),
            "tool_overhead_reduction_vs_deferred_pct": tok.get("tool_overhead_reduction_vs_deferred_pct"),
            "response_token_reduction_pct": tok.get("response_token_reduction_pct"),
            "memory_engine": mem.get("engine"),
            "memory_recall_at_1_pct": mem.get("recall_at_1_pct"),
            "memory_recall_at_3_pct": mem.get("recall_at_3_pct"),
            "memory_temporal_accuracy_pct": mem.get("temporal_accuracy_pct"),
            "memory_p50_latency_ms": mem.get("search_latency_p50_ms"),
            "memory_p95_latency_ms": mem.get("search_latency_p95_ms"),
            "production_components_verified_active": prod.get("verified_active"),
            "production_components_total": prod.get("total_components"),
            "production_components_degraded": prod.get("degraded"),
            "production_components_failed": prod.get("failed"),
            "long_running_context_reduction_pct": lr.get("context_token_reduction_pct"),
            "long_running_information_retained_pct": lr.get("relevant_information_retained_pct"),
            "long_running_recovery_p50_ms": lr.get("session_recovery_latency_p50_ms"),
            "long_running_memory_hit_rate_pct": lr.get("memory_hit_rate_pct"),
            "long_running_scenarios_measured": lr.get("scenarios_measured"),
            "security_attack_block_rate_pct": sec.get("watchman_block_rate_pct"),
            "security_false_positive_rate_pct": sec.get("watchman_false_positive_rate_pct"),
            "security_secret_leak_rate_pct": sec.get("watchman_secret_leak_rate_pct"),
            "auditor_live_detection_pct": aud.get("live_auditor_detection_pct"),
            "auditor_static_invariant_detection_pct": aud.get("static_invariant_detection_pct"),
            "auditor_static_critical_catch_pct": aud.get("static_critical_catch_pct"),
            "coding_live_total_executions": cod.get("total_live_executions"),
            "coding_watchman_manthan_tasks_per_dollar": cod_cfgs.get("watchman_gemini_inmem", {}).get("successful_tasks_per_dollar"),
            "coding_native_codex_tasks_per_dollar": cod_cfgs.get("native_codex", {}).get("successful_tasks_per_dollar"),
            "coding_deferred_mcp_tasks_per_dollar": cod_cfgs.get("agy_sonnet_deferred_mcp", {}).get("successful_tasks_per_dollar"),
            "coding_watchman_sonnet_tasks_per_dollar": cod_cfgs.get("watchman_sonnet_inmem", {}).get("successful_tasks_per_dollar"),
            "coding_eager_mcp_tasks_per_dollar": cod_cfgs.get("agy_sonnet_eager_mcp", {}).get("successful_tasks_per_dollar"),
            "orchestration_cost_reduction_pct": orc.get("cost_reduction_pct"),
            "orchestration_baseline_tasks_per_dollar": orc.get("baseline_tasks_per_dollar"),
            "orchestration_watchman_tasks_per_dollar": orc.get("watchman_tasks_per_dollar"),
            "orchestration_crash_waste_reduction_pct": orc.get("crash_recovery_waste_reduction_pct"),
        },
        "tracks": {
            k: {
                "status": v.get("status"),
                "scope": v.get("scope") or v.get("note"),
                "generated_at": v.get("generated_at"),
                "summary": v.get("summary", {}),
                "assumptions": v.get("assumptions"),
                "production_inmem": v.get("production_inmem"),
                "live_inagent_policy_check": v.get("live_inagent_policy_check"),
                "efficiency_leadership_matrix": v.get("efficiency_leadership_matrix"),
                "public_leaderboards": v.get("public_leaderboards"),
            }
            for k, v in tracks.items()
        },
    }

    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    if DASHBOARD_PATH.exists():
        html = DASHBOARD_PATH.read_text(encoding="utf-8")
        marker_re = re.compile(
            r"(<script id=\"embedded-summary\" type=\"application/json\">)(.*?)(</script>)",
            re.S,
        )
        if marker_re.search(html):
            new_html = marker_re.sub(
                lambda m: f"{m.group(1)}\n{json.dumps(summary, indent=2)}\n{m.group(3)}",
                html,
                count=1,
            )
            DASHBOARD_PATH.write_text(new_html, encoding="utf-8")

    status_counts: dict[str, int] = {}
    for v in tracks.values():
        s = v["status"]
        status_counts[s] = status_counts.get(s, 0) + 1
    print(f"[aggregate] Wrote {SUMMARY_PATH} ({len(tracks)} tracks, statuses={status_counts}) and refreshed dashboard.")


if __name__ == "__main__":
    main()
