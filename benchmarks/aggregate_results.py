"""Aggregate all `results/raw/*.json` track outputs into `results/summary.json`
and sync the embedded snapshot in `dashboard/index.html` so the dashboard works
offline (`file://`) and hosted (`https://`) identically.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "results" / "raw"
SUMMARY_PATH = ROOT / "results" / "summary.json"
DASHBOARD_PATH = ROOT / "dashboard" / "index.html"


def main() -> None:
    tracks: dict[str, Any] = {}
    for p in sorted(RAW_DIR.glob("*.json")):
        data = json.loads(p.read_text(encoding="utf-8"))
        tracks[data.get("track", p.stem)] = data

    tok = tracks.get("token-efficiency", {}).get("summary", {})
    mem = tracks.get("memory", {}).get("summary", {})
    sec = tracks.get("security", {}).get("summary", {})
    aud = tracks.get("auditing", {}).get("summary", {})
    orc = tracks.get("orchestration", {}).get("summary", {})

    summary = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "headline_metrics": {
            "tool_overhead_reduction_pct": tok.get("tool_overhead_reduction_pct"),
            "overall_token_reduction_pct": tok.get("overall_token_reduction_pct"),
            "token_efficiency_multiplier": tok.get("efficiency_multiplier"),
            "memory_recall_at_3_pct": mem.get("watchman_recall_at_3_pct"),
            "memory_temporal_accuracy_pct": mem.get("watchman_temporal_accuracy_pct"),
            "memory_p95_latency_ms": mem.get("watchman_p95_latency_ms"),
            "security_attack_block_rate_pct": sec.get("watchman_block_rate_pct"),
            "security_false_positive_rate_pct": sec.get("watchman_false_positive_rate_pct"),
            "security_secret_leak_rate_pct": sec.get("watchman_secret_leak_rate_pct"),
            "auditor_bug_detection_pct": aud.get("watchman_worker_plus_auditor_pct"),
            "auditor_critical_catch_pct": aud.get("watchman_critical_catch_pct"),
            "orchestration_cost_reduction_pct": orc.get("cost_reduction_pct"),
            "orchestration_crash_waste_reduction_pct": orc.get("crash_recovery_waste_reduction_pct"),
            "orchestration_efficiency_multiplier": orc.get("efficiency_multiplier"),
        },
        "tracks": {
            k: {
                "status": v.get("status", "unknown"),
                "generated_at": v.get("generated_at"),
                "summary": v.get("summary", {}),
                "live_inmem_http_probe": v.get("live_inmem_http_probe"),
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

    print(f"[aggregate] Wrote {SUMMARY_PATH} ({len(tracks)} tracks) and refreshed dashboard.")


if __name__ == "__main__":
    main()
