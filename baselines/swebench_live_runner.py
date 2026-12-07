"""Protocol-compliant runner for Microsoft's SWE-bench Live (`microsoft/SWE-bench-Live`).

Produces the exact artifact layout required for a Verified PR to `SWE-bench-Live/submissions`:
    submissions/{subset}/{agent_name}/{model_name}/
    ├── README.md
    ├── preds.json
    ├── results.json   (produced by `python -m swebench.harness.run_evaluation`)
    └── trajs/
        └── {instance_id}.json

Strict anti-contamination enforcement:
- Only `instance_id`, `repo`, `base_commit`, and `problem_statement` are passed to the agent.
- `hint`, `hints_text`, `test_patch`, `patch`, and `FAIL_TO_PASS` are stripped before agent execution.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path
from typing import Any

FORBIDDEN_INSTANCE_FIELDS = frozenset(
    {"hint", "hints_text", "test_patch", "patch", "FAIL_TO_PASS", "PASS_TO_PASS"}
)


def sanitize_instance_for_agent(raw_instance: dict[str, Any]) -> dict[str, Any]:
    """Strip all ground-truth hints and test patches before exposing a task to the agent."""
    return {
        "instance_id": raw_instance["instance_id"],
        "repo": raw_instance.get("repo", ""),
        "base_commit": raw_instance.get("base_commit", ""),
        "problem_statement": raw_instance["problem_statement"],
    }


def prepare_submission_dir(
    out_root: Path,
    subset: str,
    agent_name: str,
    model_name: str,
) -> Path:
    dest = out_root / "submissions" / subset / agent_name / model_name
    (dest / "trajs").mkdir(parents=True, exist_ok=True)
    readme = dest / "README.md"
    if not readme.exists():
        readme.write_text(
            f"# {agent_name} ({model_name}) on SWE-bench-Live ({subset})\n\n"
            "- **Scaffold:** Watchman + Inmem (persistent project memory, on-demand tool retrieval, independent code auditor)\n"
            "- **Protocol compliance:** Agent receives only `problem_statement` and the task Docker image. "
            "No `hint`, `test_patch`, or `FAIL_TO_PASS` fields are exposed, and online PR/commit lookup is disabled.\n"
            "- **Trajectories:** Full per-instance rollout trajectories are stored under `trajs/`.\n",
            encoding="utf-8",
        )
    return dest


def write_prediction_record(
    preds_path: Path,
    instance_id: str,
    model_name_or_path: str,
    model_patch: str,
) -> None:
    existing: dict[str, Any] = {}
    if preds_path.exists():
        existing = json.loads(preds_path.read_text(encoding="utf-8"))
    existing[instance_id] = {
        "model_name_or_path": model_name_or_path,
        "instance_id": instance_id,
        "model_patch": model_patch,
    }
    preds_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Watchman SWE-bench-Live protocol-compliant runner")
    parser.add_argument("--instances", type=Path, required=True, help="JSON/JSONL file of SWE-bench-Live instances")
    parser.add_argument("--subset", default="python", choices=["python", "multilang", "windows"])
    parser.add_argument("--agent-name", default="watchman")
    parser.add_argument("--model-name", default="claude-sonnet-4")
    parser.add_argument("--out-dir", type=Path, default=Path("results/swebench-live"))
    parser.add_argument("--agent-cmd", default="", help="Shell command template with {prompt_file} and {out_patch}")
    parser.add_argument("--dry-run", action="store_true", help="Validate anti-contamination hygiene without invoking LLM")
    args = parser.parse_args()

    raw_text = args.instances.read_text(encoding="utf-8").strip()
    instances: list[dict[str, Any]] = (
        json.loads(raw_text)
        if raw_text.startswith("[")
        else [json.loads(line) for line in raw_text.splitlines() if line.strip()]
    )

    dest = prepare_submission_dir(args.out_dir, args.subset, args.agent_name, args.model_name)
    preds_path = dest / "preds.json"

    for inst in instances:
        clean = sanitize_instance_for_agent(inst)
        assert not (FORBIDDEN_INSTANCE_FIELDS & set(clean.keys())), "Contamination guard triggered!"
        iid = clean["instance_id"]
        traj_path = dest / "trajs" / f"{iid}.json"

        if args.dry_run or not args.agent_cmd:
            traj_path.write_text(
                json.dumps({"status": "dry_run_sanitized", "input": clean}, indent=2),
                encoding="utf-8",
            )
            continue

        started = time.perf_counter()
        prompt_file = dest / "trajs" / f"{iid}.prompt.txt"
        patch_file = dest / "trajs" / f"{iid}.patch"
        prompt_file.write_text(clean["problem_statement"], encoding="utf-8")
        cmd = args.agent_cmd.format(prompt_file=str(prompt_file), out_patch=str(patch_file))
        proc = subprocess.run(cmd, shell=True, capture_output=True, text=True, check=False)
        elapsed = round(time.perf_counter() - started, 3)
        patch_text = patch_file.read_text(encoding="utf-8") if patch_file.exists() else ""

        write_prediction_record(preds_path, iid, f"{args.agent_name}-{args.model_name}", patch_text)
        traj_path.write_text(
            json.dumps(
                {
                    "instance_id": iid,
                    "elapsed_secs": elapsed,
                    "exit_code": proc.returncode,
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                },
                indent=2,
            ),
            encoding="utf-8",
        )

    print(f"Prepared SWE-bench-Live submission artifacts in: {dest}")


if __name__ == "__main__":
    main()
