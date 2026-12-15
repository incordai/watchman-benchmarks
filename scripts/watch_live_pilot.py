"""Live Watchman + Insi + AI telemetry dashboard for visible Terminal-Bench video recordings.

Reads ONLY `/logs/agent/` (read-only) and host Harbor `jobs/<job>/` results while `harbor run`
executes. Renders a split-screen terminal UI:
  - TOP: Live task terminal & AI / Insi / Auditor activity log (auto-sized to terminal)
  - BOTTOM (pinned): Overall task completion progress bar, live PASS/FAIL/QUEUED score, and
    per-task status + Gantt timeline
  - END OF RUN: Permanent visual completion table & Gantt timeline summary for video outro

Also writes every plain-text event line to the timestamped `.log` file.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Any

import yaml

try:
    from rich.console import Console, Group
    from rich.layout import Layout
    from rich.live import Live
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text

    HAS_RICH = True
except Exception:
    HAS_RICH = False

# ANSI colors (fallback when Rich/TTY is unavailable)
RESET = "\x1b[0m"
DIM = "\x1b[90m"
CYAN = "\x1b[96m"
GREEN = "\x1b[92m"
YELLOW = "\x1b[93m"
RED = "\x1b[91m"
MAGENTA = "\x1b[95m"
BLUE = "\x1b[94m"
BOLD = "\x1b[1m"


# Clay-orange Watchman logo banner (#D97757)
CLAY_ORANGE = "#d97757"
WATCHMAN_BANNER_LINES: tuple[str, ...] = (
    "██╗    ██╗ █████╗ ████████╗ ██████╗██╗  ██╗███╗   ███╗ █████╗ ███╗   ██╗",
    "██║    ██║██╔══██╗╚══██╔══╝██╔════╝██║  ██║████╗ ████║██╔══██╗████╗  ██║",
    "██║ █╗ ██║███████║   ██║   ██║     ███████║██╔████╔██║███████║██╔██╗ ██║",
    "██║███╗██║██╔══██║   ██║   ██║     ██╔══██║██║╚██╔╝██║██╔══██║██║╚██╗██║",
    "╚███╔███╔╝██║  ██║   ██║   ╚██████╗██║  ██║██║ ╚═╝ ██║██║  ██║██║ ╚████║",
    " ╚══╝╚══╝ ╚═╝  ╚═╝   ╚═╝    ╚═════╝╚═╝  ╚═╝╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═══╝",
)


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _fmt_dur(seconds: float | None) -> str:
    if seconds is None or seconds < 0:
        return "-"
    secs = int(seconds)
    h, rem = divmod(secs, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _short_task_name(name: str) -> str:
    return name.split("/", 1)[-1].strip()


def _load_config_meta(config_path: str | None) -> tuple[list[str], str, str]:
    tasks: list[str] = []
    coder = "google/gemini-4-hydrogen"
    auditor = "google/gemini-4-carbon"
    if not config_path:
        return tasks, coder, auditor
    p = Path(config_path)
    if not p.is_file():
        return tasks, coder, auditor
    try:
        cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        for ds in cfg.get("datasets") or []:
            if isinstance(ds, dict):
                for tn in ds.get("task_names") or []:
                    s = _short_task_name(str(tn))
                    if s and s not in tasks:
                        tasks.append(s)
        agents = cfg.get("agents") or []
        if agents and isinstance(agents[0], dict):
            coder = str(agents[0].get("model_name") or coder)
            kw = agents[0].get("kwargs") or {}
            if isinstance(kw, dict) and kw.get("auditor_model"):
                auditor = str(kw["auditor_model"])
    except Exception:
        pass
    return tasks, coder, auditor


@dataclass
class TaskState:
    name: str
    status: str = "QUEUED"  # QUEUED | RUNNING | PASS | FAIL
    phase: str = "Waiting"
    insi: str = "-"  # - | PASS | FAIL (N)
    auditor: str = "-"
    started_at: float | None = None
    finished_at: float | None = None
    reward: float | None = None
    cost_usd: float | None = None
    atif_kb: str = "-"
    tool_calls: int = 0
    last_action: str = ""

    def elapsed(self, now: float) -> float | None:
        if self.started_at is None:
            return None
        end = self.finished_at if self.finished_at is not None else now
        return max(0.0, end - self.started_at)


class LiveDashboard:
    """Maintains both the permanent plain-text log file and the split-screen Rich live view."""

    def __init__(
        self,
        log_file: Path,
        job_name: str,
        job_dir: Path,
        planned_tasks: list[str],
        expected_tasks: int,
        coder_model: str,
        auditor_model: str,
        use_rich: bool,
    ) -> None:
        self.log_file = log_file
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self._fh = log_file.open("a", encoding="utf-8", buffering=1)

        self.job_name = job_name
        self.job_dir = job_dir
        self.coder_model = coder_model
        self.auditor_model = auditor_model
        self.started_at = time.time()
        self.events: deque[tuple[str, str, str, str]] = deque(maxlen=400)  # (ts, tag, style, msg)
        self.tasks: dict[str, TaskState] = {}
        self.task_order: list[str] = []
        for t in planned_tasks:
            short = _short_task_name(t)
            if short and short not in self.tasks:
                self.tasks[short] = TaskState(name=short)
                self.task_order.append(short)
        self.expected_tasks = max(expected_tasks, len(self.task_order), 1)
        self.active_task: str | None = None

        self.use_rich = bool(use_rich and HAS_RICH and sys.stdout.isatty())
        self.console = Console() if HAS_RICH else None
        self._live: Live | None = None

    def start(self) -> None:
        if self.use_rich and self.console is not None:
            self._live = Live(
                self.render(),
                console=self.console,
                refresh_per_second=4,
                screen=True,
                transient=False,
            )
            self._live.start()

    def stop(self) -> None:
        if self._live is not None:
            try:
                self._live.update(self.render(), refresh=True)
                self._live.stop()
            except Exception:
                pass
            self._live = None

    def close(self) -> None:
        self.stop()
        try:
            self._fh.close()
        except Exception:
            pass

    def ensure_task(self, name: str) -> TaskState:
        short = _short_task_name(name)
        if short not in self.tasks:
            self.tasks[short] = TaskState(name=short)
            self.task_order.append(short)
            if len(self.task_order) > self.expected_tasks:
                self.expected_tasks = len(self.task_order)
        return self.tasks[short]

    def mark_task_running(self, name: str, phase: str = "Container setup") -> TaskState:
        ts = self.ensure_task(name)
        now = time.time()
        if ts.started_at is None:
            ts.started_at = now
        if ts.status == "QUEUED":
            ts.status = "RUNNING"
        ts.phase = phase
        self.active_task = ts.name
        self.refresh()
        return ts

    def update_active_phase(self, phase: str, last_action: str = "") -> None:
        if self.active_task and self.active_task in self.tasks:
            t = self.tasks[self.active_task]
            if t.status == "RUNNING":
                t.phase = phase
                if last_action:
                    t.last_action = last_action
        self.refresh()

    def note_tool_call(self, summary: str) -> None:
        if self.active_task and self.active_task in self.tasks:
            t = self.tasks[self.active_task]
            t.tool_calls += 1
            t.last_action = summary[:70]

    def note_insi(self, passed: bool, findings_count: int) -> None:
        if self.active_task and self.active_task in self.tasks:
            t = self.tasks[self.active_task]
            t.insi = "PASS" if passed else f"FAIL ({findings_count})"

    def note_auditor(self, verdict: str) -> None:
        if self.active_task and self.active_task in self.tasks:
            self.tasks[self.active_task].auditor = verdict

    def mark_task_done(
        self,
        name: str,
        passed: bool,
        reward: Any,
        cost_usd: float | None,
        atif_kb: str,
    ) -> None:
        ts = self.ensure_task(name)
        now = time.time()
        if ts.started_at is None:
            ts.started_at = now
        ts.finished_at = now
        ts.status = "PASS" if passed else "FAIL"
        ts.phase = "Verified PASS" if passed else "Verified FAIL"
        ts.reward = float(reward) if isinstance(reward, (int, float)) else (1.0 if passed else 0.0)
        ts.cost_usd = cost_usd
        ts.atif_kb = atif_kb
        if self.active_task == ts.name:
            self.active_task = None
        self.refresh()

    def _counts(self) -> tuple[int, int, int, int, int]:
        passed = sum(1 for t in self.tasks.values() if t.status == "PASS")
        failed = sum(1 for t in self.tasks.values() if t.status == "FAIL")
        running = sum(1 for t in self.tasks.values() if t.status == "RUNNING")
        done = passed + failed
        total = max(self.expected_tasks, len(self.task_order), done + running, 1)
        queued = max(0, total - done - running)
        return passed, failed, running, queued, total

    def emit(self, tag: str, rich_style: str, ansi_color: str, msg: str) -> None:
        now = _ts()
        plain = f"[{now}] [{tag:<10}] {msg}"
        self._fh.write(plain + "\n")
        self._fh.flush()
        self.events.append((now, tag, rich_style, msg))

        if self.use_rich:
            self.refresh()
        else:
            colored = f"{DIM}[{now}]{RESET} {ansi_color}{BOLD}[{tag:<10}]{RESET} {msg}"
            try:
                print(colored, flush=True)
            except UnicodeEncodeError:
                print(plain.encode("ascii", "replace").decode("ascii"), flush=True)

    def refresh(self) -> None:
        if self._live is not None:
            try:
                self._live.update(self.render(), refresh=False)
            except Exception:
                pass

    def _render_timeline_bar(self, t: TaskState, now: float, width: int = 20) -> Text:
        total_span = max(1.0, now - self.started_at)
        if t.started_at is None:
            return Text("." * width, style="grey37")
        rel_start = max(0.0, t.started_at - self.started_at)
        rel_end = max(rel_start, (t.finished_at or now) - self.started_at)
        s_idx = min(width - 1, int((rel_start / total_span) * width))
        e_idx = min(width, max(s_idx + 1, int((rel_end / total_span) * width)))

        bar = Text()
        if s_idx > 0:
            bar.append("." * s_idx, style="grey37")
        span_len = max(1, e_idx - s_idx)
        if t.status == "PASS":
            bar.append("#" * span_len, style="bold green")
        elif t.status == "FAIL":
            bar.append("X" * span_len, style="bold red")
        else:
            if span_len > 1:
                bar.append("=" * (span_len - 1) + ">", style="bold yellow")
            else:
                bar.append(">", style="bold yellow")
        if e_idx < width:
            bar.append("." * (width - e_idx), style="grey37")
        return bar

    def _build_timeline_table(self, now: float, max_rows: int | None = None) -> Table:
        tbl = Table(expand=True, box=None, pad_edge=False, show_header=True, header_style="bold cyan")
        tbl.add_column("#", width=2, justify="right")
        tbl.add_column("Task", min_width=22, ratio=3, no_wrap=True, overflow="ellipsis")
        tbl.add_column("Status", width=10, no_wrap=True)
        tbl.add_column("Phase / Live Step", min_width=18, ratio=3, no_wrap=True, overflow="ellipsis")
        tbl.add_column("Insi", width=7, no_wrap=True)
        tbl.add_column("Tools", width=5, justify="right")
        tbl.add_column("Time", width=6, justify="right")
        tbl.add_column("Timeline", width=17, no_wrap=True)

        ordered = [self.tasks[k] for k in self.task_order]
        if max_rows is not None and len(ordered) > max_rows:
            # Show active + most recently finished + upcoming queued within max_rows
            active = [t for t in ordered if t.status == "RUNNING"]
            done = [t for t in ordered if t.status in ("PASS", "FAIL")]
            queued = [t for t in ordered if t.status == "QUEUED"]
            keep: list[TaskState] = []
            keep.extend(done[-max(1, max_rows - len(active) - 2) :])
            keep.extend(active)
            rem = max(0, max_rows - len(keep))
            keep.extend(queued[:rem])
            visible = keep[:max_rows]
        else:
            visible = ordered

        idx_map = {name: i + 1 for i, name in enumerate(self.task_order)}
        for t in visible:
            idx = idx_map.get(t.name, 0)
            if t.status == "PASS":
                st = Text("PASS (1.0)", style="bold green")
            elif t.status == "FAIL":
                st = Text("FAIL (0.0)", style="bold red")
            elif t.status == "RUNNING":
                st = Text("RUNNING", style="bold yellow")
            else:
                st = Text("QUEUED", style="dim")

            if t.insi == "PASS":
                insi_t = Text("PASS", style="green")
            elif t.insi.startswith("FAIL"):
                insi_t = Text(t.insi, style="red")
            else:
                insi_t = Text(t.insi, style="dim")

            step_txt = t.phase
            if t.status == "RUNNING" and t.last_action:
                step_txt = f"{t.phase} | {t.last_action}"
            elif t.status in ("PASS", "FAIL") and t.cost_usd is not None:
                step_txt = f"{t.phase} | ${t.cost_usd:.3f} | ATIF {t.atif_kb}"

            tbl.add_row(
                str(idx),
                Text(t.name, style="bold white" if t.status == "RUNNING" else ""),
                st,
                Text(step_txt, style="white" if t.status == "RUNNING" else "dim"),
                insi_t,
                str(t.tool_calls) if t.tool_calls else "-",
                _fmt_dur(t.elapsed(now)),
                self._render_timeline_bar(t, now, width=16),
            )
        return tbl

    def _build_progress_line(self, now: float) -> Text:
        passed, failed, running, queued, total = self._counts()
        done = passed + failed
        pct = (done / total) * 100.0 if total else 0.0
        pass_rate = (passed / done) * 100.0 if done else 0.0
        bar_w = 24
        filled = int(round((done / total) * bar_w)) if total else 0
        bar_str = ("#" * filled) + ("-" * (bar_w - filled))

        line = Text()
        line.append("Progress ", style="bold white")
        line.append(f"[{bar_str}] ", style="bold cyan")
        line.append(f"{done}/{total} ({pct:.0f}%)", style="bold white")
        line.append("   |   ", style="dim")
        line.append(f"PASS: {passed}", style="bold green")
        line.append("  ", style="dim")
        line.append(f"FAIL: {failed}", style="bold red" if failed else "dim")
        line.append("  ", style="dim")
        line.append(f"RUNNING: {running}", style="bold yellow" if running else "dim")
        line.append("  ", style="dim")
        line.append(f"QUEUED: {queued}", style="dim")
        if done > 0:
            line.append("   |   ", style="dim")
            line.append(f"SCORE: {passed}/{done} ({pass_rate:.1f}%)", style="bold green" if failed == 0 else "bold yellow")
        line.append("   |   ", style="dim")
        line.append(f"Elapsed: {_fmt_dur(now - self.started_at)}", style="cyan")
        return line

    def render(self) -> Layout:
        now = time.time()
        term = shutil.get_terminal_size((120, 36))
        height = max(20, term.lines)

        # Header (9 lines with clay-orange WATCHMAN ASCII banner on tall windows, else compact 3 lines)
        # + Bottom timeline panel (min 8, max 13 lines) + Top live log gets the rest
        show_banner = height >= 28 and term.columns >= 84
        header_size = 9 if show_banner else 3
        visible_tasks = min(len(self.task_order), 7) if self.task_order else 2
        bottom_size = max(8, min(14, visible_tasks + 6))
        log_lines_budget = max(6, height - header_size - bottom_size - 2)

        # 1. Header bar (clay-orange WATCHMAN ASCII logo + live job/model metadata)
        hdr = Text()
        if show_banner:
            for line in WATCHMAN_BANNER_LINES:
                hdr.append(line + "\n", style=f"bold {CLAY_ORANGE}")
        hdr.append(" WATCHMAN v1.0.9 ", style=f"bold black on {CLAY_ORANGE}")
        hdr.append(" TERMINAL-BENCH 4.1 LIVE PILOT  ", style=f"bold {CLAY_ORANGE}")
        hdr.append(f"Job: {self.job_name}  ", style="white")
        hdr.append(f"Coder: {self.coder_model.split('/')[-1]}  ", style="dim")
        hdr.append(f"Auditor: {self.auditor_model.split('/')[-1]}", style="dim")
        header_panel = Panel(hdr, border_style=CLAY_ORANGE, padding=(0, 1))

        # 2. Top scrolling live terminal / AI / Insi activity log
        log_text = Text()
        recent = list(self.events)[-log_lines_budget:]
        if not recent:
            log_text.append("Waiting for Harbor container & Watchman/Insi telemetry stream...", style="dim")
        else:
            for idx, (ets, tag, style, msg) in enumerate(recent):
                if idx > 0:
                    log_text.append("\n")
                log_text.append(f"[{ets}] ", style="dim")
                log_text.append(f"[{tag:<10}] ", style=f"bold {style}")
                log_text.append(msg, style="white" if style != "dim" else "grey70")

        log_title = (
            f"Live Terminal & AI / Insi Activity — {self.active_task}"
            if self.active_task
            else "Live Terminal & AI / Insi Activity"
        )
        log_panel = Panel(log_text, title=log_title, title_align="left", border_style="bright_blue", padding=(0, 1))

        # 3. Pinned bottom panel: Task completion bar + live timeline
        bottom_group = Group(
            self._build_progress_line(now),
            Text(""),
            self._build_timeline_table(now, max_rows=visible_tasks),
        )
        bottom_panel = Panel(
            bottom_group,
            title="Task Completion & Live Timeline",
            title_align="left",
            border_style="green",
            padding=(0, 1),
        )

        layout = Layout()
        layout.split_column(
            Layout(header_panel, name="header", size=header_size),
            Layout(log_panel, name="logs", ratio=1),
            Layout(bottom_panel, name="timeline", size=bottom_size),
        )
        return layout

    def print_final_summary(self, exit_rc: int) -> None:
        now = time.time()
        passed, failed, _, _, total = self._counts()
        done = passed + failed
        pct = (passed / done * 100.0) if done else 0.0
        total_cost = sum(t.cost_usd or 0.0 for t in self.tasks.values())

        summary_line = (
            f"PILOT COMPLETE — SCORE: {passed}/{done} ({pct:.1f}%) | "
            f"Elapsed: {_fmt_dur(now - self.started_at)} | Cost: ${total_cost:.3f} | "
            f"Exit: {exit_rc} | Job: {self.job_dir}"
        )
        self._fh.write(f"[{_ts()}] [SUMMARY   ] {summary_line}\n")
        self._fh.flush()

        if HAS_RICH and self.console is not None:
            self.console.print()
            banner_style = "bold green" if done > 0 and failed == 0 else ("bold yellow" if passed > 0 else "bold red")
            header = Text()
            header.append("FINAL BENCHMARK RESULT: ", style="bold white")
            header.append(f"{passed}/{done} PASSED ({pct:.1f}%)", style=banner_style)
            header.append(f"   |   Total Tasks: {total}   |   Elapsed: {_fmt_dur(now - self.started_at)}", style="cyan")
            header.append(f"   |   Cost: ${total_cost:.3f}   |   Exit: {exit_rc}", style="dim")

            body = Group(
                header,
                Text(""),
                self._build_timeline_table(now, max_rows=None),
                Text(""),
                Text(f"Job Dir : {self.job_dir}", style="dim"),
                Text(f"Live Log: {self.log_file}", style="dim"),
            )
            self.console.print(
                Panel(
                    body,
                    title="Watchman Terminal-Bench 4.1 — Task Completion & Timeline Summary",
                    title_align="left",
                    border_style="green" if failed == 0 and done > 0 else "cyan",
                    padding=(1, 2),
                )
            )
        else:
            print(f"\n=== {summary_line} ===")
            for idx, name in enumerate(self.task_order, start=1):
                t = self.tasks[name]
                print(
                    f"  {idx:>2}. {t.name:<30} {t.status:<7} in={t.insi:<8} "
                    f"tools={t.tool_calls:<3} dur={_fmt_dur(t.elapsed(now))}"
                )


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
        return "Phase 1C (Security Fix)"
    if "phase1b" in filename:
        return "Phase 1B (Test Fix)"
    if "phase1" in filename:
        return "Phase 1 (Coder — Hydrogen)"
    if "phase2" in filename:
        return "Phase 2 (Auditor — Carbon)"
    if "phase3b" in filename:
        return "Phase 3B (Regression Fix)"
    if "phase3" in filename:
        return "Phase 3 (Remediation)"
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
    dash: LiveDashboard,
    fname: str,
    new_text: str,
    seen_steps: set[str],
    think_buf: dict[str, str],
) -> None:
    is_auditor = "phase2" in fname
    ai_tag = "AUDITOR" if is_auditor else "AI"
    ai_style = "magenta" if is_auditor else "cyan"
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
                        dash.emit(f"{ai_tag} THINK", "dim", DIM, thought)
                        think_buf[fname] = ""
                    tname = str(ti.get("name") or su.get("tool_name") or "tool")
                    summary = _format_tool_call(tname, ti.get("parameters"))
                    out_raw = str(ti.get("output") or "")
                    out_first = " ".join(out_raw.splitlines()[:2]).strip()[:120]
                    dash.note_tool_call(summary)
                    dash.emit(f"{ai_tag} TOOL", ai_style, ai_col, summary)
                    if out_first:
                        dash.emit("TOOL OUT", "dim", DIM, out_first)
            elif su.get("state") == "DONE" and su.get("text_delta"):
                txt = " ".join(str(su.get("text_delta")).split())[:160]
                if txt:
                    dash.emit(f"{ai_tag} MSG", ai_style, ai_col, txt)

        elif etype == "result":
            res = ev.get("result") or {}
            resp = " ".join(str(res.get("response") or "").split())[:200]
            usage = res.get("usage") or {}
            in_t = usage.get("input_tokens", 0)
            out_t = usage.get("output_tokens", 0)
            cache_t = usage.get("cache_read_tokens", 0)
            dash.emit(
                f"{ai_tag} DONE",
                "magenta" if is_auditor else "green",
                MAGENTA if is_auditor else GREEN,
                f"tokens(in={in_t:,}, cache={cache_t:,}, out={out_t:,}) | {resp}",
            )


def _check_completed_trials(
    dash: LiveDashboard,
    job_dir: Path,
    reported_trials: set[str],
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
        tname = _short_task_name(str(d.get("task_name") or key.split("__", 1)[0]))
        rew = ((vr or {}).get("rewards") or {}).get("reward")
        ok = isinstance(rew, (int, float)) and float(rew) > 0.0
        ar = d.get("agent_result") or {}
        cost = ar.get("cost_usd")
        cost_val = float(cost) if isinstance(cost, (int, float)) else None
        cost_s = f"${cost_val:.3f}" if cost_val is not None else "-"
        traj = rp.parent / "agent" / "trajectory.json"
        traj_kb = f"{traj.stat().st_size/1024:.1f}KB" if traj.is_file() else "missing"

        dash.mark_task_done(tname, ok, rew, cost_val, traj_kb)
        passed, failed, _, _, _ = dash._counts()
        done = passed + failed
        verdict = f"PASS (reward={rew})" if ok else f"FAIL (reward={rew})"
        dash.emit(
            "VERIFIER",
            "green" if ok else "red",
            GREEN if ok else RED,
            f"{verdict} | {tname} | cost={cost_s} | ATIF={traj_kb} | SCORE: {passed}/{done}",
        )
        vout = rp.parent / "verifier" / "test-stdout.txt"
        if not ok and vout.is_file():
            tail = [ln.strip() for ln in vout.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()][-3:]
            for ln in tail:
                dash.emit("VERIFY LOG", "yellow", YELLOW, ln[:180])


def main() -> int:
    ap = argparse.ArgumentParser(description="Run Harbor pilot with live split-screen Watchman/Insi/AI dashboard.")
    ap.add_argument("--config", help="Harbor YAML config path (omit with --attach-job).")
    ap.add_argument("--job-name", help="Unique Harbor job name.")
    ap.add_argument("--jobs-dir", default="jobs", help="Harbor jobs directory.")
    ap.add_argument("--log-file", required=True, help="Output live log file path.")
    ap.add_argument("--attach-job", help="Attach read-only to an already-running Harbor job directory.")
    ap.add_argument("--expected-tasks", type=int, default=5, help="Total tasks expected in --attach-job mode.")
    ap.add_argument("--plain", action="store_true", help="Disable split-screen Rich UI and stream plain ANSI lines.")
    args = ap.parse_args()

    planned_tasks, coder_model, auditor_model = _load_config_meta(args.config)
    log_path = Path(args.log_file)

    proc: subprocess.Popen[str] | None = None
    if args.attach_job:
        job_dir = Path(args.attach_job)
        job_name = job_dir.name
    else:
        if not args.config or not args.job_name:
            raise SystemExit("--config and --job-name are required unless --attach-job is specified")
        job_name = args.job_name
        job_dir = Path(args.jobs_dir) / args.job_name

    dash = LiveDashboard(
        log_file=log_path,
        job_name=job_name,
        job_dir=job_dir,
        planned_tasks=planned_tasks,
        expected_tasks=args.expected_tasks,
        coder_model=coder_model,
        auditor_model=auditor_model,
        use_rich=not args.plain,
    )

    try:
        dash.start()
        if args.attach_job:
            dash.emit("WATCHMAN", "cyan", CYAN, f"Attached live dashboard to running job: {job_dir}")
        else:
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
            dash.emit("WATCHMAN", "cyan", CYAN, f"Starting Harbor pilot: {' '.join(cmd)}")
            dash.emit("WATCHMAN", "dim", DIM, f"Live log file: {log_path}")

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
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
        file_offsets: dict[str, int] = {}
        seen_json_snapshots: dict[str, str] = {}
        seen_steps: set[str] = set()
        think_buf: dict[str, str] = {}
        reported_trials: set[str] = set()

        while True:
            rc = proc.poll() if proc is not None else None

            # 1. Track active container & stream live `/logs/agent/watchman-*`
            found = _find_active_trial_container()
            if found:
                cid, cname = found
                if cid != active_cid:
                    active_cid = cid
                    file_offsets.clear()
                    seen_json_snapshots.clear()
                    seen_steps.clear()
                    think_buf.clear()
                    task_slug = _short_task_name(cname.split("__", 1)[0])
                    dash.mark_task_running(task_slug, "Setup (watchman/inmem/insi/agy)")
                    passed, failed, _, _, total = dash._counts()
                    dash.emit(
                        "TASK START",
                        "bright_blue",
                        BLUE,
                        f"Task {passed + failed + 1}/{total} -> {task_slug} (container {cid[:12]}) — booting Watchman + Insi",
                    )

                snap = _docker_read_agent_logs(cid)
                for fname, content in sorted(snap.items()):
                    if fname.endswith(".stream.jsonl"):
                        prev_len = file_offsets.get(fname, 0)
                        if prev_len == 0 and content:
                            plabel = _phase_label(fname)
                            dash.update_active_phase(plabel)
                            dash.emit("WATCHMAN", "yellow", YELLOW, f">>> {plabel}")
                        if len(content) > prev_len:
                            chunk = content[prev_len:]
                            file_offsets[fname] = len(content)
                            _process_stream_lines(dash, fname, chunk, seen_steps, think_buf)
                    elif fname.startswith("watchman-insi") and fname.endswith(".json"):
                        if seen_json_snapshots.get(fname) != content and content.strip():
                            seen_json_snapshots[fname] = content
                            try:
                                j = json.loads(content)
                                passed_i = bool(j.get("passed"))
                                notes = j.get("notes") or []
                                findings = j.get("findings") or []
                                stage = fname.replace("watchman-", "").replace(".json", "")
                                dash.note_insi(passed_i, len(findings))
                                dash.update_active_phase(f"Insi check ({'PASS' if passed_i else 'FAIL'})")
                                dash.emit(
                                    "INSI",
                                    "green" if passed_i else "red",
                                    GREEN if passed_i else RED,
                                    f"{stage}: passed={passed_i} | notes={notes} | findings={len(findings)}",
                                )
                                for fd in findings[:6]:
                                    dash.emit("INSI FIND", "red", RED, str(fd)[:200])
                            except Exception:
                                pass
                    elif fname.endswith(".heartbeat.json"):
                        if seen_json_snapshots.get(fname) != content and content.strip():
                            seen_json_snapshots[fname] = content
                            try:
                                h = json.loads(content)
                                dash.emit(
                                    "HEARTBEAT",
                                    "dim",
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
                                verdict_s = str(aud.get("verdict") or "-")
                                dash.note_auditor(verdict_s)
                                dash.update_active_phase("Running Harbor Verifier")
                                dash.emit(
                                    "WATCHMAN",
                                    "green",
                                    GREEN,
                                    f"watchman-run finished: inmem_healthy={inv.get('inmem_healthy')} "
                                    f"auditor={verdict_s} issues={len(aud.get('issues') or [])} "
                                    f"elapsed={int(wr.get('elapsed_ms', 0))//1000}s",
                                )
                                for iss in (aud.get("issues") or [])[:5]:
                                    dash.emit("AUDIT ISS", "yellow", YELLOW, str(iss)[:200])
                            except Exception:
                                pass

            # 2. Check completed Harbor trial result.json files
            _check_completed_trials(dash, job_dir, reported_trials)
            dash.refresh()

            if rc is not None:
                if proc is not None and proc.stdout:
                    rem = proc.stdout.read()
                    for ln in rem.splitlines():
                        s = ln.strip()
                        if s:
                            dash.emit("HARBOR", "dim", DIM, s[:200])
                _check_completed_trials(dash, job_dir, reported_trials)
                break
            passed, failed, _, _, _ = dash._counts()
            if proc is None and (passed + failed) >= dash.expected_tasks:
                break

            time.sleep(1.5)

        exit_rc = int(proc.returncode or 0) if proc is not None else 0
        dash.stop()
        dash.print_final_summary(exit_rc)
        return exit_rc
    finally:
        dash.close()


if __name__ == "__main__":
    raise SystemExit(main())
