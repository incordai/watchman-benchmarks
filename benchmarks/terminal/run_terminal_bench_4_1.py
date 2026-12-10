"""Run controlled Terminal-Bench 4.1 evaluations via Harbor + isolated production `inmem`.

Starts a dedicated, isolated `inmem` instance on a non-9180 port (writing `memory-config.toml`
and setting `MEMORY_SERVICE_BIND`), runs Harbor for the selected arm/model/tasks, prints a full
telemetry + pass-rate summary, and shuts down the isolated `inmem` cleanly on exit.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_INMEM_BIN = Path(r"D:\Projects\watchman\target\release\inmem.exe")
DEFAULT_DATASET_PATH = ROOT / ".tmp-bench" / "tb41-check" / "terminal-bench"

ARM_IMPORT_PATHS: dict[str, str] = {
    "A": "baselines.watchman_terminal_bench_agent:NativeTerminalBenchAgent",
    "E": "baselines.watchman_terminal_bench_agent:WatchmanTerminalBenchAgent",
    "E-multimodel": "baselines.watchman_terminal_bench_agent:WatchmanMultiModelTerminalBenchAgent",
}


def _find_free_port(preferred: int = 19180) -> int:
    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return int(s.getsockname()[1])
        except OSError:
            continue
    raise RuntimeError("Could not find a free localhost TCP port for isolated inmem")


def _wait_for_health(url: str, timeout_sec: float = 30.0) -> dict[str, Any]:
    deadline = time.time() + timeout_sec
    last_err: Exception | None = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{url}/v1/memory/health", timeout=2.0) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
        time.sleep(0.35)
    raise RuntimeError(f"Isolated inmem failed health check at {url}: {last_err}")


# W17: Verified GPU-required tasks from Terminal-Bench 4.1 `task.toml` (`environment.gpus > 0`).
# Only 3 of the 66 TB 4.1 tasks require an H100 GPU; the remaining 63 tasks are CPU-only.
GPU_REQUIRED_TASKS: frozenset[str] = frozenset(
    {
        "fp8-rmsnorm-gemm",
        "jax-speedrun-gpu",
        "math-eval-grader",
    }
)


def _task_requires_gpu(dataset_dir: Path, task_name: str) -> bool:
    """Read `environment.gpus` from `<dataset_dir>/<task_name>/task.toml` with fallback to `GPU_REQUIRED_TASKS`."""
    toml_path = dataset_dir / task_name / "task.toml"
    if toml_path.is_file():
        try:
            import tomllib

            meta = tomllib.loads(toml_path.read_text(encoding="utf-8"))
            gpus = int(((meta.get("environment") or {}).get("gpus") or 0))
            return gpus > 0
        except Exception:
            pass
    return task_name in GPU_REQUIRED_TASKS


def _discover_tasks(dataset_dir: Path, requested: list[str] | None, suite: str) -> list[str]:
    """Discover tasks (either explicit list or all 66 from dataset_dir) filtered by compute tier."""
    if requested:
        candidates = list(requested)
    elif dataset_dir.is_dir():
        candidates = sorted(p.name for p in dataset_dir.iterdir() if p.is_dir() and (p / "task.toml").is_file())
    else:
        candidates = []
    selected: list[str] = []
    for t in candidates:
        is_gpu = _task_requires_gpu(dataset_dir, t)
        if suite == "all" or (suite == "cpu-only" and not is_gpu) or (suite == "gpu-required" and is_gpu):
            selected.append(t)
    return selected


def _completed_tasks_in_job(job_dir: Path) -> set[str]:
    """Return task names that already finished cleanly (without Harbor exception) in `job_dir`."""
    done: set[str] = set()
    if not job_dir.is_dir():
        return done
    for res_path in job_dir.rglob("result.json"):
        if res_path.parent == job_dir:
            continue
        try:
            r = json.loads(res_path.read_text(encoding="utf-8"))
            if r.get("exception_info"):
                continue
            name = str(r.get("task_name") or "").strip()
            if name:
                done.add(name)
                done.add(name.split("/")[-1])
        except Exception:
            continue
    return done


def _start_isolated_inmem(
    inmem_bin: Path,
    port: int,
    embed_mode: str = "none",
) -> tuple[subprocess.Popen[str], tempfile.TemporaryDirectory[str], str, dict[str, Any]]:
    if not inmem_bin.exists():
        raise FileNotFoundError(f"Production inmem binary not found: {inmem_bin}")

    tmp_root = ROOT / ".tmp-bench" / "harbor-inmem"
    tmp_root.mkdir(parents=True, exist_ok=True)
    tmp_dir = tempfile.TemporaryDirectory(prefix=f"inmem-{port}-", dir=str(tmp_root))
    tmp_path = Path(tmp_dir.name)
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    model_dir = os.environ.get("MEMORY_MODEL_DIR", "").strip()
    if not model_dir:
        cand = Path.home() / ".incord" / "models" / "incord-rag"
        if cand.exists():
            model_dir = str(cand)

    cfg_lines = [
        f'bind = "127.0.0.1:{port}"',
        f'data_dir = "{data_dir.as_posix()}"',
        'admin_token = "harbor-isolated-dec6-token"',
    ]
    if model_dir:
        cfg_lines.append(f'model_dir = "{Path(model_dir).as_posix()}"')
    (tmp_path / "memory-config.toml").write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")

    env = os.environ.copy()
    env["INCORD_HOME"] = str(tmp_path)
    env["MEMORY_DATA_DIR"] = str(data_dir)
    env["MEMORY_SERVICE_BIND"] = f"127.0.0.1:{port}"
    env["MEMORY_BIND"] = f"127.0.0.1:{port}"
    env["MEMORY_ADMIN_TOKEN"] = "harbor-isolated-dec6-token"
    env["MEMORY_LOG_PATH"] = str(tmp_path / "inmem.log")
    env["MEMORY_SYNC_AUTO"] = "0"
    env["MEMORY_JOBS_INTERVAL_SECS"] = "0"
    if model_dir and embed_mode == "local":
        env["MEMORY_MODEL_DIR"] = model_dir
        env["MEMORY_EMBED_DIR"] = model_dir
    # W8: Default to lean MEMORY_EMBED_MODE=none (<100 MB RAM) for terminal benchmarks
    # unless explicitly overridden to "local" for semantic memory evaluation.
    env["MEMORY_EMBED_MODE"] = embed_mode

    proc = subprocess.Popen(
        [str(inmem_bin), "serve"],
        cwd=str(tmp_path),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        health = _wait_for_health(url, timeout_sec=35.0)
    except Exception:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
        tmp_dir.cleanup()
        raise
    return proc, tmp_dir, url, health


def _summarize_job(job_dir: Path) -> dict[str, Any]:
    trials: list[dict[str, Any]] = []
    for res_path in sorted(job_dir.rglob("result.json")):
        if res_path.parent == job_dir:
            continue
        try:
            r = json.loads(res_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        task_name = r.get("task_name") or res_path.parent.name
        vr = r.get("verifier_result") or {}
        rewards = vr.get("rewards") or {}
        reward = float(rewards.get("reward", 0.0)) if rewards else 0.0
        ar = r.get("agent_result") or {}
        tel_path = res_path.parent / "agent" / "watchman_production_telemetry.json"
        tel = json.loads(tel_path.read_text(encoding="utf-8")) if tel_path.exists() else {}
        active_comps = [
            k for k, v in (tel.get("components") or {}).items()
            if isinstance(v, dict) and v.get("invocations", 0) > 0
        ]
        trials.append(
            {
                "task": task_name,
                "reward": reward,
                "passed": reward >= 1.0,
                "n_input_tokens": ar.get("n_input_tokens", 0),
                "n_cache_tokens": ar.get("n_cache_tokens", 0),
                "n_output_tokens": ar.get("n_output_tokens", 0),
                "cost_usd": ar.get("cost_usd", 0.0),
                "wall_clock_seconds": tel.get("wall_clock_seconds"),
                "audit_verdict": (tel.get("audit_verdict") or {}).get("verdict"),
                "remediation_triggered": tel.get("remediation_triggered"),
                "mistake_lessons_written": ((tel.get("components") or {}).get("mistake_lessons") or {}).get("mistake_lessons_written", 0),
                "active_components": active_comps,
                "active_component_count": len(active_comps),
                "exception": (r.get("exception_info") or {}).get("exception_type"),
            }
        )
    passed = sum(1 for t in trials if t["passed"])
    total = len(trials)
    return {
        "job_dir": str(job_dir),
        "total_trials": total,
        "passed": passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "total_cost_usd": round(sum(float(t.get("cost_usd") or 0.0) for t in trials), 6),
        "trials": trials,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Harbor Terminal-Bench 4.1 with Watchman + isolated inmem")
    parser.add_argument("--arm", choices=list(ARM_IMPORT_PATHS.keys()), default="E")
    parser.add_argument("--model", default="gemini-4-neon-xhigh")
    parser.add_argument("--tasks", nargs="+", default=None, help="Task names to run (omit when using --all-tasks)")
    parser.add_argument("--all-tasks", action="store_true", help="Discover and run all 66 tasks in the local TB 4.1 dataset (filtered by --suite)")
    parser.add_argument("--resume", action="store_true", help="Skip tasks that already have a completed exception-free result.json in --job-name")
    parser.add_argument("--suite", choices=["all", "cpu-only", "gpu-required"], default="all", help="Filter tasks by compute tier (W17)")
    parser.add_argument("--embed-mode", choices=["none", "local"], default="none", help="Inmem embedder mode: none (<100MB lean) or local (W8)")
    parser.add_argument("--auditor-model", default="", help="Optional explicit auditor model (supports same-vendor tiered or cross-family, W2)")
    parser.add_argument("--escalation-model", default="", help="Optional explicit Phase 3 remediation escalation model (same-vendor tiered or cross-family)")
    parser.add_argument("--pairing-policy", choices=["same_vendor_tiered", "cross_family", "follow_active"], default="same_vendor_tiered")
    parser.add_argument("--job-name", required=True)
    parser.add_argument("--jobs-dir", default=str(ROOT / ".tmp-bench" / "harbor-jobs"))
    parser.add_argument("--n-concurrent", type=int, default=1)
    parser.add_argument("--timeout-sec", type=int, default=3600)
    parser.add_argument("--timeout-multiplier", type=float, default=2.0, help="Harbor outer --agent-timeout-multiplier so active heartbeat extensions never get cut short")
    parser.add_argument("--inmem-bin", default=str(DEFAULT_INMEM_BIN))
    parser.add_argument("--use-registry-dataset", action="store_true", help="Use -d terminal-bench/terminal-bench@4.1.0 instead of local downloaded path")
    parser.add_argument("--smoke-inmem-only", action="store_true", help="Only verify isolated inmem port binding and exit")
    args = parser.parse_args()

    needs_inmem = args.arm != "A" or args.smoke_inmem_only
    proc: subprocess.Popen[str] | None = None
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None
    inmem_url = ""

    try:
        if needs_inmem:
            port = _find_free_port(19180)
            proc, tmp_dir, inmem_url, health = _start_isolated_inmem(Path(args.inmem_bin), port, embed_mode=args.embed_mode)
            print(f"[inmem] Isolated lean inmem healthy at {inmem_url} (embed_mode={args.embed_mode}, version={health.get('version')}, pid={proc.pid})")
            if args.smoke_inmem_only:
                return 0

        harbor_bin = shutil.which("harbor") or str(Path.home() / "AppData" / "Roaming" / "uv" / "tools" / "harbor" / "Scripts" / "harbor.exe")
        jobs_dir = Path(args.jobs_dir)
        jobs_dir.mkdir(parents=True, exist_ok=True)

        cmd = [
            harbor_bin,
            "run",
        ]
        if args.use_registry_dataset or not DEFAULT_DATASET_PATH.exists():
            cmd.extend(["-d", "terminal-bench/terminal-bench@4.1.0"])
        else:
            cmd.extend(["-p", str(DEFAULT_DATASET_PATH)])

        if not args.tasks and not args.all_tasks:
            parser.error("provide either --tasks <name...> or --all-tasks")

        selected_tasks = _discover_tasks(DEFAULT_DATASET_PATH, args.tasks if not args.all_tasks else None, args.suite)
        if args.resume:
            already_done = _completed_tasks_in_job(jobs_dir / args.job_name)
            if already_done:
                before = len(selected_tasks)
                selected_tasks = [t for t in selected_tasks if t not in already_done]
                print(f"[harbor] --resume skipped {before - len(selected_tasks)} completed task(s); {len(selected_tasks)} remaining")
        if not selected_tasks:
            print(f"[harbor] No tasks remaining for suite={args.suite!r}")
            return 0
        for task in selected_tasks:
            cmd.extend(["-i", task])

        cmd.extend(
            [
                "--agent-import-path",
                ARM_IMPORT_PATHS[args.arm],
                "-m",
                args.model,
                "--agent-kwarg",
                f"task_timeout_sec={args.timeout_sec}",
                "--agent-timeout-multiplier",
                str(args.timeout_multiplier),
                "-n",
                str(args.n_concurrent),
                "-o",
                str(jobs_dir),
                "--job-name",
                args.job_name,
            ]
        )
        if args.arm != "A":
            cmd.extend(["--agent-kwarg", f"pairing_policy={args.pairing_policy}"])
            if args.auditor_model:
                cmd.extend(["--agent-kwarg", f"auditor_model={args.auditor_model}"])
            if args.escalation_model:
                cmd.extend(["--agent-kwarg", f"escalation_model={args.escalation_model}"])

        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        if inmem_url:
            env["INMEM_URL"] = inmem_url
        env["WATCHMAN_INMEM_BIN"] = str(Path(args.inmem_bin).resolve())
        env["INCORD_OWNER_APPROVAL"] = "off"
        env["WATCHMAN_HARBOR_TRIAL_ROOT"] = str(Path.home() / "watchman-harbor-trials")

        print(f"[harbor] Running: {' '.join(cmd)}")
        rc = subprocess.call(cmd, cwd=str(ROOT), env=env)
        job_dir = jobs_dir / args.job_name
        if job_dir.exists():
            summary = _summarize_job(job_dir)
            summary["arm"] = args.arm
            summary["model"] = args.model
            summary["harbor_rc"] = rc
            (job_dir / "terminal_bench_4_1_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            print("\n=== TERMINAL-BENCH 4.1 JOB SUMMARY ===")
            print(json.dumps(summary, indent=2))
        return rc
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except Exception:
                proc.kill()
        if tmp_dir is not None:
            tmp_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
