"""Local pre-flight checker mirroring official Terminal-Bench leaderboard `static_analysis.py`.

Topic: Terminal-Bench SUBMIT.md pre-flight compliance verifier

Validates any Harbor job YAML or completed local Harbor job directory BEFORE uploading/opening
a PR against `harbor-framework/terminal-bench`, checking:
1. `timeout_multiplier` is `None` or `1.0`.
2. Zero agent/verifier/environment timeout or resource overrides.
3. Matching `agent.name`, `model_name`, and `kwargs.reasoning_effort`.
4. Every rewarded trial has a schema-valid `ATIF-v1.6` `agent/trajectory.json`.
5. Reports task coverage and minimum trials-per-task (`>= 5` required for full submission).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import yaml
from harbor.models.trajectories import Trajectory

# Topic: SUBMIT.md forbidden override keys
_FORBIDDEN_MULTIPLIERS = (
    "agent_timeout_multiplier",
    "verifier_timeout_multiplier",
    "agent_setup_timeout_multiplier",
    "environment_build_timeout_multiplier",
)
# Topic: SUBMIT.md forbidden override keys
_FORBIDDEN_AGENT_OVERRIDES = ("override_timeout_sec", "override_setup_timeout_sec", "max_timeout_sec")
# Topic: SUBMIT.md forbidden override keys
_FORBIDDEN_VERIFIER_OVERRIDES = ("override_timeout_sec", "max_timeout_sec")
# Topic: SUBMIT.md forbidden override keys
_FORBIDDEN_ENV_OVERRIDES = ("override_cpus", "override_gpus", "override_memory_mb", "override_storage_mb")


# Topic: SUBMIT.md config override checker
def check_config_overrides(config: dict[str, Any]) -> list[str]:
    """Return list of SUBMIT.md static_analysis.py config violations for a job or trial config."""
    failures: list[str] = []
    tm = config.get("timeout_multiplier")
    if tm is not None and tm != 1.0:
        failures.append(f"timeout_multiplier={tm} (must be None or 1.0)")
    for key in _FORBIDDEN_MULTIPLIERS:
        if config.get(key) is not None:
            failures.append(f"{key}={config.get(key)} (must be None)")

    agents = config.get("agents")
    if isinstance(agents, list):
        for i, a in enumerate(agents):
            if isinstance(a, dict):
                for key in _FORBIDDEN_AGENT_OVERRIDES:
                    if a.get(key) is not None:
                        failures.append(f"agents[{i}].{key}={a.get(key)} (must be None)")
                if not a.get("name"):
                    failures.append(f"agents[{i}].name is missing (breaks static_analysis matching_agent)")
    elif isinstance(config.get("agent"), dict):
        a = config["agent"]
        for key in _FORBIDDEN_AGENT_OVERRIDES:
            if a.get(key) is not None:
                failures.append(f"agent.{key}={a.get(key)} (must be None)")

    verifier = config.get("verifier") or {}
    if isinstance(verifier, dict):
        for key in _FORBIDDEN_VERIFIER_OVERRIDES:
            if verifier.get(key) is not None:
                failures.append(f"verifier.{key}={verifier.get(key)} (must be None)")

    env = config.get("environment") or {}
    if isinstance(env, dict):
        for key in _FORBIDDEN_ENV_OVERRIDES:
            if env.get(key) is not None:
                failures.append(f"environment.{key}={env.get(key)} (must be None)")
    return failures


# Topic: SUBMIT.md completed job directory verifier
def verify_job_dir(job_dir: Path, *, require_five_trials: bool = False) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate every trial config and ATIF trajectory inside a completed Harbor job directory."""
    failures: list[str] = []
    task_counts: Counter[str] = Counter()
    rewarded = 0
    atif_valid = 0
    total_trials = 0

    for res_path in sorted(job_dir.rglob("result.json")):
        if res_path.parent == job_dir:
            continue
        total_trials += 1
        data = json.loads(res_path.read_text(encoding="utf-8"))
        tname = str(data.get("task_name") or res_path.parent.name)
        task_counts[tname] += 1

        cfg = data.get("config") or {}
        for err in check_config_overrides(cfg):
            failures.append(f"{res_path.parent.name}: {err}")

        reward = ((data.get("verifier_result") or {}).get("rewards") or {}).get("reward")
        is_pass = isinstance(reward, (int, float)) and float(reward) > 0.0
        if is_pass:
            rewarded += 1
            traj_path = res_path.parent / "agent" / "trajectory.json"
            if not traj_path.is_file():
                failures.append(f"{res_path.parent.name}: rewarded trial missing agent/trajectory.json (ATIF)")
            else:
                try:
                    Trajectory.model_validate_json(traj_path.read_text(encoding="utf-8"))
                    atif_valid += 1
                except Exception as exc:
                    failures.append(f"{res_path.parent.name}: invalid ATIF trajectory.json: {exc}")

    if total_trials == 0:
        failures.append(f"No trial result.json files found in {job_dir}")

    if require_five_trials:
        for task_name, cnt in sorted(task_counts.items()):
            if cnt < 5:
                failures.append(f"{task_name}: only {cnt} trial(s), SUBMIT.md requires >= 5 per task")

    summary = {
        "total_trials": total_trials,
        "unique_tasks": len(task_counts),
        "rewarded_trials": rewarded,
        "atif_valid_rewarded": atif_valid,
        "min_trials_per_task": min(task_counts.values()) if task_counts else 0,
    }
    return len(failures) == 0, failures, summary


# Topic: SUBMIT.md CLI entrypoint
def main() -> int:
    """CLI entrypoint checking a Harbor YAML config and/or completed Harbor job directory."""
    ap = argparse.ArgumentParser(description="Verify Terminal-Bench SUBMIT.md compliance locally.")
    ap.add_argument("--config", type=Path, help="Path to Harbor job YAML config to validate.")
    ap.add_argument("--job-dir", type=Path, help="Path to completed Harbor job directory to validate.")
    ap.add_argument(
        "--full-submission",
        action="store_true",
        help="Enforce >= 5 trials per task (required before opening an official leaderboard PR).",
    )
    args = ap.parse_args()

    ok = True
    if args.config:
        raw = yaml.safe_load(args.config.read_text(encoding="utf-8"))
        errs = check_config_overrides(raw)
        if errs:
            ok = False
            print(f"CONFIG FAIL ({args.config}):")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"CONFIG PASS ({args.config}): 0 SUBMIT.md override violations.")

    if args.job_dir:
        job_ok, errs, summary = verify_job_dir(args.job_dir, require_five_trials=args.full_submission)
        print("JOB SUMMARY:", json.dumps(summary))
        if not job_ok:
            ok = False
            print(f"JOB FAIL ({args.job_dir}):")
            for e in errs[:25]:
                print(f"  - {e}")
        else:
            print(f"JOB PASS ({args.job_dir}): all checked trials & ATIF trajectories valid.")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
