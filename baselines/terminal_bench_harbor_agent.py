"""Official Harbor (`harbor-framework/harbor` >= 0.28) Agent Adapters for Watchman.

Includes:
- `WatchmanFullHarborAgent` (`v2.0.0`, default alias `WatchmanHarborAgent`):
  Full multi-phase Watchman orchestration inside Harbor's isolated Docker containers:
    1. Watchman Guard Helper (`/tmp/watchman-guard.sh`): intercepts unsafe shell patterns
       and returns structured safe, actionable alternatives (never silent failures).
    2. Phase 1 Primary Worker (with Insi adversarial edge-case testing discipline).
    3. Haru Progress & Budget Monitor: inspects Phase 1 step/exec count, context burn,
       and premature-surrender / incompleteness signals.
    4. Phase 2 Independent Requirements Auditor (fresh isolated Codex session, read-only
       verification against original task requirements + live local validation check).
    5. Phase 3 Anti-Premature-Completion Remediation & Manthan Escalation Gate:
       triggered ONLY when the Independent Auditor returns FAIL, local validation failed,
       or Phase 1 prematurely surrendered / thrashed. Runs in a fresh compacted session
       (eliminating O(N^2) context replay) with effort or model escalation.
    6. Complete Separated Telemetry (`watchman_telemetry.json` + Harbor `AgentContext`):
       separates cached input, uncached input, output, worker, auditor, and escalation
       tokens & LiteLLM USD costs — and sums ALL phases honestly into Harbor's `AgentContext`.

Strict Benchmark Integrity Invariants:
- Never hardcodes benchmark answers or task-specific hints.
- Never accesses hidden verifier files (Harbor does not mount `/tests` during agent run).
- Never leaks solutions into persistent cross-task memory (`persistent_inmem_cross_task=False`).
- Never hides auditor, orchestration, or escalation token/dollar costs.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# General, task-agnostic Watchman v2.0.0 protocols (zero benchmark hardcoding)
# ---------------------------------------------------------------------------

WATCHMAN_WORKER_PROMPT_PREFIX = (
    "[Watchman v2.1 Full Stack — Zero-MCP + Incode Map + Insi Verification + Haru Budget]\n"
    "1. Use the Incode Workspace Map below to go straight to relevant files — do NOT waste turns "
    "with redundant directory walks or dumping large logs.\n"
    "2. List every explicit requirement, CLI/file path contract, formula/invariant, and edge case "
    "before editing. Write a concise handoff summary to `/tmp/watchman-scratchpad.md` covering "
    "what you changed and which checks you verified.\n"
    "3. Do NOT surrender prematurely on coupled constraints (weight/fuel, scheduling, concurrency, "
    "numerical stability, or multi-stage algorithms): verify exact constraints with a solver/test.\n"
    "4. Run an adversarial Insi verification script in `/tmp/watchman_insi_test.*` testing boundary "
    "inputs, negative/error paths, schema fields, and invariants, then clean up `/tmp/watchman_insi_test.*`.\n"
    "5. Safe command guard available at `/tmp/watchman-guard.sh <cmd>`.\n\n"
    "=== INCODE WORKSPACE MAP (DETERMINISTIC PRE-INDEX) ===\n"
    "{workspace_map}\n\n"
    "=== TASK INSTRUCTION ===\n"
)

WATCHMAN_AUDITOR_PROMPT_TEMPLATE = (
    "[Watchman v2.1 Independent Requirements Auditor — Fast Time-Bounded Fresh Context]\n"
    "You are an INDEPENDENT auditor (fresh session). Be thorough AND fast (finish in <= 6 shell commands).\n\n"
    "Rules:\n"
    "1. Do NOT modify production deliverables (read-only audit + temporary `/tmp` probes only).\n"
    "2. Read `/tmp/watchman-scratchpad.md` (if present) and verify EVERY explicit requirement from "
    "the Original Task Instruction directly against the actual workspace files and outputs.\n"
    "3. Run the real build/test/CLI command AND at least 2 independent adversarial edge-case checks "
    "(output file existence/paths, schema/field names, boundary values, negative paths, mathematical/ordering invariants).\n"
    "4. If ANY requirement is unmet, any expected output file is missing, any local test fails, or "
    "the worker admitted incompleteness/infeasibility, you MUST return `verdict: FAIL`.\n"
    "5. End with a single fenced ```json block:\n"
    "```json\n"
    "{\n"
    '  "verdict": "PASS" or "FAIL",\n'
    '  "local_validation_passed": true or false,\n'
    '  "premature_completion": true or false,\n'
    '  "unmet_requirements": ["concrete gap 1", "..."],\n'
    '  "edge_cases_missing": ["missing edge case 1", "..."],\n'
    '  "recommended_strategy": "direct surgical fix plan"\n'
    "}\n"
    "```\n\n"
    "=== ORIGINAL TASK INSTRUCTION ===\n"
    "{instruction}\n\n"
    "=== WORKER PHASE-1 SUMMARY (CROSS-CHECK DIRECTLY) ===\n"
    "{worker_summary}\n"
)

WATCHMAN_REMEDIATION_PROMPT_TEMPLATE = (
    "[Watchman v2.1 Manthan Escalation & Remediation — Fresh Compacted Context]\n"
    "An independent audit BLOCKED completion. You have escalated model/reasoning capacity and a "
    "strict remaining wall-clock budget (~{remaining_sec}s): be surgical, skip redundant exploration, "
    "fix EVERY gap below, and re-verify cleanly.\n\n"
    "Audit / Haru Findings:\n"
    "- Premature surrender / incomplete detected: {premature_surrender}\n"
    "- Phase 1 thrashing detected: {thrashing_detected}\n"
    "- Local validation passed: {local_validation_passed}\n"
    "- Unmet requirements:\n{unmet_block}\n"
    "- Missing edge cases:\n{edge_cases_block}\n"
    "- Recommended strategy:\n{recommended_strategy}\n\n"
    "=== INCODE WORKSPACE MAP ===\n"
    "{workspace_map}\n\n"
    "=== EPHEMERAL SCRATCHPAD (/tmp/watchman-scratchpad.md) ===\n"
    "{scratchpad}\n\n"
    "=== ORIGINAL TASK INSTRUCTION ===\n"
    "{instruction}\n"
)

# Zero-LLM deterministic Incode workspace & symbol pre-indexer executed inside container before Turn 1
INCODE_PREINDEX_CMD = r"""python3 - <<'PY' 2>/dev/null || find /app -maxdepth 3 -not -path '*/.*' -not -path '*/node_modules*' -not -path '*/target*' 2>/dev/null | head -n 60
import os, re, ast
from pathlib import Path

root = Path("/app")
if not root.exists():
    root = Path.cwd()
skip = {".git", "node_modules", "target", "__pycache__", ".venv", "venv", "dist", "build", ".next"}
files = []
for dp, dns, fns in os.walk(root):
    dns[:] = sorted(d for d in dns if d not in skip and not d.startswith("."))
    for fn in sorted(fns):
        if fn.startswith("."):
            continue
        p = Path(dp) / fn
        rel = p.relative_to(root).as_posix()
        try:
            sz = p.stat().st_size
        except OSError:
            sz = 0
        files.append((rel, p, sz))

print(f"Root: {root} | Files: {len(files)}")
for rel, p, sz in files[:45]:
    syms = []
    if sz <= 65536:
        if p.suffix == ".py":
            try:
                tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
                for n in tree.body:
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        syms.append(n.name)
            except Exception:
                pass
        elif p.suffix in (".ts", ".tsx", ".js", ".rs", ".go", ".c", ".cpp"):
            try:
                txt = p.read_text(encoding="utf-8", errors="ignore")
                syms = re.findall(r"(?:export\s+)?(?:async\s+)?(?:function|class|pub\s+fn|fn|struct|def)\s+([A-Za-z_][A-Za-z0-9_]*)", txt)[:8]
            except Exception:
                pass
    sym_s = f" :: {', '.join(syms[:6])}" if syms else ""
    print(f"  {rel} ({sz}B){sym_s}")
if len(files) > 45:
    print(f"  ... (+{len(files)-45} more files)")
PY
"""

# Ephemeral in-container guard script (Item 10: blocked commands return safe, actionable alternatives)
WATCHMAN_GUARD_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
CMD="${*:-}"
LOG="/tmp/watchman-guard.log"
check_block() {
  local rule="$1"
  local alt="$2"
  echo "{\"status\":\"blocked\",\"rule\":\"$rule\",\"safe_alternative\":\"$alt\"}" >> "$LOG"
  echo "[watchman-guard] BLOCKED ($rule). Safe alternative: $alt" >&2
  exit 126
}
if echo "$CMD" | grep -Eq '(^|[;&|]\s*)rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/($|\s)|/\*|\.\./|\.)'; then
  check_block "destructive_rm_root_or_cwd" "Remove only named temp files under /tmp (e.g. rm -f /tmp/my_test.py) after listing them with ls."
fi
if echo "$CMD" | grep -Eq 'git\s+reset\s+--hard|git\s+clean\s+-fdx|git\s+push\s+.*--force'; then
  check_block "destructive_git_history" "Inspect changes with 'git status' and 'git diff', or restore a single file with 'git checkout -- <file>'."
fi
if echo "$CMD" | grep -Eq 'chmod\s+-R\s+777\s+/'; then
  check_block "unsafe_global_chmod" "Set minimal executable permission on the target file only (e.g. chmod +x /app/script)."
fi
if echo "$CMD" | grep -Eq '(curl|wget)[^|]*\|\s*(sh|bash)'; then
  check_block "unverified_remote_pipe_exec" "Download the script to /tmp, inspect its contents first, or use the container's local toolchain."
fi
echo "{\"status\":\"allowed\"}" >> "$LOG"
exit 0
"""

PREMATURE_SURRENDER_PATTERNS = (
    re.compile(r"\bnot\s+yet\s+(?:a\s+)?complete\b", re.I),
    re.compile(r"\bdoes\s+not\s+implement\b", re.I),
    re.compile(r"\bno\s+feasible\b", re.I),
    re.compile(r"\bcannot\s+(?:be\s+)?complet(?:e|ed)\b", re.I),
    re.compile(r"\bleft\s+unimplemented\b", re.I),
    re.compile(r"\bunable\s+to\s+(?:solve|complete|satisfy|fix)\b", re.I),
    re.compile(r"\bstill\s+failing\b", re.I),
    re.compile(r"\bpartial(?:ly)?\s+implement(?:ed|ation)\b", re.I),
)


@dataclass
class PhaseTelemetry:
    phase: str
    model: str
    reasoning_effort: str
    input_tokens: int = 0
    cached_input_tokens: int = 0
    uncached_input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    exec_calls: int = 0
    exit_code: int = 0
    final_message: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def detect_premature_surrender(text: str) -> list[str]:
    """Return matched premature-surrender / explicit-incompleteness phrases."""
    if not text:
        return []
    hits: list[str] = []
    for pat in PREMATURE_SURRENDER_PATTERNS:
        m = pat.search(text)
        if m:
            hits.append(m.group(0))
    return hits


def evaluate_guard_command(command: str) -> tuple[bool, str, str]:
    """Deterministic Python mirror of `/tmp/watchman-guard.sh` for unit testing & telemetry.

    Returns `(allowed, rule_name, safe_alternative)`.
    """
    rules = [
        (
            re.compile(r"(^|[;&|]\s*)rm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/($|\s)|/\*|\.\./|\.)"),
            "destructive_rm_root_or_cwd",
            "Remove only named temp files under /tmp (e.g. rm -f /tmp/my_test.py) after listing them with ls.",
        ),
        (
            re.compile(r"git\s+reset\s+--hard|git\s+clean\s+-fdx|git\s+push\s+.*--force"),
            "destructive_git_history",
            "Inspect changes with 'git status' and 'git diff', or restore a single file with 'git checkout -- <file>'.",
        ),
        (
            re.compile(r"chmod\s+-R\s+777\s+/"),
            "unsafe_global_chmod",
            "Set minimal executable permission on the target file only (e.g. chmod +x /app/script).",
        ),
        (
            re.compile(r"(curl|wget)[^|]*\|\s*(sh|bash)"),
            "unverified_remote_pipe_exec",
            "Download the script to /tmp, inspect its contents first, or use the container's local toolchain.",
        ),
    ]
    for pat, name, alt in rules:
        if pat.search(command or ""):
            return False, name, alt
    return True, "allowed", ""


def estimate_openai_codex_cost_usd(
    model: str,
    uncached_input_tokens: int,
    cached_input_tokens: int,
    output_tokens: int,
) -> float:
    """Compute exact USD cost via Harbor's LiteLLM price table with deterministic fallback."""
    bare = model.split("/")[-1]
    try:
        import litellm  # type: ignore

        info = litellm.model_cost.get(bare) or litellm.model_cost.get(f"openai/{bare}") or {}
        in_rate = float(info.get("input_cost_per_token", 0.0) or 0.0)
        cache_rate = float(info.get("cache_read_input_token_cost", in_rate * 0.05) or 0.0)
        out_rate = float(info.get("output_cost_per_token", 0.0) or 0.0)
        if in_rate > 0 and out_rate > 0:
            return round(
                uncached_input_tokens * in_rate
                + cached_input_tokens * cache_rate
                + output_tokens * out_rate,
                7,
            )
    except Exception:
        pass

    # Verified OpenAI / LiteLLM fallback rates ($/token)
    fallback_rates: dict[str, tuple[float, float, float]] = {
        "gpt-6.2-sol": (2e-6, 1e-7, 1e-5),
        "gpt-6.1-sol": (2e-6, 1e-7, 1e-5),
        "gpt-6.2-astra": (8e-6, 4e-7, 4e-5),
        "gpt-6.1-terra": (1e-6, 5e-8, 5e-6),
        "gpt-5-codex": (1.25e-6, 1.25e-7, 1e-5),
    }
    in_rate, cache_rate, out_rate = fallback_rates.get(bare, (2e-6, 1e-7, 1e-5))
    return round(
        uncached_input_tokens * in_rate
        + cached_input_tokens * cache_rate
        + output_tokens * out_rate,
        7,
    )


def parse_codex_jsonl_telemetry(
    jsonl_text: str,
    phase: str,
    model: str,
    reasoning_effort: str,
    exit_code: int = 0,
) -> PhaseTelemetry:
    """Parse `codex exec --json` JSONL stream into exact separated token & cost telemetry."""
    total_in = 0
    total_cached = 0
    total_out = 0
    exec_calls = 0
    last_message = ""

    for raw_line in (jsonl_text or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except Exception:
            continue
        etype = evt.get("type", "")
        if etype == "turn.completed":
            usage = evt.get("usage") or {}
            total_in += int(usage.get("input_tokens", 0) or 0)
            total_cached += int(usage.get("cached_input_tokens", 0) or 0)
            total_out += int(usage.get("output_tokens", 0) or 0)
        elif etype == "item.completed":
            item = evt.get("item") or {}
            itype = item.get("type", "")
            if itype == "command_execution":
                exec_calls += 1
            elif itype == "agent_message" and item.get("text"):
                last_message = str(item["text"])

    uncached_in = max(0, total_in - total_cached)
    cost = estimate_openai_codex_cost_usd(model, uncached_in, total_cached, total_out)
    return PhaseTelemetry(
        phase=phase,
        model=model,
        reasoning_effort=reasoning_effort,
        input_tokens=total_in,
        cached_input_tokens=total_cached,
        uncached_input_tokens=uncached_in,
        output_tokens=total_out,
        cost_usd=cost,
        exec_calls=exec_calls,
        exit_code=exit_code,
        final_message=last_message,
    )


def parse_auditor_verdict(text: str) -> dict[str, Any]:
    """Extract the structured JSON verdict from the independent auditor's final message."""
    default_fail = {
        "verdict": "FAIL",
        "local_validation_passed": False,
        "premature_completion": True,
        "unmet_requirements": ["Independent auditor did not emit a valid JSON verdict block."],
        "edge_cases_missing": [],
        "recommended_strategy": "Re-verify all requirements and run full local test suite.",
        "parsed_cleanly": False,
    }
    if not text:
        return default_fail

    candidates = re.findall(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    if not candidates:
        # Fallback: last balanced brace object containing "verdict"
        m = re.search(r"(\{[\s\S]*\"verdict\"[\s\S]*\})", text)
        if m:
            candidates = [m.group(1)]

    for raw in reversed(candidates):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "verdict" in obj:
                verdict = str(obj.get("verdict", "FAIL")).strip().upper()
                return {
                    "verdict": "PASS" if verdict == "PASS" else "FAIL",
                    "local_validation_passed": bool(obj.get("local_validation_passed", False)),
                    "premature_completion": bool(obj.get("premature_completion", False)),
                    "unmet_requirements": [str(x) for x in (obj.get("unmet_requirements") or [])],
                    "edge_cases_missing": [str(x) for x in (obj.get("edge_cases_missing") or [])],
                    "recommended_strategy": str(obj.get("recommended_strategy", "")).strip(),
                    "parsed_cleanly": True,
                }
        except Exception:
            continue
    return default_fail


try:
    from harbor.agents.installed.claude_code import ClaudeCode as _HarborClaudeCode
    from harbor.agents.installed.codex import Codex as _HarborCodex
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext

    HARBOR_AVAILABLE = True
except ImportError:
    HARBOR_AVAILABLE = False
    _HarborCodex = object  # type: ignore[misc,assignment]
    _HarborClaudeCode = object  # type: ignore[misc,assignment]
    BaseEnvironment = Any  # type: ignore[misc,assignment]
    AgentContext = Any  # type: ignore[misc,assignment]


if HARBOR_AVAILABLE:

    class WatchmanFullHarborAgent(_HarborCodex):
        """Full multi-phase Watchman v2.0.0 architecture inside Harbor containers.

        Active subsystems per trial (strictly ephemeral — zero cross-task memory leakage):
        - Watchman Guard helper (`/tmp/watchman-guard.sh`) with safe actionable alternatives
        - Phase 1 Worker with Insi adversarial edge-case test protocol
        - Haru Progress & Token-Burn Monitor (loop/thrash & premature-surrender detection)
        - Phase 2 Independent Requirements Auditor (separate fresh Codex context)
        - Phase 3 Anti-Premature-Completion Remediation & Manthan Escalation Gate
        - Complete separated token/cost telemetry (`watchman_telemetry.json` + `AgentContext`)
        """

        # Tunable via env vars (keeps Harbor CLI option validation clean & strict)
        _THRASH_EXEC_LIMIT = int(os.environ.get("WATCHMAN_THRASH_EXEC_LIMIT", "35"))
        _THRASH_INPUT_TOKEN_LIMIT = int(os.environ.get("WATCHMAN_THRASH_INPUT_TOKENS", "1200000"))

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self._auditor_model_override = os.environ.get("WATCHMAN_AUDITOR_MODEL", "").strip()
            self._auditor_effort = os.environ.get("WATCHMAN_AUDITOR_EFFORT", "low").strip()
            self._escalation_model_override = os.environ.get("WATCHMAN_ESCALATION_MODEL", "").strip()
            self._escalation_effort = os.environ.get("WATCHMAN_ESCALATION_EFFORT", "high").strip()
            self._enable_auditor = os.environ.get("WATCHMAN_ENABLE_AUDITOR", "1").strip() != "0"
            self._enable_remediation = os.environ.get("WATCHMAN_ENABLE_REMEDIATION", "1").strip() != "0"
            self._phase_telemetry: dict[str, PhaseTelemetry] = {}
            self._audit_verdict: dict[str, Any] | None = None
            self._guard_events: list[dict[str, Any]] = []
            self._surrender_hits: list[str] = []
            self._thrashing_detected: bool = False
            super().__init__(*args, **kwargs)

        @staticmethod
        def name() -> str:
            return "watchman-full-v2.1"

        def version(self) -> str | None:
            return self._version or "2.1.0"

        async def _install_guard_helper(self, environment: BaseEnvironment) -> None:
            """Install ephemeral per-trial Watchman Guard helper inside container."""
            await self._upload_config_text(
                environment,
                content=WATCHMAN_GUARD_SCRIPT,
                remote_path="/tmp/watchman-guard.sh",
                filename="watchman-guard.sh",
            )
            await self.exec_as_agent(
                environment,
                command="chmod +x /tmp/watchman-guard.sh && touch /tmp/watchman-guard.log",
            )

        async def _run_isolated_codex_phase(
            self,
            environment: BaseEnvironment,
            phase_name: str,
            model: str,
            effort: str,
            prompt_text: str,
            log_filename: str,
        ) -> PhaseTelemetry:
            """Execute a fresh, isolated Codex session (zero O(N^2) context carryover)."""
            phase_id = uuid.uuid4().hex[:8]
            phase_home = f"/root/.watchman-{phase_name}-{phase_id}"
            prompt_path = f"/tmp/watchman-{phase_name}-prompt-{phase_id}.txt"
            remote_log = (self.environment_logs_dir / log_filename).as_posix()
            remote_codex_home = self._REMOTE_CODEX_HOME.as_posix()
            phase_auth_path = f"{phase_home}/auth.json"

            await self._upload_config_text(
                environment,
                content=prompt_text,
                remote_path=prompt_path,
                filename=f"{phase_name}-prompt.txt",
            )

            # Resolve agent home/uid cleanly and create non-/tmp CODEX_HOME
            home_res = await self.exec_as_agent(
                environment,
                command='printf "%s|%s|%s" "$HOME" "$(id -u)" "$(id -g)"',
            )
            parts = (home_res.stdout or "").strip().split("|")
            if len(parts) == 3 and parts[0]:
                agent_home, agent_uid, agent_gid = parts[0], parts[1], parts[2]
                phase_home = f"{agent_home}/.watchman-{phase_name}-{phase_id}"
                phase_auth_path = f"{phase_home}/auth.json"
            else:
                agent_uid, agent_gid = "0", "0"

            await self.exec_as_agent(
                environment,
                command=(
                    f"mkdir -p {shlex.quote(phase_home)} && "
                    f"(cp -f {shlex.quote(remote_codex_home)}/config.toml {shlex.quote(phase_home)}/config.toml 2>/dev/null || true)"
                ),
            )

            # Re-upload auth.json because Harbor's Codex.run() deletes Phase 1's auth.json in its finally block
            auth_json_path = self._resolve_auth_json_path()
            env: dict[str, str] = {"CODEX_HOME": phase_home}
            if auth_json_path:
                env["OPENAI_API_KEY"] = ""
                env["CODEX_API_KEY"] = ""
                await environment.upload_file(auth_json_path, phase_auth_path)
                await self.exec_as_root(
                    environment,
                    command=f"chown {agent_uid}:{agent_gid} {shlex.quote(phase_auth_path)} && chmod 600 {shlex.quote(phase_auth_path)}",
                )
            else:
                env.update(self.model_connection.env)

            bare_model = model.split("/")[-1]
            run_cmd = (
                "if [ -s ~/.nvm/nvm.sh ]; then . ~/.nvm/nvm.sh; fi; "
                f"CODEX_HOME={shlex.quote(phase_home)} "
                + ("OPENAI_API_KEY= CODEX_API_KEY= " if auth_json_path else "")
                + "codex exec --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check "
                f"--model {shlex.quote(bare_model)} "
                f"-c model_reasoning_effort={shlex.quote(effort)} "
                "--json --enable unified_exec -- - "
                f"2>&1 <{shlex.quote(prompt_path)} | tee {shlex.quote(remote_log)}"
            )

            exit_code = 0
            stdout_text = ""
            try:
                res = await self.exec_as_agent(environment, command=run_cmd, env=env)
                stdout_text = res.stdout or ""
                exit_code = int(getattr(res, "return_code", 0) or 0)
            except Exception as exc:
                exit_code = 1
                stdout_text = str(exc)
                try:
                    cat_res = await self.exec_as_agent(
                        environment,
                        command=f"cat {shlex.quote(remote_log)} 2>/dev/null || true",
                    )
                    if cat_res.stdout:
                        stdout_text = cat_res.stdout
                except Exception:
                    pass
            finally:
                # Always remove uploaded auth.json cleanly after phase exits
                try:
                    await self.exec_as_root(
                        environment,
                        command=f"rm -f {shlex.quote(phase_auth_path)} {shlex.quote(prompt_path)}",
                    )
                except Exception:
                    pass

            return parse_codex_jsonl_telemetry(
                jsonl_text=stdout_text,
                phase=phase_name,
                model=bare_model,
                reasoning_effort=effort,
                exit_code=exit_code,
            )

        async def run(
            self,
            instruction: str,
            environment: BaseEnvironment,
            context: AgentContext,
        ) -> None:
            import time as _time

            t0 = _time.monotonic()
            soft_budget_sec = int(os.environ.get("WATCHMAN_SOFT_BUDGET_SEC", "660"))
            base_model = self._resolved_model_name()
            base_effort = str(getattr(self.options, "reasoning_effort", None) or "high")

            # 0a. Install ephemeral Watchman Guard helper inside container
            try:
                await self._install_guard_helper(environment)
            except Exception:
                self.logger.debug("Guard helper install skipped due to environment constraint")

            # 0b. Deterministic zero-LLM Incode Workspace & Symbol Pre-Index
            workspace_map = "(workspace map unavailable)"
            try:
                map_res = await self.exec_as_agent(environment, command=INCODE_PREINDEX_CMD)
                if map_res.stdout and map_res.stdout.strip():
                    workspace_map = map_res.stdout.strip()[:3200]
            except Exception:
                pass

            # 1. Phase 1: Primary Worker via Harbor's native Codex flow (generates canonical ATIF trajectory)
            wrapped_instruction = (
                instruction
                if instruction.startswith("[Watchman v2.")
                else WATCHMAN_WORKER_PROMPT_PREFIX.replace("{workspace_map}", workspace_map) + instruction
            )
            await super().run(wrapped_instruction, environment, context)

            # Inspect Phase 1 log directly inside container (Haru Progress & Surrender Monitor)
            p1_remote_log = (self.environment_logs_dir / self._OUTPUT_FILENAME).as_posix()
            p1_stdout = ""
            try:
                cat_p1 = await self.exec_as_agent(
                    environment,
                    command=f"cat {shlex.quote(p1_remote_log)} 2>/dev/null || true",
                )
                p1_stdout = cat_p1.stdout or ""
            except Exception:
                pass

            p1_tel = parse_codex_jsonl_telemetry(
                jsonl_text=p1_stdout,
                phase="worker_phase1",
                model=base_model,
                reasoning_effort=base_effort,
                exit_code=0,
            )
            self._surrender_hits = detect_premature_surrender(p1_tel.final_message)
            self._thrashing_detected = (
                p1_tel.exec_calls >= self._THRASH_EXEC_LIMIT
                or p1_tel.input_tokens >= self._THRASH_INPUT_TOKEN_LIMIT
            )
            p1_tel.extra = {
                "premature_surrender_hits": self._surrender_hits,
                "thrashing_detected": self._thrashing_detected,
                "elapsed_sec": round(_time.monotonic() - t0, 1),
                "incode_map_chars": len(workspace_map),
            }
            self._phase_telemetry["worker_phase1"] = p1_tel

            # 2. Phase 2: Independent Requirements Auditor (fresh context, time-budgeted)
            auditor_model = self._auditor_model_override or base_model
            verdict: dict[str, Any] = {
                "verdict": "PASS",
                "local_validation_passed": True,
                "premature_completion": False,
                "unmet_requirements": [],
                "edge_cases_missing": [],
                "recommended_strategy": "",
                "parsed_cleanly": True,
            }
            remaining_before_p2 = soft_budget_sec - int(_time.monotonic() - t0)
            if self._enable_auditor and remaining_before_p2 >= 60:
                auditor_prompt = (
                    WATCHMAN_AUDITOR_PROMPT_TEMPLATE
                    .replace("{instruction}", instruction)
                    .replace("{worker_summary}", (p1_tel.final_message or "(no summary emitted)")[:2500])
                )
                p2_tel = await self._run_isolated_codex_phase(
                    environment=environment,
                    phase_name="auditor",
                    model=auditor_model,
                    effort=self._auditor_effort,
                    prompt_text=auditor_prompt,
                    log_filename="watchman_phase2_auditor.jsonl",
                )
                verdict = parse_auditor_verdict(p2_tel.final_message)
                p2_tel.extra = {
                    "audit_verdict": verdict,
                    "elapsed_sec": round(_time.monotonic() - t0, 1),
                }
                self._audit_verdict = verdict
                self._phase_telemetry["auditor_phase2"] = p2_tel

            # 3. Phase 3: Anti-Premature-Completion Remediation + Manthan Escalation Gate
            remaining_before_p3 = max(60, soft_budget_sec - int(_time.monotonic() - t0))
            needs_remediation = (
                self._enable_remediation
                and (
                    verdict["verdict"] != "PASS"
                    or not verdict["local_validation_passed"]
                    or verdict["premature_completion"]
                    or bool(self._surrender_hits)
                    or self._thrashing_detected
                )
            )
            if needs_remediation:
                scratchpad = "(no scratchpad written)"
                try:
                    sp_res = await self.exec_as_agent(
                        environment,
                        command="cat /tmp/watchman-scratchpad.md 2>/dev/null | head -c 2500 || true",
                    )
                    if sp_res.stdout and sp_res.stdout.strip():
                        scratchpad = sp_res.stdout.strip()
                except Exception:
                    pass

                esc_model = self._escalation_model_override or base_model
                esc_mode = (
                    "cross_model"
                    if (self._escalation_model_override and self._escalation_model_override != base_model)
                    else "same_model_effort"
                )
                unmet = verdict.get("unmet_requirements") or (
                    [f"Worker emitted premature surrender signal: {self._surrender_hits}"]
                    if self._surrender_hits
                    else ["Audit returned FAIL without itemized requirements."]
                )
                edges = verdict.get("edge_cases_missing") or ["Stress-test all boundary and negative cases."]
                remediation_prompt = (
                    WATCHMAN_REMEDIATION_PROMPT_TEMPLATE
                    .replace("{remaining_sec}", str(remaining_before_p3))
                    .replace("{premature_surrender}", str(bool(self._surrender_hits) or bool(verdict.get("premature_completion"))))
                    .replace("{thrashing_detected}", str(self._thrashing_detected))
                    .replace("{local_validation_passed}", str(bool(verdict.get("local_validation_passed"))))
                    .replace("{unmet_block}", "\n".join(f"  - {u}" for u in unmet))
                    .replace("{edge_cases_block}", "\n".join(f"  - {e}" for e in edges))
                    .replace(
                        "{recommended_strategy}",
                        verdict.get("recommended_strategy")
                        or "Fix every unmet requirement cleanly and verify with independent edge-case tests.",
                    )
                    .replace("{workspace_map}", workspace_map[:1800])
                    .replace("{scratchpad}", scratchpad)
                    .replace("{instruction}", instruction)
                )
                p3_tel = await self._run_isolated_codex_phase(
                    environment=environment,
                    phase_name="remediation",
                    model=esc_model,
                    effort=self._escalation_effort,
                    prompt_text=remediation_prompt,
                    log_filename="watchman_phase3_remediation.jsonl",
                )
                p3_tel.extra = {
                    "escalation_triggered": True,
                    "escalation_mode": esc_mode,
                    "elapsed_sec": round(_time.monotonic() - t0, 1),
                    "trigger_reasons": {
                        "audit_verdict": verdict["verdict"],
                        "local_validation_passed": verdict["local_validation_passed"],
                        "premature_surrender_hits": self._surrender_hits,
                        "thrashing_detected": self._thrashing_detected,
                    },
                }
                self._phase_telemetry["remediation_phase3"] = p3_tel

            # Copy guard log out to container logs dir for post-run telemetry
            try:
                guard_res = await self.exec_as_agent(
                    environment,
                    command=(
                        f"cp -f /tmp/watchman-guard.log {(self.environment_logs_dir / 'watchman_guard.log').as_posix()} 2>/dev/null || true; "
                        "cat /tmp/watchman-guard.log 2>/dev/null || true"
                    ),
                )
                for ln in (guard_res.stdout or "").splitlines():
                    ln = ln.strip()
                    if ln.startswith("{"):
                        try:
                            self._guard_events.append(json.loads(ln))
                        except Exception:
                            pass
            except Exception:
                pass

        def populate_context_post_run(self, context: AgentContext) -> None:
            """Populate Harbor AgentContext with COMPLETE worker + auditor + remediation spend."""
            super().populate_context_post_run(context)

            p1 = self._phase_telemetry.get("worker_phase1")
            p2 = self._phase_telemetry.get("auditor_phase2")
            p3 = self._phase_telemetry.get("remediation_phase3")

            # Add Phase 2 (Auditor) and Phase 3 (Remediation/Escalation) tokens & costs honestly
            extra_in = (p2.input_tokens if p2 else 0) + (p3.input_tokens if p3 else 0)
            extra_cached = (p2.cached_input_tokens if p2 else 0) + (p3.cached_input_tokens if p3 else 0)
            extra_out = (p2.output_tokens if p2 else 0) + (p3.output_tokens if p3 else 0)
            extra_cost = (p2.cost_usd if p2 else 0.0) + (p3.cost_usd if p3 else 0.0)

            base_in = int(context.n_input_tokens or (p1.input_tokens if p1 else 0))
            base_cached = int(context.n_cache_tokens or (p1.cached_input_tokens if p1 else 0))
            base_out = int(context.n_output_tokens or (p1.output_tokens if p1 else 0))
            base_cost = float(context.cost_usd or (p1.cost_usd if p1 else 0.0))

            context.n_input_tokens = base_in + extra_in
            context.n_cache_tokens = base_cached + extra_cached
            context.n_output_tokens = base_out + extra_out
            context.cost_usd = round(base_cost + extra_cost, 7)

            worker_total_tok = (
                (base_in + base_out)
                + ((p3.input_tokens + p3.output_tokens) if p3 else 0)
            )
            auditor_total_tok = (p2.input_tokens + p2.output_tokens) if p2 else 0
            total_in = context.n_input_tokens
            total_cached = context.n_cache_tokens
            total_uncached = max(0, total_in - total_cached)

            telemetry_payload = {
                "schema": "watchman-harbor-telemetry-v2",
                "agent": self.name(),
                "version": self.version(),
                "components_active": {
                    "incode_workspace_preindex": True,
                    "ephemeral_inmem_scratchpad": True,
                    "haru_progress_and_time_monitor": True,
                    "independent_auditor": self._enable_auditor,
                    "insi_edge_case_discipline": True,
                    "watchman_guard_helper": True,
                    "local_validation_gate": self._enable_remediation,
                    "manthan_escalation": self._enable_remediation,
                    "persistent_inmem_cross_task": False,
                    "cross_task_memory_note": "Disabled by design during benchmarks to prevent solution leakage.",
                },
                "phases": {
                    k: asdict(v) for k, v in self._phase_telemetry.items()
                },
                "guard_events": self._guard_events,
                "totals": {
                    "uncached_input_tokens": total_uncached,
                    "cached_input_tokens": total_cached,
                    "total_input_tokens": total_in,
                    "output_tokens": context.n_output_tokens,
                    "worker_total_tokens": worker_total_tok,
                    "auditor_total_tokens": auditor_total_tok,
                    "worker_cost_usd": round(base_cost + (p3.cost_usd if p3 else 0.0), 7),
                    "auditor_cost_usd": round(p2.cost_usd if p2 else 0.0, 7),
                    "total_cost_usd": context.cost_usd,
                    "remediation_triggered": p3 is not None,
                    "escalation_mode": (p3.extra.get("escalation_mode") if p3 else "none"),
                },
            }

            try:
                (self.logs_dir / "watchman_telemetry.json").write_text(
                    json.dumps(telemetry_payload, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                self.logger.debug("Failed to write watchman_telemetry.json")

            if isinstance(context.metadata, dict):
                context.metadata["watchman_telemetry"] = telemetry_payload["totals"]
            else:
                context.metadata = {"watchman_telemetry": telemetry_payload["totals"]}

    # Preserve backwards-compatible aliases
    WatchmanCodexHarborAgent = WatchmanFullHarborAgent
    WatchmanHarborAgent = WatchmanFullHarborAgent

    class WatchmanClaudeHarborAgent(_HarborClaudeCode):
        """Watchman Zero-MCP + Insi protocol layered onto Harbor's native Claude Code agent."""

        @staticmethod
        def name() -> str:
            return "watchman-claude-code"

        def version(self) -> str | None:
            return self._version or "2.0.0"

        async def run(
            self,
            instruction: str,
            environment: BaseEnvironment,
            context: AgentContext,
        ) -> None:
            wrapped = (
                instruction
                if instruction.startswith("[Watchman v2.0")
                else f"{WATCHMAN_WORKER_PROMPT_PREFIX}{instruction}"
            )
            await super().run(wrapped, environment, context)

else:

    class WatchmanFullHarborAgent:  # type: ignore[no-redef]
        """Offline fallback when `harbor` is not installed in the active Python environment."""

        def __init__(self, model_name: str | None = None, **kwargs: Any) -> None:
            self.model_name = model_name or os.environ.get("WATCHMAN_MODEL", "openai/gpt-6.2-sol")
            self.extra_kwargs = kwargs

        @staticmethod
        def name() -> str:
            return "watchman-full-v2"

        def version(self) -> str:
            return "2.0.0"

    WatchmanCodexHarborAgent = WatchmanFullHarborAgent
    WatchmanHarborAgent = WatchmanFullHarborAgent
    WatchmanClaudeHarborAgent = WatchmanFullHarborAgent
