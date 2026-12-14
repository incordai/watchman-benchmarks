"""Live Watchman + Insi + AI telemetry streamer for visible Terminal-Bench video recordings.

Reads ONLY `/logs/agent/` (read-only) and host Harbor `jobs/<job>/` results while `harbor run`
executes, streaming every phase transition, Insi deterministic finding, AI tool call, thinking
snippet, auditor verdict, and verifier reward to both the visible PowerShell console and a
timestamped log file.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# ANSI colors (enabled in Windows Terminal / PowerShell 5.1+)
RESET = "\x1b[0m"
DIM = "\x1b[90m"
CYAN = "\x1b[96m"
GREEN = "\x1b[92m"
YELLOW = "\x1b[93m"
RED = "\x1b[91m"
MAGENTA = "\x1b[95m"
BLUE = "\x1b[94m"
BOLD = "\x1b[1m"


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


class LiveLogger:
    def __init__(self, log_file: Path) -> None:
        self.log_file = log_file
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self._fh = log_file.open("a", encoding="utf-8", buffering=1)

    def emit(self, tag: str, color: str, msg: str) -> None:
        now = _ts()
        plain = f"[{now}] [{tag:<10}] {msg}"
        colored = f"{DIM}[{now}]{RESET} {color}{BOLD}[{tag:<10}]{RESET} {msg}"
        try:
            print(colored, flush=True)
        except UnicodeEncodeError:
            print(plain.encode("ascii", "replace").decode("ascii"), flush=True)
        self._fh.write(plain + "\n")
        self._fh.flush()

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass


def _find_active_trial_container() -> tuple[str, str] | None:
    try:
        p = subprocess.run(
            ["docker", "ps", "--format", "{{.ID}}\t{{.Names}}"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if p.returncode != 0:
            return None
        for line in p.stdout.splitlines():
            parts = line.strip().split("\t", 1)
            if len(parts) == 2 and "__env-main-1" in parts[1]:
                return parts[0], parts[1]
    except Exception:
        pass
    return None


def _docker_read_agent_logs(cid: str) -> dict[str, str]:
    """Strictly read-only snapshot of `/logs/agent/watchman-*` inside the active trial container."""
    py_snippet = (
        "import glob, json, os\n"
        "out = {}\n"
        "for p in sorted(glob.glob('/logs/agent/watchman-*')):\n"
        "  try:\n"
        "    if os.path.isfile(p):\n"
        "      out[os.path.basename(p)] = open(p, 'r', encoding='utf-8', errors='replace').read()\n"
        "  except Exception:\n"
        "    pass\n"
        "print(json.dumps(out))\n"
    )
    for py in ("python3", "python"):
        try:
            p = subprocess.run(
                ["docker", "exec", cid, py, "-c", py_snippet],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if p.returncode == 0 and p.stdout.strip().startswith("{"):
                return json.loads(p.stdout)
        except Exception:
            continue
    return {}


def _phase_label(filename: str) -> str:
    if "phase1c" in filename:
        return "PHASE 1C (Security Fix — Hydrogen)"
    if "phase1b" in filename:
        return "PHASE 1B (Test Fix — Hydrogen)"
    if "phase1" in filename:
        return "PHASE 1 (Coder Worker — Hydrogen high)"
    if "phase2" in filename:
        return "PHASE 2 (Cold Independent Auditor — Carbon high)"
    if "phase3b" in filename:
        return "PHASE 3B (Post-Insi Regression Fix — Hydrogen)"
    if "phase3" in filename:
        return "PHASE 3 (Surgical Remediation — Hydrogen high)"
    return filename


def _format_tool_call(tname: str, params: Any) -> str:
    if not isinstance(params, dict):
        return f"{tname}({str(params)[:100]})"
    if tname in ("run_command", "bash", "shell", "execute_command"):
        cmd = str(params.get("CommandLine") or params.get("command") or params.get("cmd") or "")
        cmd = " ".join(cmd.split())[:130]
        return f"{tname}: {cmd}"
    if tname in ("read_file", "write_file", "edit_file", "view_file"):
        path = params.get("Path") or params.get("path") or params.get("file_path") or ""
        return f"{tname}: {path}"
    short = ", ".join(f"{k}={str(v)[:40]}" for k, v in list(params.items())[:3])
    return f"{tname}({short})"


def _process_stream_lines(
    logger: LiveLogger,
    fname: str,
    new_text: str,
    seen_steps: set[str],
    think_buf: dict[str, str],
) -> None:
    is_auditor = "phase2" in fname
    ai_tag = "AUDITOR" if is_auditor else "AI"
    ai_col = MAGENTA if is_auditor else CYAN

    for raw in new_text.splitlines():
        line = raw.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue

        etype = ev.get("event")
        if etype == "step_update":
            su = ev.get("step_update") or {}
            if not isinstance(su, dict):
                continue
            s_idx = su.get("step_index")
            td = su.get("thinking_delta") or su.get("reasoning_delta") or ""
            if td:
                think_buf[fname] = (think_buf.get(fname, "") + str(td))[-240:]

            ti = su.get("tool_info")
            if isinstance(ti, dict) and su.get("state") == "DONE":
                key = f"{fname}:tool:{s_idx}:{ti.get('name')}"
                if key not in seen_steps:
                    seen_steps.add(key)
                    if think_buf.get(fname):
                        thought = " ".join(think_buf[fname].split())[:140]
                        logger.emit(f"{ai_tag} THINK", DIM, thought)
                        think_buf[fname] = ""
                    tname = str(ti.get("name") or su.get("tool_name") or "tool")
                    summary = _format_tool_call(tname, ti.get("parameters"))
                    out_raw = str(ti.get("output") or "")
                    out_first = " ".join(out_raw.splitlines()[:2]).strip()[:120]
                    logger.emit(f"{ai_tag} TOOL", ai_col, summary)
                    if out_first:
                        logger.emit("TOOL OUT", DIM, out_first)
            elif su.get("state") == "DONE" and su.get("text_delta"):
                txt = " ".join(str(su.get("text_delta")).split())[:160]
                if txt:
                    logger.emit(f"{ai_tag} MSG", ai_col, txt)

        elif etype == "result":
            res = ev.get("result") or {}
            resp = " ".join(str(res.get("response") or "").split())[:220]
            usage = res.get("usage") or {}
            in_t = usage.get("input_tokens", 0)
            out_t = usage.get("output_tokens", 0)
            cache_t = usage.get("cache_read_tokens", 0)
            logger.emit(
                f"{ai_tag} DONE",
                GREEN if not is_auditor else MAGENTA,
                f"tokens(in={in_t:,}, cache={cache_t:,}, out={out_t:,}) | {resp}",
            )


def _check_completed_trials(
    logger: LiveLogger,
    job_dir: Path,
    reported_trials: set[str],
    score: list[int],
) -> None:
    if not job_dir.is_dir():
        return
    for rp in sorted(job_dir.rglob("result.json")):
        if rp.parent == job_dir:
            continue
        key = rp.parent.name
        if key in reported_trials:
            continue
        try:
            d = json.loads(rp.read_text(encoding="utf-8"))
        except Exception:
            continue
        vr = d.get("verifier_result")
        exc = d.get("exception_info")
        if vr is None and exc is None:
            continue
        reported_trials.add(key)
        tname = str(d.get("task_name") or key)
        rew = ((vr or {}).get("rewards") or {}).get("reward")
        ok = isinstance(rew, (int, float)) and float(rew) > 0.0
        score[1] += 1
        if ok:
            score[0] += 1
        ar = d.get("agent_result") or {}
        cost = ar.get("cost_usd")
        cost_s = f"${cost:.3f}" if isinstance(cost, (int, float)) else "-"
        traj = rp.parent / "agent" / "trajectory.json"
        traj_kb = f"{traj.stat().st_size/1024:.1f}KB" if traj.is_file() else "missing"
        verdict = f"PASS (reward={rew})" if ok else f"FAIL (reward={rew})"
        color = GREEN if ok else RED
        logger.emit(
            "VERIFIER",
            color,
            f"{verdict} | {tname} | cost={cost_s} | ATIF={traj_kb} | RUNNING SCORE: {score[0]}/{score[1]}",
        )
        vout = rp.parent / "verifier" / "test-stdout.txt"
        if not ok and vout.is_file():
            tail = [ln.strip() for ln in vout.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()][-3:]
            for ln in tail:
                logger.emit("VERIFY LOG", YELLOW, ln[:180])


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Harbor pilot with live Watchman/Insi/AI console telemetry.")
    ap.add_argument("--config", help="Harbor YAML config path (omit with --attach-job).")
    ap.add_argument("--job-name", help="Unique Harbor job name.")
    ap.add_argument("--jobs-dir", default="jobs", help="Harbor jobs directory.")
    ap.add_argument("--log-file", required=True, help="Output live log file path.")
    ap.add_argument("--attach-job", help="Attach read-only to an already-running Harbor job directory.")
    ap.add_argument("--expected-tasks", type=int, default=5, help="Total tasks expected in --attach-job mode.")
    args = ap.parse_args()

    log_path = Path(args.log_file)
    logger = LiveLogger(log_path)

    proc: subprocess.Popen[str] | None = None
    if args.attach_job:
        job_dir = Path(args.attach_job)
        logger.emit("WATCHMAN", CYAN, f"Attached live telemetry monitor to running job: {job_dir}")
        logger.emit("WATCHMAN", CYAN, f"Live log file: {log_path}")
    else:
        if not args.config or not args.job_name:
            raise SystemExit("--config and --job-name are required unless --attach-job is specified")
        job_dir = Path(args.jobs_dir) / args.job_name
        cmd = [
            "harbor",
            "run",
            "-c",
            args.config,
            "--job-name",
            args.job_name,
            "--jobs-dir",
            args.jobs_dir,
        ]
        logger.emit("WATCHMAN", CYAN, f"Starting Harbor pilot: {' '.join(cmd)}")
        logger.emit("WATCHMAN", CYAN, f"Live log file: {log_path}")

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        # Run Harbor quietly to avoid Rich progress-bar clobbering the live event feed, while writing all artifacts identically.
        proc = subprocess.Popen(
            cmd + ["--quiet"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

    active_cid: str | None = None
    active_cname: str | None = None
    file_offsets: dict[str, int] = {}
    seen_json_snapshots: dict[str, str] = {}
    seen_steps: set[str] = set()
    think_buf: dict[str, str] = {}
    reported_trials: set[str] = set()
    score = [0, 0]  # [passed, completed]

    try:
        while True:
            rc = proc.poll() if proc is not None else None

            # 1. Track active container & stream live `/logs/agent/watchman-*`
            found = _find_active_trial_container()
            if found:
                cid, cname = found
                if cid != active_cid:
                    active_cid, active_cname = cid, cname
                    file_offsets.clear()
                    seen_json_snapshots.clear()
                    seen_steps.clear()
                    think_buf.clear()
                    task_slug = cname.split("__", 1)[0]
                    logger.emit(
                        "TASK START",
                        BLUE,
                        f"Task {score[1] + 1}/5 -> {task_slug} (container {cid[:12]}) — installing watchman/inmem/insi/agy",
                    )

                snap = _docker_read_agent_logs(cid)
                for fname, content in sorted(snap.items()):
                    if fname.endswith(".stream.jsonl"):
                        prev_len = file_offsets.get(fname, 0)
                        if prev_len == 0 and content:
                            logger.emit("WATCHMAN", YELLOW, f">>> {_phase_label(fname)}")
                        if len(content) > prev_len:
                            chunk = content[prev_len:]
                            file_offsets[fname] = len(content)
                            _process_stream_lines(logger, fname, chunk, seen_steps, think_buf)
                    elif fname.startswith("watchman-insi") and fname.endswith(".json"):
                        if seen_json_snapshots.get(fname) != content and content.strip():
                            seen_json_snapshots[fname] = content
                            try:
                                j = json.loads(content)
                                passed = j.get("passed")
                                notes = j.get("notes") or []
                                findings = j.get("findings") or []
                                stage = fname.replace("watchman-", "").replace(".json", "")
                                col = GREEN if passed else RED
                                logger.emit(
                                    "INSI",
                                    col,
                                    f"{stage}: passed={passed} | notes={notes} | findings={len(findings)}",
                                )
                                for fd in findings[:6]:
                                    logger.emit("INSI FIND", RED, str(fd)[:200])
                            except Exception:
                                pass
                    elif fname.endswith(".heartbeat.json"):
                        if seen_json_snapshots.get(fname) != content and content.strip():
                            seen_json_snapshots[fname] = content
                            try:
                                h = json.loads(content)
                                logger.emit(
                                    "HEARTBEAT",
                                    DIM,
                                    f"{fname}: model={h.get('model_used')} acct={h.get('account_used')} "
                                    f"rc={h.get('exit_code')} elapsed={int(h.get('elapsed_ms', 0))//1000}s "
                                    f"stalls={h.get('stalls', 0)} fallback={h.get('fallback_triggered')}",
                                )
                            except Exception:
                                pass
                    elif fname == "watchman-run.json":
                        if seen_json_snapshots.get(fname) != content and content.strip():
                            seen_json_snapshots[fname] = content
                            try:
                                wr = json.loads(content)
                                aud = wr.get("audit_verdict") or {}
                                inv = wr.get("inventory") or {}
                                logger.emit(
                                    "WATCHMAN",
                                    GREEN,
                                    f"watchman-run finished: inmem_healthy={inv.get('inmem_healthy')} "
                                    f"auditor={aud.get('verdict')} issues={len(aud.get('issues') or [])} "
                                    f"elapsed={int(wr.get('elapsed_ms', 0))//1000}s",
                                )
                                for iss in (aud.get("issues") or [])[:5]:
                                    logger.emit("AUDIT ISS", YELLOW, str(iss)[:200])
                            except Exception:
                                pass

            # 2. Check completed Harbor trial result.json files
            _check_completed_trials(logger, job_dir, reported_trials, score)

            if rc is not None:
                # Drain Harbor's final summary stdout
                if proc is not None and proc.stdout:
                    rem = proc.stdout.read()
                    for ln in rem.splitlines():
                        s = ln.strip()
                        if s:
                            logger.emit("HARBOR", DIM, s[:200])
                _check_completed_trials(logger, job_dir, reported_trials, score)
                break
            if proc is None and score[1] >= args.expected_tasks:
                break

            time.sleep(2.0)

        exit_rc = int(proc.returncode or 0) if proc is not None else 0
        logger.emit(
            "SUMMARY",
            GREEN if score[0] == score[1] and score[1] > 0 else CYAN,
            f"PILOT COMPLETE — SCORE: {score[0]}/{score[1]} (exit={exit_rc}) | job={job_dir}",
        )
        return exit_rc
    finally:
        logger.close()


if __name__ == "__main__":
    raise SystemExit(main())
