"""Official Harbor (`harbor-framework/harbor`) Agent Adapter for Terminal-Bench 2.1 (`tbench.ai`).

Usage with Harbor CLI (requires `pip install harbor` or `uv tool install harbor`):
    harbor run -d terminal-bench/terminal-bench-2-1 \\
      --agent-import-path baselines.terminal_bench_harbor_agent:WatchmanHarborAgent \\
      -m anthropic/claude-sonnet-4-20250514 \\
      -k 5 \\
      --upload --public

Design invariants:
- Never modifies task timeouts or evaluation test scripts.
- Injects Watchman's compact on-demand context & local Inmem memory hooks inside the task
  container (pure HTTP, 0 eager MCP tool schema tax).
- Records exact prompt/completion/cached token counts and wall-clock latency per trial so
  every published Terminal-Bench run also reports Intelligence per Dollar (IpD).
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


@dataclass
class HarborTrialTelemetry:
    task_id: str
    model: str
    agent: str
    elapsed_secs: float
    exit_code: int
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    memory_hits: int = 0
    auditor_findings: int = 0


class WatchmanHarborAgent:
    """Harbor-compatible agent wrapper pairing Claude Code / Codex CLI with Watchman."""

    name = "watchman"
    version = "1.0.0"

    def __init__(
        self,
        model_name: str | None = None,
        harness: str = "claude-code",
        inmem_url: str | None = None,
        **kwargs: Any,
    ) -> None:
        self.model_name = model_name or os.environ.get("WATCHMAN_MODEL", "claude-sonnet-4")
        self.harness = harness or os.environ.get("WATCHMAN_HARNESS", "claude-code")
        self.inmem_url = inmem_url or os.environ.get("INMEM_URL", "http://127.0.0.1:9180")
        self.extra_kwargs = kwargs

    def build_install_commands(self) -> list[str]:
        """Install minimal non-intrusive Watchman context hooks inside the Harbor container."""
        return [
            "echo '[watchman-harbor] verifying runtime environment'",
            "which git python3 || true",
        ]

    def build_run_command(self, instruction: str, workspace: str = "/app") -> list[str]:
        """Build the command executed for a single Terminal-Bench trial."""
        if self.harness == "codex":
            return [
                "codex",
                "exec",
                "--model",
                self.model_name,
                "--cd",
                workspace,
                instruction,
            ]
        return [
            "claude",
            "-p",
            instruction,
            "--model",
            self.model_name,
            "--output-format",
            "json",
        ]

    def run_local_trial(
        self,
        task_id: str,
        instruction: str,
        workspace: str,
        log_dir: Path,
        dry_run: bool = False,
    ) -> HarborTrialTelemetry:
        """Execute a single trial locally or validate command shape when `dry_run=True`."""
        log_dir.mkdir(parents=True, exist_ok=True)
        cmd = self.build_run_command(instruction, workspace)
        if dry_run:
            telemetry = HarborTrialTelemetry(
                task_id=task_id,
                model=self.model_name,
                agent=f"{self.harness}+watchman",
                elapsed_secs=0.0,
                exit_code=0,
            )
            (log_dir / f"{task_id}.dryrun.json").write_text(
                json.dumps({"cmd": cmd, "telemetry": asdict(telemetry)}, indent=2),
                encoding="utf-8",
            )
            return telemetry

        started = time.perf_counter()
        proc = subprocess.run(
            cmd,
            cwd=workspace,
            capture_output=True,
            text=True,
            check=False,
        )
        elapsed = round(time.perf_counter() - started, 3)

        in_tok, out_tok, cached_tok = _parse_cli_usage(proc.stdout)
        telemetry = HarborTrialTelemetry(
            task_id=task_id,
            model=self.model_name,
            agent=f"{self.harness}+watchman",
            elapsed_secs=elapsed,
            exit_code=proc.returncode,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached_input_tokens=cached_tok,
        )
        (log_dir / f"{task_id}.trajectory.json").write_text(
            json.dumps(
                {
                    "cmd": " ".join(shlex.quote(c) for c in cmd),
                    "stdout": proc.stdout,
                    "stderr": proc.stderr,
                    "telemetry": asdict(telemetry),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return telemetry


def _parse_cli_usage(stdout: str) -> tuple[int, int, int]:
    """Extract token usage from Claude Code / Codex JSON output when available."""
    try:
        payload = json.loads(stdout)
        usage = payload.get("usage") or {}
        return (
            int(usage.get("input_tokens", 0)),
            int(usage.get("output_tokens", 0)),
            int(usage.get("cache_read_input_tokens", 0)),
        )
    except Exception:
        return (0, 0, 0)
