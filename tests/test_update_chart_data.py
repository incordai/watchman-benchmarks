from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import update_chart_data as ucd


# Topic: tests
class UpdateChartDataTests(unittest.TestCase):
    """Unit tests for data/charts.json schema validation and Harbor job aggregation."""
    def test_repo_charts_json_is_valid(self) -> None:
        payload = json.loads(ucd.DEFAULT_CHARTS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(ucd.validate_charts_data(payload), [])
        self.assertGreaterEqual(len(payload["terminal_bench"]["entries"]), 12)
        self.assertGreaterEqual(len(payload["memory_bench"]["entries"]), 6)

    def test_validate_catches_invalid_entries(self) -> None:
        broken = {
            "schema_version": 2,
            "terminal_bench": {
                "entries": [
                    {"id": "dup", "cost_per_rollout_usd": 0, "resolution_pct": 120, "source_url": "http://bad"}
                ]
            },
            "memory_bench": {
                "entries": [
                    {"id": "m1", "latency_ms": -1, "accuracy_pct": 50, "source_url": "ftp://bad"}
                ]
            },
        }
        errs = ucd.validate_charts_data(broken)
        self.assertGreaterEqual(len(errs), 5)

    def test_summarize_and_upsert_harbor_job(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job = root / "sample-job"
            for name, reward, cost in [("t1__aaa", "1.0", 0.50), ("t2__bbb", "1.0", 0.30), ("t3__ccc", "0.0", 0.40)]:
                td = job / name
                (td / "verifier").mkdir(parents=True)
                (td / "verifier" / "reward.txt").write_text(f"{reward}\n", encoding="utf-8")
                (td / "result.json").write_text(json.dumps({"agent_result": {"cost_usd": cost}}), encoding="utf-8")

            stats = ucd.summarize_harbor_job(job)
            self.assertEqual(stats["n_trials"], 3)
            self.assertEqual(stats["passed"], 2)
            self.assertAlmostEqual(stats["resolution_pct"], 66.7, places=1)
            self.assertAlmostEqual(stats["cost_per_rollout_usd"], 0.4, places=4)
            self.assertAlmostEqual(stats["tasks_per_dollar"], round(0.667 / 0.4, 3), places=3)

            charts_copy = root / "charts.json"
            charts_copy.write_text(ucd.DEFAULT_CHARTS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            rc = ucd.main([
                "--charts-file", str(charts_copy),
                "--upsert-tb-job", str(job),
                "--id", "wm-tb41-test",
                "--label", "Watchman Test Run",
                "--short-label", "Watchman Test",
            ])
            self.assertEqual(rc, 0)
            updated = json.loads(charts_copy.read_text(encoding="utf-8"))
            self.assertEqual(updated["terminal_bench"]["entries"][0]["id"], "wm-tb41-test")
            self.assertEqual(updated["terminal_bench"]["entries"][0]["cost_per_rollout_usd"], 0.4)


if __name__ == "__main__":
    unittest.main()
