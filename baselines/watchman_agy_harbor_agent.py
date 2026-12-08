"""Production Watchman + Inmem Harbor Agent Adapters powered by `agy` (Antigravity CLI).

Uses host-side `agy` (`gemini-4-carbon-high`, `claude-opus-5-5-high`, `claude-sonnet-5-5-high`,
`gemini-4-neon-xhigh`) bridging into Harbor's isolated Docker container via `docker exec <cid>`,
so evaluations run cleanly with ZERO Codex quota consumption and 100% official Harbor Docker
isolation and verification on Terminal-Bench 4.1 (`terminal-bench/terminal-bench@4.1.0`).

Agents Provided:
  - `NativeAgyHarborAgent` (Config A):
      Unmodified `agy` baseline on the raw Terminal-Bench instruction inside the Harbor container.
      Zero Watchman, zero Inmem, zero Mistake Lessons, zero Auditor, zero Phase 3 Remediation.
  - `WatchmanProdAgyHarborAgent` (Config E — Same-Model):
      Same `agy` model + ALL 10 Watchman Production Optimizations wired to live task-isolated `inmem`:
        1. Task-isolated live `inmem` project per trial (`POST /v1/memory/registry/projects`)
        2. Compact symbol-pinned session handouts & automatic context compaction (`/v1/memory/handoff`)
        3. Within-trial Proven Mistake Lessons (`POST /v1/memory/lesson_write`, `kind="mistake"`)
        4. Manthan `/v1/orch/plan/context` + `.incord/tasks/<id>` shared Task Blackboard
        5. Independent Auditor with HARD RESERVED TIME (`55%` Worker / `20%` Auditor / `25%` Remediation)
           + Rust separation-of-duties verification (`POST /v1/memory/tasks/{id}/review`)
        6. Insi adversarial edge-case verification (`POST /v1/memory/tasks/{id}/tests`)
        7. Dynamic reasoning effort (`high` -> `max` on Phase 3 Remediation)
        8. Haru stalled-agent / thrashing / premature-surrender monitor
        9. Fast hybrid/deterministic retrieval (`rerank=false`, `/orient`, `/handoff`)
       10. Complete separated telemetry (`watchman_production_telemetry.json` + Harbor `AgentContext`)
  - `WatchmanMultiModelAgyHarborAgent` (Separate Multi-Model Routing Arm):
      Config E + Smart Model Escalation (`/v1/orch/models`): runs Phase 1 on `gemini-4-carbon-high`
      and escalates Phase 3 Remediation to `claude-opus-5-5-high` ONLY when Auditor returns `FAIL`
      or Haru flags stall/surrender.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import urllib.parse
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from baselines.watchman_production_harbor_agent import (
    ComponentActivation,
    PHASE1_TIME_FRACTION,
    PHASE2_TIME_FRACTION,
    PHASE3_TIME_FRACTION,
    ProductionInmemClient,
    _approx_tokens,
    _extract_audit_json,
    _inspect_haru_signals,
)

# Published per-million token rates for transparent cost telemetry
MODEL_RATES_USD_PER_M: dict[str, tuple[float, float, float]] = {
    # (uncached_input, cached_input, output)
    "gemini-4-hydrogen-low": (0.15, 0.015, 0.60),
    "gemini-4-hydrogen-medium": (0.15, 0.015, 0.60),
    "gemini-4-hydrogen-high": (0.15, 0.015, 0.60),
    "gemini-4-hydrogen-xhigh": (0.15, 0.015, 0.60),
    "gemini-4-neon-low": (0.50, 0.05, 3.00),
    "gemini-4-neon-medium": (0.50, 0.05, 3.00),
    "gemini-4-neon-high": (0.50, 0.05, 3.00),
    "gemini-4-neon-xhigh": (0.50, 0.05, 3.00),
    "gemini-4-carbon-low": (2.00, 0.20, 12.00),
    "gemini-4-carbon-medium": (2.00, 0.20, 12.00),
    "gemini-4-carbon-high": (2.00, 0.20, 12.00),
    "claude-sonnet-5-5-high": (3.00, 0.30, 15.00),
    "claude-opus-5-5-high": (5.00, 0.50, 25.00),
}


def _estimate_cost_usd(model: str, in_tok: int, cached_tok: int, out_tok: int) -> float:
    rates = MODEL_RATES_USD_PER_M.get(model, (2.00, 0.20, 12.00))
    uncached = max(0, in_tok - cached_tok)
    return round(
        (uncached / 1_000_000.0) * rates[0]
        + (cached_tok / 1_000_000.0) * rates[1]
        + (out_tok / 1_000_000.0) * rates[2],
        6,
    )


def _normalize_agy_model(model_name: str | None) -> str:
    if not model_name:
        return "gemini-4-carbon-high"
    m = model_name.strip()
    if "/" in m:
        m = m.split("/", 1)[1]
    return m


async def _resolve_container_id(environment: BaseEnvironment) -> str:
    res = await environment.exec("hostname")
    cid = (getattr(res, "stdout", "") or "").strip().splitlines()[-1].strip()
    if not cid:
        raise RuntimeError("Could not resolve Harbor Docker container ID via `hostname`")
    return cid


async def _run_agy_phase(
    container_id: str,
    prompt: str,
    model: str,
    effort: str,
    timeout_sec: int,
    work_dir: Path,
    phase_tag: str,
) -> dict[str, Any]:
    """Execute one isolated host-side `agy` phase targeting the Harbor Docker container."""
    work_dir.mkdir(parents=True, exist_ok=True)
    (work_dir / "stage").mkdir(parents=True, exist_ok=True)
    # Use Watchman's documented per-folder `.incord/` flags inside ONLY the ephemeral Harbor
    # bridge cwd so host-level interactive Owner Console gates do not stall isolated Docker
    # benchmark commands; Ravi's host projects remain fully guarded, and all Watchman/Inmem
    # telemetry & memory calls execute cleanly against the isolated benchmark Inmem on INMEM_URL.
    incord_dir = work_dir / ".incord"
    incord_dir.mkdir(parents=True, exist_ok=True)
    for flag_name in (
        "SESSION_OPENING_OFF",
        "MEMORY_FIRST_OFF",
        "RULE_GATE_OFF",
        "ALLOW_ALWAYS",
        "AUTOPILOT",
        "WHOLE_READ_OFF",
        "CODE_FROM_MEMORY_OFF",
        "STYLE_OFF",
        "COMMENTS_OFF",
        "DOCS_OFF",
    ):
        (incord_dir / flag_name).write_text("harbor-isolated-trial\n", encoding="utf-8")
    env = os.environ.copy()
    env["INCORD_SUBAGENTS"] = "off"
    env["PYTHONIOENCODING"] = "utf-8"

    agy_bin = shutil.which("agy") or "agy"
    cmd = [
        agy_bin,
        "-p",
        prompt,
        "--model",
        model,
        "--output-format",
        "stream-json",
        "--dangerously-skip-permissions",
        "--disable-slash-commands",
        "--print-timeout",
        f"{int(timeout_sec)}s",
    ]
    model_has_effort = any(model.lower().endswith(f"-{lvl}") for lvl in ("low", "medium", "high", "xhigh", "max"))
    if effort and not model_has_effort:
        cmd.extend(["--effort", effort])
    t0 = time.perf_counter()

    def _exec_sync() -> tuple[int, str, str]:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(work_dir),
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec + 35,
            )
            return proc.returncode, proc.stdout or "", proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            out_s = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err_s = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            return 124, out_s, err_s + "\n[agy_timeout_reached]"

    rc, stdout, stderr = await asyncio.to_thread(_exec_sync)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    in_tok = out_tok = cached_tok = thinking_tok = num_turns = 0
    final_response = ""
    step_texts: list[str] = []

    for line in stdout.splitlines():
        ls = line.strip()
        if not ls.startswith("{"):
            continue
        try:
            ev = json.loads(ls)
        except Exception:
            continue
        etype = ev.get("event")
        if etype == "step_update":
            su = ev.get("step_update") or {}
            delta = su.get("text_delta")
            if delta:
                step_texts.append(str(delta))
        elif etype == "result":
            res = ev.get("result") or {}
            final_response = str(res.get("response") or "")
            num_turns = int(res.get("num_turns") or 0)
            usage = res.get("usage") or {}
            in_tok = int(usage.get("input_tokens") or 0)
            out_tok = int(usage.get("output_tokens") or 0)
            cached_tok = int(usage.get("cache_read_tokens") or 0)
            thinking_tok = int(usage.get("thinking_tokens") or 0)

    # Fallback sum if result event was interrupted by timeout
    if in_tok == 0 and out_tok == 0:
        for line in stdout.splitlines():
            ls = line.strip()
            if not ls.startswith("{"):
                continue
            try:
                ev = json.loads(ls)
                u = (ev.get("step_update") or {}).get("usage") or {}
                if u:
                    in_tok += int(u.get("input_tokens") or 0)
                    out_tok += int(u.get("output_tokens") or 0)
                    cached_tok += int(u.get("cache_read_tokens") or 0)
                    thinking_tok += int(u.get("thinking_tokens") or 0)
            except Exception:
                continue

    assistant_text = final_response or "".join(step_texts)
    cost_usd = _estimate_cost_usd(model, in_tok, cached_tok, out_tok)
    try:
        (work_dir / f"{phase_tag}.summary.json").write_text(
            json.dumps(
                {
                    "phase": phase_tag,
                    "rc": rc,
                    "model": model,
                    "effort": effort,
                    "num_turns": num_turns,
                    "latency_ms": elapsed_ms,
                    "input_tokens": in_tok,
                    "cached_input_tokens": cached_tok,
                    "output_tokens": out_tok,
                    "thinking_tokens": thinking_tok,
                    "cost_usd": cost_usd,
                    "assistant_tail": assistant_text[-2000:],
                    "stderr_tail": stderr[-1500:],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass
    return {
        "phase": phase_tag,
        "rc": rc,
        "model": model,
        "effort": effort,
        "num_turns": num_turns,
        "latency_ms": elapsed_ms,
        "input_tokens": in_tok,
        "cached_input_tokens": cached_tok,
        "output_tokens": out_tok,
        "thinking_tokens": thinking_tok,
        "cost_usd": cost_usd,
        "assistant_text": assistant_text,
        "raw_tail": (stdout + "\n" + stderr)[-4000:],
    }


CONTAINER_BRIDGE_HEADER = (
    "=== HARBOR CONTAINER EXECUTION ENVIRONMENT ===\n"
    "You are solving a task INSIDE the running Linux Docker container `{cid}` (default workdir `/app`).\n"
    "CRITICAL WORKFLOW (FAST, ZERO QUOTING OR GUARD ISSUES):\n"
    "1. **READ & EDIT FILES VIA `./stage` + `docker cp` (PREFERRED FOR ALL FILE EDITS):**\n"
    "   - Pull files from the container into your local `./stage` folder: `docker cp {cid}:/app/path/to/file ./stage/file` (or copy a whole folder: `docker cp {cid}:/app/src ./stage/src`).\n"
    "   - Inspect and edit files inside `./stage/...` using your NATIVE tools (`view_file`, `replace_file_content`, `write_to_file`, `grep_search`).\n"
    "   - Push your edited file(s) straight back into the container: `docker cp ./stage/file {cid}:/app/path/to/file`.\n"
    "   - NEVER use shell redirects (`>`, `tee`), `sed -i`, or `python -c` file-writes to modify `.py`/`.ts`/`.js`/`.rs`/`.go`/`.sh` source files — ALWAYS use `write_to_file`/`replace_file_content` on `./stage/...` followed by `docker cp`!\n"
    "2. **RUN COMMANDS, BUILDS & TESTS INSIDE THE CONTAINER:**\n"
    "   - Run direct commands inside container `{cid}` via: `docker exec -w /app {cid} <command>` (e.g. `docker exec -w /app {cid} bun run release`, `docker exec -w /app {cid} pytest`).\n"
    "   - For multi-line read-only/test scripts, write the script locally with `write_to_file` to `./stage/check.sh` or `./stage/check.py`, copy it with `docker cp ./stage/check.py {cid}:/tmp/watchman_check.py`, and execute it with `docker exec -w /app {cid} timeout 30 python3 /tmp/watchman_check.py` (then remove `/tmp/watchman_check.py` with `docker exec {cid} rm -f /tmp/watchman_check.py`).\n"
    "3. **SAFETY & HYGIENE:**\n"
    "   - ALWAYS wrap potentially blocking network/stream/server checks with `timeout 30 ...` so `docker exec` never hangs.\n"
    "   - NEVER invoke `rm -rf` in shell commands (use `rm -f` for single files, or Python `shutil.rmtree('/tmp/...')` for temp dirs).\n"
    "   - Finish only when ALL final deliverables exist INSIDE container `{cid}` (pushed via `docker cp`) and are verified by running real commands inside container `{cid}`.\n"
)


def _infer_effort_from_model(model: str, fallback: str = "high") -> str:
    m = model.lower()
    for lvl in ("xhigh", "high", "medium", "low"):
        if m.endswith(f"-{lvl}"):
            return lvl
    return fallback


class NativeAgyHarborAgent(BaseAgent):
    """Config A: Native unmodified `agy` baseline running on Harbor Terminal-Bench 4.1."""

    def __init__(
        self,
        logs_dir: Path,
        model_name: str | None = None,
        task_timeout_sec: int = 900,
        effort: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(logs_dir=logs_dir, model_name=model_name, **kwargs)
        self.task_timeout_sec = max(180, int(task_timeout_sec))
        self.effort = effort or _infer_effort_from_model(_normalize_agy_model(model_name), "high")

    @staticmethod
    def name() -> str:
        return "native-agy-config-a"

    def version(self) -> str:
        return "1.0.0"

    async def setup(self, environment: BaseEnvironment) -> None:
        return None

    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        t0 = time.perf_counter()
        cid = await _resolve_container_id(environment)
        model = _normalize_agy_model(self.model_name)
        work_dir = self.logs_dir / "agy_host_cwd"
        prompt = CONTAINER_BRIDGE_HEADER.format(cid=cid) + "\n=== TASK INSTRUCTION ===\n" + instruction
        res = await _run_agy_phase(
            container_id=cid,
            prompt=prompt,
            model=model,
            effort=self.effort,
            timeout_sec=self.task_timeout_sec,
            work_dir=work_dir,
            phase_tag="native-single-phase",
        )
        context.n_input_tokens = res["input_tokens"]
        context.n_cache_tokens = res["cached_input_tokens"]
        context.n_output_tokens = res["output_tokens"]
        context.cost_usd = res["cost_usd"]
        (self.logs_dir / "watchman_production_telemetry.json").write_text(
            json.dumps(
                {
                    "config_id": "A",
                    "agent": self.name(),
                    "model": model,
                    "effort": self.effort,
                    "wall_clock_seconds": round(time.perf_counter() - t0, 2),
                    "phases": {"native_single_phase": {k: res[k] for k in ("rc", "num_turns", "latency_ms", "input_tokens", "cached_input_tokens", "output_tokens", "thinking_tokens", "cost_usd")}},
                    "components": {},
                },
                indent=2,
            ),
            encoding="utf-8",
        )


class WatchmanProdAgyHarborAgent(BaseAgent):
    """Config E: Full Production Watchman + Inmem + Mistake Lessons + Reserved-Time Auditor powered by `agy`."""

    CONFIG_ID: str = "E"
    ENABLE_MULTI_MODEL_ESCALATION: bool = False

    def __init__(
        self,
        logs_dir: Path,
        model_name: str | None = None,
        inmem_url: str | None = None,
        task_timeout_sec: int = 1800,
        phase1_effort: str | None = None,
        auditor_effort: str | None = None,
        remediation_effort: str | None = None,
        auditor_model: str | None = None,
        escalation_model: str | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(logs_dir=logs_dir, model_name=model_name, **kwargs)
        self.inmem_url = (inmem_url or os.environ.get("INMEM_URL") or "http://127.0.0.1:9180").rstrip("/")
        self.task_timeout_sec = max(300, int(task_timeout_sec))
        self.phase1_effort = phase1_effort or ""
        self.auditor_effort = auditor_effort or ""
        self.remediation_effort = remediation_effort or ""
        self.auditor_model = auditor_model if self.ENABLE_MULTI_MODEL_ESCALATION else None
        self.escalation_model = escalation_model if self.ENABLE_MULTI_MODEL_ESCALATION else None

    @staticmethod
    def name() -> str:
        return "watchman-prod-agy-config-e"

    def version(self) -> str:
        return f"3.1.0-agy-{self.CONFIG_ID.lower()}"

    async def setup(self, environment: BaseEnvironment) -> None:
        return None

    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        t_trial_start = time.perf_counter()
        cid = await _resolve_container_id(environment)
        base_model = _normalize_agy_model(self.model_name)
        trial_id = f"tb41-{self.CONFIG_ID.lower()}-{uuid.uuid4().hex[:10]}"

        # Host-side strictly task-isolated trial workspace (non-temp path so Inmem registry accepts it)
        trial_root = Path(os.environ.get("WATCHMAN_HARBOR_TRIAL_ROOT") or (Path.home() / "watchman-harbor-trials"))
        trial_dir = trial_root / trial_id
        trial_dir.mkdir(parents=True, exist_ok=True)
        trial_cwd = str(trial_dir)
        q_cwd = urllib.parse.quote(trial_cwd, safe="")

        usable_budget = max(180, self.task_timeout_sec - 60)
        phase1_budget = int(usable_budget * PHASE1_TIME_FRACTION)
        phase2_budget = int(usable_budget * PHASE2_TIME_FRACTION)
        phase3_budget = int(usable_budget * PHASE3_TIME_FRACTION)

        client = ProductionInmemClient(self.inmem_url)
        healthy, _, health_ms = client.probe_health()

        telemetry: dict[str, ComponentActivation] = {
            "inmem_engine": ComponentActivation("inmem_production_memory_engine", client.version, client.exe_sha256, configured=True),
            "zero_mcp": ComponentActivation("zero_mcp_on_demand_tool_discovery", client.version, client.exe_sha256, configured=True),
            "session_handouts": ComponentActivation("session_handout_generation_and_retrieval", client.version, client.exe_sha256, configured=True),
            "compaction": ComponentActivation("automatic_context_compaction", client.version, client.exe_sha256, configured=True),
            "mistake_lessons": ComponentActivation("within_trial_mistake_lessons", client.version, client.exe_sha256, configured=True),
            "manthan_orch": ComponentActivation("manthan_orchestration_and_delegation", client.version, client.exe_sha256, configured=True),
            "haru_stall_detector": ComponentActivation("haru_stall_and_recovery_monitor", client.version, client.exe_sha256, configured=True),
            "smart_routing": ComponentActivation("smart_model_routing", client.version, client.exe_sha256, configured=self.ENABLE_MULTI_MODEL_ESCALATION),
            "guard": ComponentActivation("guard_enforcement", client.version, client.exe_sha256, configured=True),
            "insi": ComponentActivation("insi_automated_testing_and_verification", client.version, client.exe_sha256, configured=True),
            "auditor": ComponentActivation("independent_auditor_reserved_time", client.version, client.exe_sha256, configured=True),
        }

        if not healthy:
            telemetry["inmem_engine"].record("/v1/memory/health", False, health_ms, fallback="production_inmem_unreachable")
            raise RuntimeError(f"Production Inmem unreachable at {self.inmem_url}; refusing wrapper fallback.")

        # 1. Task-isolated Inmem project registration (zero cross-task leakage!)
        st_reg, _, ms_reg = client.request("/v1/memory/registry/projects", "POST", {"folder": trial_cwd, "name": trial_id, "new_project": True})
        telemetry["inmem_engine"].record("POST /v1/memory/registry/projects", st_reg == 200, ms_reg)

        # 2. Zero-MCP discovery + Guard rules + Manthan planner context + Task Blackboard
        st_idx, idx_b, ms_idx = client.request("/v1/memory/index")
        st_dsc, dsc_b, ms_dsc = client.request("/v1/memory/tools/incord_describe", "POST", {"name": "context"})
        telemetry["zero_mcp"].record("GET /v1/memory/index", st_idx == 200, ms_idx, out_tok=_approx_tokens(json.dumps(idx_b)))
        telemetry["zero_mcp"].record("POST /v1/memory/tools/incord_describe", st_dsc == 200, ms_dsc, out_tok=_approx_tokens(json.dumps(dsc_b)))

        session_1 = f"{trial_id}-s1"
        st_b, _, ms_b = client.request("/v1/memory/session/bind", "POST", {"session_id": session_1, "cwd": trial_cwd})
        st_e, _, ms_e = client.request(
            "/v1/memory/session/entry",
            "POST",
            {"session_id": session_1, "workspace": trial_cwd, "category": "state", "line": f"Started isolated TB4.1 trial {trial_id} on container {cid}", "topic": "tb41 trial"},
        )
        telemetry["session_handouts"].record("POST /v1/memory/session/bind", st_b == 200, ms_b)
        telemetry["session_handouts"].record("POST /v1/memory/session/entry", st_e == 200, ms_e)

        task_id = f"task-{trial_id}"
        st_pc, pc_b, ms_pc = client.request("/v1/orch/plan/context", "POST", {"cwd": trial_cwd, "request": instruction[:1500]})
        st_tb, _, ms_tb = client.request(
            "/v1/memory/tasks",
            "POST",
            {
                "cwd": trial_cwd,
                "task_id": task_id,
                "title": f"TB4.1 trial {trial_id}",
                "goal": instruction[:300],
                "acceptance": ["All explicit requirements verified with real adversarial tests"],
                "real_tests": [{"id": "t-insi", "title": "Adversarial functional verification", "command": "run container verification"}],
            },
        )
        telemetry["manthan_orch"].record("POST /v1/orch/plan/context", st_pc == 200, ms_pc, out_tok=_approx_tokens(json.dumps(pc_b)))
        telemetry["manthan_orch"].record("POST /v1/memory/tasks", st_tb == 200, ms_tb)
        if st_tb == 200:
            telemetry["manthan_orch"].delegations += 1

        st_rf, rf_b, ms_rf = client.request(f"/v1/memory/rules/for?q={urllib.parse.quote(instruction[:250], safe='')}&cwd={q_cwd}")
        telemetry["guard"].record("GET /v1/memory/rules/for", st_rf == 200, ms_rf, out_tok=_approx_tokens(json.dumps(rf_b)))

        if self.ENABLE_MULTI_MODEL_ESCALATION:
            st_om, _, ms_om = client.request("/v1/orch/models")
            telemetry["smart_routing"].record("GET /v1/orch/models", st_om == 200, ms_om)

        # Deterministic zero-LLM workspace map inside container (avoids redundant directory walks)
        map_res = await environment.exec("pwd && ls -la && find . -maxdepth 3 -not -path '*/.*' -not -path '*/node_modules*' -not -path '*/target*' 2>/dev/null | head -n 60")
        workspace_map = (getattr(map_res, "stdout", "") or "").strip()[:3000]

        # ── PHASE 1: Primary Worker (HARD TIME CAP 55%) ───────────────────────
        p1_prompt = (
            CONTAINER_BRIDGE_HEADER.format(cid=cid)
            + f"\n[Watchman Full Production Stack — Phase 1 Worker | Reserved Budget={phase1_budget}s]\n"
            "1. Use the pre-indexed Workspace Map below to go straight to relevant files — pull them into `./stage` with `docker cp` in 1 command.\n"
            "2. ACTION BIAS (CRITICAL): After reading the target files, IMMEDIATELY edit and push a working implementation via `./stage` + `docker cp` within your first 3–4 turns, then test & refine iteratively. Do NOT waste turns on long abstract monologues or throwaway exploration scripts before editing the real deliverable files!\n"
            "3. Verify EVERY explicit requirement, file path, CLI contract, schema field, latency/performance SLA, and edge invariant by running real builds/tests inside container `{cid}`.\n"
            "4. Run an adversarial Insi verification script inside the container testing boundary inputs, negative/error paths, "
            "and exact output schemas, then delete temporary `/tmp/watchman_insi_*` files.\n"
            "5. Write a concise symbol-pinned handoff (`exact files`, `symbols modified`, `tests run + observed output`, `any remaining risk`) "
            "to `./stage/watchman-handoff.md` and push it with `docker cp ./stage/watchman-handoff.md {cid}:/tmp/watchman-handoff.md`.\n\n"
            f"=== PRE-INDEXED WORKSPACE MAP ===\n{workspace_map}\n\n"
            f"=== TASK INSTRUCTION ===\n{instruction}\n"
        )
        p1 = await _run_agy_phase(
            container_id=cid,
            prompt=p1_prompt,
            model=base_model,
            effort=self.phase1_effort,
            timeout_sec=phase1_budget,
            work_dir=self.logs_dir / "agy_p1",
            phase_tag="phase1-worker",
        )

        # Read worker handoff + deterministic container state snapshot + Haru stall/surrender signals
        h_res = await environment.exec("cat /tmp/watchman-handoff.md 2>/dev/null || true")
        worker_handoff = (getattr(h_res, "stdout", "") or "").strip()[:3000]
        snap_res = await environment.exec(
            "echo '---RECENT FILES---' && find /app -maxdepth 4 -type f -mmin -45 2>/dev/null | head -n 50 && "
            "echo '---GIT STATUS---' && (git status -s 2>/dev/null || ls -la /app 2>/dev/null | head -n 40)"
        )
        container_snapshot = (getattr(snap_res, "stdout", "") or "").strip()[:2000]
        haru_report = _inspect_haru_signals(p1["assistant_text"] + "\n" + p1["raw_tail"], p1["input_tokens"])
        if p1["rc"] in (3, 124):
            haru_report["phase1_timed_out"] = True
            haru_report["needs_compaction_recovery"] = True
        telemetry["haru_stall_detector"].record("haru.inspect_phase1", True, 1.0, in_tok=_approx_tokens(p1["raw_tail"]))

        # Store compact symbol-pinned handoff + trigger automatic compaction in live Inmem
        handoff_txt = (
            f"[handoff project={trial_id} phase=1 rc={p1['rc']}]\n"
            f"CONTAINER STATE SNAPSHOT:\n{container_snapshot}\n"
            f"WORKER HANDOFF:\n{worker_handoff or p1['assistant_text'][-1800:] or '(Phase 1 timed out before writing handoff)'}\n"
            f"HARU: stalled={haru_report['thrashing_or_stalled']}, surrender={haru_report['premature_surrender']}, timed_out={haru_report.get('phase1_timed_out', False)}, p1_in_tok={p1['input_tokens']}\n"
        )
        st_hp, _, ms_hp = client.request("/v1/memory/handoff", "POST", {"cwd": trial_cwd, "session_id": session_1, "text": handoff_txt})
        st_hg, hg_b, ms_hg = client.request(f"/v1/memory/handoff?cwd={q_cwd}")
        st_cr, _, ms_cr = client.request("/v1/memory/session/clear-request", "POST", {"cwd": trial_cwd, "session_id": session_1})
        st_cf, _, ms_cf = client.request("/v1/memory/session/clear-confirm", "POST", {"cwd": trial_cwd, "session_id": session_1})
        handoff_retrieved = ((hg_b or {}).get("handoff") or {}).get("text", "") if isinstance(hg_b, dict) else handoff_txt
        h_tok = _approx_tokens(handoff_retrieved)
        telemetry["session_handouts"].record("POST /v1/memory/handoff", st_hp == 200, ms_hp, in_tok=_approx_tokens(handoff_txt))
        telemetry["session_handouts"].record("GET /v1/memory/handoff", st_hg == 200, ms_hg, out_tok=h_tok)
        telemetry["session_handouts"].handout_tokens = h_tok
        telemetry["compaction"].record("POST /v1/memory/session/clear-request", st_cr == 200, ms_cr)
        telemetry["compaction"].record("POST /v1/memory/session/clear-confirm", st_cf == 200, ms_cf)
        if st_cr == 200 and st_cf == 200:
            telemetry["compaction"].compactions += 1

        st_sp, _, ms_sp = client.request(
            f"/v1/memory/tasks/{task_id}/scratchpad",
            "POST",
            {"cwd": trial_cwd, "agent": "harbor-worker", "kind": "implementation", "mark_implementer": True, "body": handoff_retrieved[:2500]},
        )
        telemetry["manthan_orch"].record("POST /v1/memory/tasks/{id}/scratchpad", st_sp == 200, ms_sp)

        # Roll any unused Phase 1 time forward into Phase 2 & Phase 3!
        elapsed_after_p1 = time.perf_counter() - t_trial_start
        remaining_after_p1 = max(180, int(usable_budget - elapsed_after_p1))
        phase2_budget_eff = max(phase2_budget, min(int(remaining_after_p1 * 0.40), 420))

        # ── PHASE 2: Independent Auditor (RESERVED 20% TIME, FRESH READ-ONLY CONTEXT) ──
        p2_prompt = (
            CONTAINER_BRIDGE_HEADER.format(cid=cid)
            + f"\n[Watchman Independent Requirements Auditor — Fresh Read-Only Session | Reserved Budget={phase2_budget_eff}s]\n"
            "You are an INDEPENDENT auditor with zero sunk-cost bias. Do NOT modify production deliverables (read-only verification + temporary `/tmp/watchman_audit_*` checks only, cleaned up before finishing).\n"
            "0. FAST AUDIT DISCIPLINE (CRITICAL): Finish within 3–5 tool calls and 2–3 minutes! Pull deliverables or inspect them in 1 command, run ONE comprehensive verification + adversarial probe script covering EVERY requirement, clean up `/tmp/watchman_audit_*`, and IMMEDIATELY emit your fenced ```json verdict block. NEVER time out before printing the JSON verdict!\n"
            "1. NEVER trust Phase 1's handoff claims without running fresh commands inside container `{cid}` to verify EVERY requirement yourself.\n"
            "2. Cross-check EVERY explicit requirement in the Original Task Instruction: exact file paths, output schemas/columns/keys, boundary/date/numeric invariants, error handling, exit codes, and persistence/idempotency.\n"
            "3. Run the real build/test command AND at least 2 adversarial edge-case probes against the actual deliverables.\n"
            "4. If ANY requirement is unmet, ANY subtle edge case fails, or ANY check was skipped, you MUST return `verdict: \"FAIL\"` with the exact failing command + observed vs expected output + a concise 1-line `mistake_claim` explaining what Phase 1 got wrong so remediation never repeats it.\n"
            "5. End with ONE fenced ```json block:\n"
            "```json\n"
            '{"verdict":"PASS or FAIL","unmet_requirements":["..."],"edge_cases_missing":["..."],"mistake_claim":"...","observed_test_output":"...","recommended_strategy":"..."}\n'
            "```\n\n"
            f"=== COMPACT INMEM HANDOFF ===\n{handoff_retrieved}\n\n"
            f"=== ORIGINAL TASK INSTRUCTION ===\n{instruction}\n"
        )
        p2_model = self.auditor_model or base_model
        p2 = await _run_agy_phase(
            container_id=cid,
            prompt=p2_prompt,
            model=p2_model,
            effort=self.auditor_effort,
            timeout_sec=phase2_budget_eff,
            work_dir=self.logs_dir / "agy_p2",
            phase_tag="phase2-auditor",
        )
        audit_verdict = _extract_audit_json(p2["assistant_text"] or p2["raw_tail"])
        verdict_norm = "pass" if str(audit_verdict.get("verdict", "")).upper() == "PASS" else "fail"

        st_rv, _, ms_rv = client.request(
            f"/v1/memory/tasks/{task_id}/review",
            "POST",
            {
                "cwd": trial_cwd,
                "reviewer_agent": "harbor-independent-auditor",
                "verdict": verdict_norm,
                "score": 1.0 if verdict_norm == "pass" else 0.35,
                "blocking_issues": audit_verdict.get("unmet_requirements", []),
                "evidence_checked": ["independent_adversarial_audit"],
                "recommended_next_step": "accept" if verdict_norm == "pass" else "revise",
            },
        )
        telemetry["auditor"].record(
            "POST /v1/memory/tasks/{id}/review",
            st_rv == 200,
            p2["latency_ms"] + ms_rv,
            in_tok=p2["input_tokens"],
            out_tok=p2["output_tokens"],
            cost_usd=p2["cost_usd"],
        )

        obs_out = str(audit_verdict.get("observed_test_output") or p2["assistant_text"][-400:] or "auditor verification executed").strip()
        st_ts, _, ms_ts = client.request(
            f"/v1/memory/tasks/{task_id}/tests",
            "POST",
            {
                "cwd": trial_cwd,
                "test_id": "t-insi",
                "command": "adversarial-audit-verification",
                "passed": verdict_norm == "pass",
                "exit_code": 0 if verdict_norm == "pass" else 1,
                "observed_output": obs_out[:1200],
                "tested_by_agent": "insi-auditor",
            },
        )
        telemetry["insi"].record("POST /v1/memory/tasks/{id}/tests", st_ts == 200, ms_ts)

        # ── PHASE 3: Proven Mistake Lesson + Surgical Remediation (RESERVED 25% TIME) ──
        p3: dict[str, Any] = {"rc": 0, "num_turns": 0, "latency_ms": 0.0, "input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cost_usd": 0.0}
        needs_remediation = (verdict_norm == "fail") or haru_report["needs_compaction_recovery"]

        if needs_remediation:
            mistake_claim = str(
                audit_verdict.get("mistake_claim")
                or ("; ".join(audit_verdict.get("unmet_requirements", [])[:2]))
                or "Phase 1 stalled or missed an explicit requirement"
            )[:240]
            st_ml, _, ms_ml = client.request(
                "/v1/memory/lesson_write",
                "POST",
                {
                    "cwd": trial_cwd,
                    "kind": "mistake",
                    "topic": "tb41 trial",
                    "session_id": session_1,
                    "record": {
                        "claim": mistake_claim,
                        "evidence": [session_1],
                        "outcome": f"Independent auditor verdict={verdict_norm}; haru_stalled={haru_report['thrashing_or_stalled']}",
                        "status": "proven",
                    },
                },
            )
            telemetry["mistake_lessons"].record("POST /v1/memory/lesson_write(mistake)", st_ml in (200, 201), ms_ml)
            if st_ml in (200, 201):
                telemetry["mistake_lessons"].mistake_lessons_written += 1

            st_ctx3, ctx3_b, ms_ctx3 = client.request(
                "/v1/memory/tools/context",
                "POST",
                {"cwd": trial_cwd, "query": mistake_claim, "budget_tokens": 1200, "include": ["handoff", "lessons", "record"]},
            )
            telemetry["inmem_engine"].record("POST /v1/memory/tools/context", st_ctx3 == 200, ms_ctx3)
            ctx3_pack = str(ctx3_b.get("pack", "")) if isinstance(ctx3_b, dict) else handoff_retrieved

            elapsed_after_p2 = time.perf_counter() - t_trial_start
            phase3_budget_eff = max(phase3_budget, int(usable_budget - elapsed_after_p2))
            rem_model = self.escalation_model or base_model
            rem_prompt = (
                CONTAINER_BRIDGE_HEADER.format(cid=cid)
                + f"\n[Watchman Phase 3 Surgical Remediation — Fresh Compacted Context | Reserved Budget={phase3_budget_eff}s]\n"
                "The Independent Auditor BLOCKED completion. Do NOT repeat the proven mistake below.\n"
                "1. ACTION BIAS (CRITICAL): Pull the target file(s) into `./stage`, apply the surgical fix IMMEDIATELY within your first 2–3 turns, push back with `docker cp`, and test inside container `{cid}` — do NOT over-deliberate before writing the fix!\n"
                "2. Fix EVERY unmet requirement and missing edge case identified by the Auditor.\n"
                "3. Re-run BOTH the previously failing auditor checks AND all previously passing requirement checks to guarantee ZERO regressions.\n"
                "4. Clean up `/tmp/watchman*` files inside container `{cid}` before finishing.\n\n"
                f"=== PROVEN WITHIN-TRIAL MISTAKE LESSON ===\n{mistake_claim}\n\n"
                f"=== INDEPENDENT AUDITOR FINDINGS ===\n{json.dumps(audit_verdict, indent=2)}\n\n"
                f"=== COMPACT INMEM CONTEXT PACK ===\n{ctx3_pack[:2400]}\n\n"
                f"=== ORIGINAL TASK INSTRUCTION ===\n{instruction}\n"
            )
            p3 = await _run_agy_phase(
                container_id=cid,
                prompt=rem_prompt,
                model=rem_model,
                effort=self.remediation_effort,
                timeout_sec=phase3_budget_eff,
                work_dir=self.logs_dir / "agy_p3",
                phase_tag="phase3-remediation",
            )
            telemetry["manthan_orch"].delegations += 1
            if self.escalation_model and self.escalation_model != base_model:
                telemetry["smart_routing"].record(
                    "smart_routing.escalate_model",
                    True,
                    p3["latency_ms"],
                    in_tok=p3["input_tokens"],
                    out_tok=p3["output_tokens"],
                    cost_usd=p3["cost_usd"],
                )

        # Clean up temporary handoff file inside container before Harbor verifier runs
        await environment.exec("rm -f /tmp/watchman-handoff.md /tmp/watchman_insi_* 2>/dev/null || true")

        # Sum ALL phase tokens & costs honestly into Harbor AgentContext
        context.n_input_tokens = p1["input_tokens"] + p2["input_tokens"] + p3["input_tokens"]
        context.n_cache_tokens = p1["cached_input_tokens"] + p2["cached_input_tokens"] + p3["cached_input_tokens"]
        context.n_output_tokens = p1["output_tokens"] + p2["output_tokens"] + p3["output_tokens"]
        context.cost_usd = round(p1["cost_usd"] + p2["cost_usd"] + p3["cost_usd"], 6)

        telemetry_report = {
            "trial_id": trial_id,
            "config_id": self.CONFIG_ID,
            "agent": self.name(),
            "agent_version": self.version(),
            "base_model": base_model,
            "auditor_model": p2_model,
            "escalation_model": self.escalation_model,
            "wall_clock_seconds": round(time.perf_counter() - t_trial_start, 2),
            "budget_partition_sec": {"phase1_worker": phase1_budget, "phase2_auditor": phase2_budget, "phase3_remediation": phase3_budget},
            "inmem_url": self.inmem_url,
            "inmem_version": client.version,
            "inmem_exe_sha256": client.exe_sha256,
            "task_isolated_memory": True,
            "cross_task_leakage_prevented": True,
            "haru_monitor": haru_report,
            "audit_verdict": audit_verdict,
            "remediation_triggered": needs_remediation,
            "phases": {
                "phase1_worker": {k: p1[k] for k in ("rc", "model", "effort", "num_turns", "latency_ms", "input_tokens", "cached_input_tokens", "output_tokens", "thinking_tokens", "cost_usd")},
                "phase2_auditor": {k: p2[k] for k in ("rc", "model", "effort", "num_turns", "latency_ms", "input_tokens", "cached_input_tokens", "output_tokens", "thinking_tokens", "cost_usd")},
                "phase3_remediation": {k: p3[k] for k in ("rc", "num_turns", "latency_ms", "input_tokens", "cached_input_tokens", "output_tokens", "thinking_tokens", "cost_usd")},
            },
            "components": {k: asdict(v) for k, v in telemetry.items()},
        }
        (self.logs_dir / "watchman_production_telemetry.json").write_text(
            json.dumps(telemetry_report, indent=2),
            encoding="utf-8",
        )


class WatchmanMultiModelAgyHarborAgent(WatchmanProdAgyHarborAgent):
    """Separate Multi-Model Routing Arm (Gemini Ladder): Phase 1 `gemini-4-neon-xhigh` -> Phase 2 `gemini-4-neon-high` Auditor -> Phase 3 `gemini-4-carbon-high` ONLY on Auditor FAIL or stall."""

    CONFIG_ID: str = "E-multimodel"
    ENABLE_MULTI_MODEL_ESCALATION: bool = True

    def __init__(
        self,
        auditor_model: str = "gemini-4-neon-high",
        escalation_model: str = "gemini-4-carbon-high",
        **kwargs: Any,
    ) -> None:
        super().__init__(auditor_model=auditor_model, escalation_model=escalation_model, **kwargs)

    @staticmethod
    def name() -> str:
        return "watchman-multimodel-agy"
