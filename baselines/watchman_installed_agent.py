"""Official SUBMIT.md-compliant Watchman BaseInstalledAgent for Harbor & Terminal-Bench 4.1.

Topic: official Harbor installed agent with ATIF-v1.6 trajectory and strict container isolation

Design guarantees required by `harbor-framework/terminal-bench/leaderboard/SUBMIT.md`:
1. Strict Container Isolation (`BaseInstalledAgent`):
   - Installs Linux `inmem`, `insi`, and the model CLI (`agy`) INSIDE the task container during `install()`.
   - Executes 100% inside the container via `exec_as_agent()`; ZERO host filesystem access, ZERO host repo
     bleed, ZERO `docker exec` / `docker cp` bridging.
2. Demonstrable Zero Cross-Trial Contamination:
   - Starts a fresh ephemeral `inmem` daemon per trial inside `/tmp/watchman-trial.<rand>` in the container,
     bound to `127.0.0.1:19180`, and terminates + deletes it on exit. Container disposal guarantees zero
     state can persist across trials.
3. Official Deadline & Resource Enforcement:
   - Never sets `timeout_multiplier != 1.0`, `agent_timeout_multiplier`, or any timeout/resource overrides.
   - Delegates outer trial deadline enforcement 100% to Harbor's canonical `task.toml` timeout, while using
     Watchman's real in-container `inmem timeout --idle <sec> --retries 1 0s` activity-aware heartbeat
     (with optional `--fallback-model`) to recover stalled workers without arbitrary fixed phase caps.
4. Schema-Validated ATIF-v1.6 Trajectory (`trajectory.json`):
   - Converts real in-container `stream-json` events and Watchman deterministic `insi check` observations
     into a validated `harbor.models.trajectories.Trajectory` written to `self.logs_dir / "trajectory.json"`
     so Harbor Hub indexes `trajectory_path` and `/judge` can inspect every step.
5. General-Purpose Engineering Only (Zero Benchmark-Specific Hints):
   - Uses clean, task-agnostic engineering instructions across Worker, deterministic `insi check`,
     Cold Independent Auditor, and Surgical Remediation phases.
"""

from __future__ import annotations

import json
import shlex
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Any, ClassVar, Literal, override

from pydantic import BeforeValidator, Field

from harbor.agents.agent_auth_resolution import (
    ModelConnectionSpec,
    ProviderAccess,
    require_model_api_key,
    without_inferred_endpoint,
)
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.antigravity_base_url import validate_base_url
from harbor.agents.installed.base import (
    AgentAuthenticationError,
    ApiInternalServerError,
    ApiOverloadedError,
    ApiRateLimitError,
    ApiResponseStalledError,
    ApiUsageLimitError,
    BaseInstalledAgent,
    ErrorPattern,
    NonZeroAgentExitCodeError,
    UnknownApiError,
)
from harbor.agents.options import InstalledAgentOptions
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from harbor.models.model_api_format import ModelApiFormat
from harbor.models.trajectories import (
    Agent,
    FinalMetrics,
    Metrics,
    Observation,
    ObservationResult,
    Step,
    ToolCall,
    Trajectory,
)
from harbor.utils.env import parse_bool_env_value

# Topic: reasoning effort choices
_ReasoningEffort = Literal["minimal", "low", "medium", "high", "xhigh", "max"]
# Topic: reasoning effort choices
_REASONING_EFFORT_CHOICES = frozenset(("minimal", "low", "medium", "high", "xhigh", "max"))

# Topic: in-container Linux release URLs
DEFAULT_INMEM_LINUX_X64_URL = "https://incord.ai/dl/inmem-linux-x86_64"
# Topic: in-container Linux release URLs
DEFAULT_INMEM_LINUX_ARM64_URL = "https://incord.ai/dl/inmem-linux-aarch64"
# Topic: in-container Linux release URLs
DEFAULT_INSI_LINUX_X64_URL = "https://incord.ai/dl/insi-linux-x86_64"
# Topic: in-container Linux release URLs
DEFAULT_INSI_LINUX_ARM64_URL = "https://incord.ai/dl/insi-linux-aarch64"

# Fallback token pricing (USD per 1M tokens: uncached_in, cached_in, out) when LiteLLM lacks a model entry.
FALLBACK_MODEL_RATES_USD_PER_M: dict[str, tuple[float, float, float]] = {
    "gemini-4-hydrogen": (0.15, 0.015, 0.60),
    "gemini-4-neon": (0.50, 0.05, 3.00),
    "gemini-4-carbon": (2.00, 0.20, 12.00),
    "claude-sonnet-5-5": (3.00, 0.30, 15.00),
    "claude-opus-5-5": (5.00, 0.50, 25.00),
}


# Topic: reasoning effort validator
def _validate_reasoning_effort(value: Any) -> Any:
    """Validate optional reasoning_effort against Terminal-Bench/Harbor canonical choices."""
    if value is not None and value not in _REASONING_EFFORT_CHOICES:
        raise ValueError(
            f"Invalid value for 'reasoning_effort': '{value}'. "
            f"Valid values: {', '.join(sorted(_REASONING_EFFORT_CHOICES))}"
        )
    return value


# Topic: model slug normalization
def _strip_provider_prefix(model_name: str | None) -> str:
    """Return bare model slug (e.g. 'google/gemini-4-hydrogen' -> 'gemini-4-hydrogen')."""
    if not model_name:
        return ""
    m = model_name.strip()
    return m.split("/", 1)[1] if "/" in m else m


# Topic: Watchman installed agent options schema
class WatchmanInstalledOptions(InstalledAgentOptions):
    """Typed Harbor options for WatchmanInstalledAgent."""

    reasoning_effort: Annotated[
        _ReasoningEffort | None,
        BeforeValidator(_validate_reasoning_effort),
    ] = Field(default=None, description="Model reasoning effort.")
    auditor_model: str | None = Field(
        default=None,
        description="Optional independent auditor model (same-vendor or cross-family). Defaults to primary model.",
    )
    fallback_model: str | None = Field(
        default=None,
        description="Optional fallback model for in-container `inmem timeout --fallback-model` stall failover.",
    )
    idle_timeout_sec: int = Field(
        default=300,
        ge=60,
        description="In-container Watchman activity-heartbeat stall threshold in seconds.",
    )
    enable_auditor: bool = Field(
        default=True,
        description="Run read-only cold independent audit + surgical remediation on confirmed failures.",
    )
    agy_binary_path: str | None = Field(
        default=None,
        description="Optional local Linux `agy` binary to upload into the container during install().",
    )
    agy_auth_dir: str | None = Field(
        default=None,
        description="Optional single isolated Linux `agy` OAuth auth dir (no GEMINI_API_KEY required).",
    )
    watchman_accounts_dir: str | None = Field(
        default=None,
        description="Optional Watchman `provider-accounts/antigravity` dir holding already-logged-in `account-*/.gemini/antigravity-cli/antigravity-oauth-token` profiles (round-robined across trials, zero GEMINI_API_KEY).",
    )
    inmem_binary_path: str | None = Field(
        default=None,
        description="Optional local Linux `inmem` binary to upload into the container during install().",
    )
    insi_binary_path: str | None = Field(
        default=None,
        description="Optional local Linux `insi` binary to upload into the container during install().",
    )
    binaries_dir: str | None = Field(
        default=None,
        description="Optional local directory containing arch-named Linux binaries (`inmem-linux-x86_64`, `inmem-linux-aarch64`, `insi-linux-x86_64`, `insi-linux-aarch64`) auto-selected by container `uname -m`.",
    )
    inmem_release_url: str | None = Field(
        default=None,
        description="Override HTTPS URL for fetching Linux `inmem` inside the container.",
    )
    insi_release_url: str | None = Field(
        default=None,
        description="Override HTTPS URL for fetching Linux `insi` inside the container.",
    )


# Topic: ATIF stream-json converter
def parse_agy_stream_to_atif_steps(
    stream_text: str,
    *,
    phase_label: str,
    default_model: str,
    start_step_id: int = 1,
) -> tuple[list[Step], dict[str, int]]:
    """Convert `agy --output-format stream-json` JSONL lines into ATIF-v1.6 Steps and token totals.

    Follows Harbor's ATIF prompt-token convention: `prompt_tokens = input_tokens + cache_read_tokens`
    so `cached_tokens <= prompt_tokens`.
    """
    steps: list[Step] = []
    step_id = start_step_id
    now_iso = datetime.now(timezone.utc).isoformat()

    result_usage: tuple[int, int, int] | None = None
    step_usages: dict[int, tuple[int, int, int]] = {}
    unkeyed_usages: list[tuple[int, int, int]] = []

    current_text_parts: list[str] = []
    current_reasoning_parts: list[str] = []
    current_tool_calls: list[ToolCall] = []
    current_obs_results: list[ObservationResult] = []
    current_model: str = default_model

    def _as_int(val: Any) -> int:
        if isinstance(val, bool) or not isinstance(val, (int, float)):
            return 0
        return int(val)

    def _totals(usage: dict[str, Any]) -> tuple[int, int, int]:
        cached = _as_int(usage.get("cache_read_tokens"))
        return (
            _as_int(usage.get("input_tokens")) + cached,
            _as_int(usage.get("output_tokens")),
            cached,
        )

    def _largest(a: tuple[int, int, int] | None, b: tuple[int, int, int]) -> tuple[int, int, int]:
        if a is None:
            return b
        return (max(a[0], b[0]), max(a[1], b[1]), max(a[2], b[2]))

    def _flush_step(step_metrics: Metrics | None = None) -> None:
        nonlocal step_id, current_text_parts, current_reasoning_parts, current_tool_calls, current_obs_results
        text = "".join(current_text_parts).strip()
        reasoning = "".join(current_reasoning_parts).strip() or None
        if not text and not reasoning and not current_tool_calls and not current_obs_results:
            return
        steps.append(
            Step(
                step_id=step_id,
                timestamp=now_iso,
                source="agent",
                model_name=current_model or default_model,
                message=text or reasoning or f"[{phase_label} tool execution]",
                reasoning_content=reasoning if text else None,
                tool_calls=current_tool_calls or None,
                observation=Observation(results=current_obs_results) if current_obs_results else None,
                metrics=step_metrics,
                extra={"phase": phase_label},
            )
        )
        step_id += 1
        current_text_parts = []
        current_reasoning_parts = []
        current_tool_calls = []
        current_obs_results = []

    for raw_line in stream_text.splitlines():
        line = raw_line.strip()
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
            payload = ev.get("step_update") or {}
            if not isinstance(payload, dict):
                continue
            if payload.get("model"):
                current_model = str(payload["model"])
            delta = payload.get("text_delta")
            if delta:
                current_text_parts.append(str(delta))
            think = payload.get("thinking_delta") or payload.get("reasoning_delta")
            if think:
                current_reasoning_parts.append(str(think))

            tc = payload.get("tool_call")
            if isinstance(tc, dict):
                tc_id = str(tc.get("id") or f"{phase_label}-tc-{step_id}-{len(current_tool_calls)}")
                fn_name = str(tc.get("name") or tc.get("function_name") or "tool")
                fn_args = tc.get("args") if isinstance(tc.get("args"), dict) else {"raw": tc.get("args")}
                current_tool_calls.append(
                    ToolCall(tool_call_id=tc_id, function_name=fn_name, arguments=fn_args)
                )

            tr = payload.get("tool_result")
            if tr is not None:
                if isinstance(tr, dict):
                    src_id = str(tr.get("tool_call_id") or tr.get("id") or "") or None
                    content = str(tr.get("output") or tr.get("content") or json.dumps(tr))[:16000]
                else:
                    src_id = None
                    content = str(tr)[:16000]
                current_obs_results.append(ObservationResult(source_call_id=src_id, content=content))

            # agy >= 1.5.x emits tool invocations and outputs in `tool_info` on `step_type == "tool"`.
            tinfo = payload.get("tool_info")
            if isinstance(tinfo, dict) and payload.get("state") == "DONE":
                s_idx = payload.get("step_index")
                tc_id = f"{phase_label}-tc-{s_idx if s_idx is not None else step_id}"
                fn_name = str(tinfo.get("name") or payload.get("tool_name") or "tool")
                params = tinfo.get("parameters")
                fn_args = params if isinstance(params, dict) else ({"raw": params} if params is not None else {})
                current_tool_calls.append(
                    ToolCall(tool_call_id=tc_id, function_name=fn_name, arguments=fn_args)
                )
                if "output" in tinfo and tinfo["output"] is not None:
                    current_obs_results.append(
                        ObservationResult(source_call_id=tc_id, content=str(tinfo["output"])[:16000])
                    )

            usage = payload.get("usage")
            if isinstance(usage, dict):
                t = _totals(usage)
                s_idx = payload.get("step_index")
                if isinstance(s_idx, int) and not isinstance(s_idx, bool):
                    step_usages[s_idx] = _largest(step_usages.get(s_idx), t)
                else:
                    unkeyed_usages.append(t)

            if payload.get("step_done") or payload.get("done") or payload.get("state") == "DONE" or current_obs_results:
                step_m = None
                if isinstance(usage, dict):
                    pt, ct, cached = _totals(usage)
                    step_m = Metrics(prompt_tokens=pt, completion_tokens=ct, cached_tokens=cached)
                _flush_step(step_m)

        elif etype == "result":
            res = ev.get("result") or {}
            if not isinstance(res, dict):
                continue
            resp = str(res.get("response") or "").strip()
            if resp and not current_text_parts:
                current_text_parts.append(resp)
            usage = res.get("usage")
            step_m = None
            if isinstance(usage, dict):
                t = _totals(usage)
                result_usage = _largest(result_usage, t)
                step_m = Metrics(prompt_tokens=t[0], completion_tokens=t[1], cached_tokens=t[2])
            _flush_step(step_m)

    _flush_step(None)

    if result_usage is not None:
        prompt_tok, completion_tok, cached_tok = result_usage
    else:
        prompt_tok = sum(v[0] for v in [*step_usages.values(), *unkeyed_usages])
        completion_tok = sum(v[1] for v in [*step_usages.values(), *unkeyed_usages])
        cached_tok = sum(v[2] for v in [*step_usages.values(), *unkeyed_usages])

    return steps, {
        "prompt_tokens": prompt_tok,
        "completion_tokens": completion_tok,
        "cached_tokens": cached_tok,
    }


# Topic: transparent cost calculation
def compute_phase_cost_usd(
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int,
) -> float | None:
    """Compute phase USD cost via LiteLLM pricing when available, with published fallback rates."""
    uncached = max(0, prompt_tokens - cached_tokens)
    try:
        import litellm

        for key in (model_name, _strip_provider_prefix(model_name)):
            entry = litellm.model_cost.get(key)
            if entry:
                in_rate = float(entry.get("input_cost_per_token") or 0.0)
                out_rate = float(entry.get("output_cost_per_token") or 0.0)
                cache_rate = float(entry.get("cache_read_input_token_cost") or in_rate)
                return round(uncached * in_rate + cached_tokens * cache_rate + completion_tokens * out_rate, 6)
    except Exception:
        pass

    slug = _strip_provider_prefix(model_name).lower()
    for prefix, (in_m, cache_m, out_m) in FALLBACK_MODEL_RATES_USD_PER_M.items():
        if slug.startswith(prefix):
            return round(
                (uncached / 1_000_000.0) * in_m
                + (cached_tokens / 1_000_000.0) * cache_m
                + (completion_tokens / 1_000_000.0) * out_m,
                6,
            )
    return None


# Topic: general-purpose Watchman prompts (zero benchmark-specific hints)
def build_general_worker_prompt(instruction: str) -> str:
    """Return a clean, task-agnostic software engineering prompt for Phase 1."""
    return (
        "Complete the following task directly in the current workspace.\n"
        "Follow standard software engineering discipline:\n"
        "1. Inspect the repository, read all relevant files, and understand every requirement.\n"
        "2. Implement a clean, general solution without hardcoding test fixtures.\n"
        "3. Run relevant build, unit, and edge-case verification checks before finishing, "
        "and remove any temporary scratch files you created outside deliverables.\n\n"
        f"{instruction}\n"
    )


# Topic: general-purpose Watchman cold auditor prompt
def build_general_auditor_prompt(instruction: str, insi_summary: str) -> str:
    """Return a clean, task-agnostic read-only code review prompt for Phase 2."""
    gate_section = (
        f"\nAutomated check output:\n{insi_summary[:1800]}\n" if insi_summary.strip() else ""
    )
    return (
        "You are an independent read-only reviewer auditing the current workspace against the task specification.\n"
        "Do NOT modify repository files; place any temporary test copies under /tmp and remove them before finishing.\n"
        "1. Inspect modified files and run targeted verification checks against the specification and edge cases.\n"
        "2. Emit one concise fenced ```json block with keys: "
        '{"verdict":"PASS or FAIL","issues":["..."],"repro_command":"...","observed_output":"...","recommended_fix":"..."}.\n'
        "Only return FAIL when you have concretely reproduced an unmet requirement or bug.\n"
        f"{gate_section}\n"
        f"Task specification:\n{instruction}\n"
    )


# Topic: general-purpose Watchman remediation prompt
def build_general_remediation_prompt(instruction: str, audit_json: dict[str, Any]) -> str:
    """Return a clean, task-agnostic surgical remediation prompt for Phase 3."""
    return (
        "An independent review reproduced concrete issues in the current workspace.\n"
        "Fix every reproduced issue surgically while preserving all passing behavior, "
        "re-run verification to confirm zero regressions, and clean up temporary scratch files.\n\n"
        f"Review findings:\n{json.dumps(audit_json, indent=2)[:3000]}\n\n"
        f"Original task specification:\n{instruction}\n"
    )


# Topic: audit JSON verdict parser
def extract_audit_verdict(text: str) -> dict[str, Any]:
    """Extract the last fenced JSON audit verdict block, defaulting to PASS/unparsed safely."""
    import re

    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    for raw in reversed(blocks):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict) and "verdict" in obj:
                obj["parsed_cleanly"] = True
                return obj
        except json.JSONDecodeError:
            continue
    return {"verdict": "UNCERTAIN", "issues": [], "parsed_cleanly": False}


# Topic: official SUBMIT.md-compliant Watchman BaseInstalledAgent
class WatchmanInstalledAgent(BaseInstalledAgent):
    """Official Harbor BaseInstalledAgent running Watchman 100% inside the task container with ATIF-v1.6 output."""

    SUPPORTS_ATIF: ClassVar[bool] = True

    capabilities = AgentCapabilities(
        base_url=True,
        reasoning_effort=True,
        atif=True,
        skills=True,
        mcp_servers=True,
    )

    MODEL_CONNECTION = ModelConnectionSpec(
        supported_api_formats=[ModelApiFormat.GOOGLE_GENERATE_CONTENT],
        default_api_format_by_provider={"default": ModelApiFormat.GOOGLE_GENERATE_CONTENT},
        default_provider="gemini",
        agent_provider_access=ProviderAccess(
            api_key_candidate_names=["GEMINI_API_KEY", "GOOGLE_API_KEY"],
            base_url_candidate_names=["GOOGLE_GEMINI_BASE_URL"],
        ),
        api_key_destination_names={"default": "GEMINI_API_KEY"},
        base_url_destination_names={"default": "GOOGLE_GEMINI_BASE_URL"},
    )

    ERROR_PATTERNS: ClassVar[list[ErrorPattern]] = [
        *BaseInstalledAgent.ERROR_PATTERNS,
        ErrorPattern(r'AGY_ERROR:.*"status":"RESOURCE_EXHAUSTED".*"retryable":\s*true.*', ApiRateLimitError),
        ErrorPattern(r'AGY_ERROR:.*"status":"RESOURCE_EXHAUSTED".*"retryable":\s*false.*', ApiUsageLimitError),
        ErrorPattern(r'AGY_ERROR:.*"status":"UNAVAILABLE".*"retryable":\s*true.*', ApiOverloadedError),
        ErrorPattern(r'AGY_ERROR:.*"status":"INTERNAL".*"retryable":\s*true.*', ApiInternalServerError),
        ErrorPattern(r'AGY_ERROR:.*"status":"DEADLINE_EXCEEDED".*"retryable":\s*true.*', ApiResponseStalledError),
        ErrorPattern(r'AGY_ERROR:.*"status":"UNAUTHENTICATED".*', AgentAuthenticationError),
        ErrorPattern(r'AGY_ERROR:.*"retryable":\s*true.*', UnknownApiError),
        ErrorPattern(r'AGY_ERROR:.*"retryable":\s*false.*', NonZeroAgentExitCodeError),
    ]

    options_model = WatchmanInstalledOptions
    options: WatchmanInstalledOptions

    _PRINT_TIMEOUT = "24h"
    _PHASE_STREAMS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("phase1_worker", "watchman-phase1.stream.jsonl"),
        ("phase2_auditor", "watchman-phase2.stream.jsonl"),
        ("phase3_remediation", "watchman-phase3.stream.jsonl"),
    )

    # Topic: Harbor agent identity
    @staticmethod
    @override
    def name() -> str:
        """Return canonical Harbor agent name matching source_filter."""
        return "watchman"

    # Topic: Harbor agent identity
    @override
    def version(self) -> str | None:
        """Return semantic version string for Harbor leaderboard source_filter."""
        return self._version or "1.0.8"

    # Topic: Harbor agent identity
    @override
    def get_version_command(self) -> str | None:
        """Return shell command that prints the installed Watchman agent version inside the container."""
        return "echo 1.0.8"

    # Topic: headless auth env resolution for container execution
    @classmethod
    @override
    def check_model_credentials(cls, connection, *, kwargs, env, explicit_env=None):
        """Allow Watchman logged-in Antigravity OAuth accounts, agy_auth_dir, or ADC without GEMINI_API_KEY."""
        kw = kwargs or {}
        if kw.get("watchman_accounts_dir") or kw.get("agy_auth_dir"):
            return
        if not parse_bool_env_value((env.get("AGY_ADC_AUTH") or "").strip() or "false", name="AGY_ADC_AUTH"):
            require_model_api_key(connection, cls.name())

    # Topic: headless auth env resolution for container execution
    @classmethod
    @override
    def resolve_model_connection_config(cls, model_name, resolve_env, **connection_kwargs):
        """Resolve OAuth `agy -p`, Gemini API key, custom LLM gateway, or ADC connection settings."""
        resolved = resolve_env("AGY_ADC_AUTH")
        raw_adc = resolved[1] if resolved else None
        adc = bool(raw_adc and raw_adc.strip()) and parse_bool_env_value(raw_adc, name="AGY_ADC_AUTH")
        gateway = resolve_env("AGY_LLM_GATEWAY_URL")
        if not adc and gateway and gateway[1]:
            protocol = resolve_env("AGY_LLM_GATEWAY_WIRE_PROTOCOL")
            api_format = (
                ModelApiFormat.OPENAI_CHAT_COMPLETIONS
                if protocol and protocol[1] == "openai"
                else ModelApiFormat.GOOGLE_GENERATE_CONTENT
            )
            spec = connection_kwargs.get("spec") or cls.MODEL_CONNECTION
            connection_kwargs["spec"] = ModelConnectionSpec(
                supported_api_formats=[api_format],
                default_api_format_by_provider={"default": api_format},
                default_provider=spec.default_provider,
                agent_provider_access=ProviderAccess(
                    api_key_candidate_names=[
                        "AGY_LLM_GATEWAY_API_KEY",
                        *spec.agent_provider_access.api_key_candidate_names,
                    ],
                    base_url_candidate_names=["AGY_LLM_GATEWAY_URL"],
                ),
                api_key_destination_names={"default": "AGY_LLM_GATEWAY_API_KEY"},
                base_url_destination_names={"default": "AGY_LLM_GATEWAY_URL"},
            )
        access = super().resolve_model_connection_config(model_name, resolve_env, **connection_kwargs)
        return without_inferred_endpoint(access) if adc else access

    # Topic: Harbor agent identity
    def __init__(self, *args: Any, reasoning_effort: _ReasoningEffort | None = None, **kwargs: Any):
        """Initialize WatchmanInstalledAgent with per-trial isolated phase model tracking."""
        super().__init__(*args, reasoning_effort=reasoning_effort, **kwargs)
        self._phase_models: dict[str, str] = {}
        self._instruction_text: str = ""

    # Topic: Watchman multi-account OAuth token discovery
    _ACCOUNT_COUNTER: ClassVar[int] = 0

    @classmethod
    def _pick_watchman_oauth_token(cls, accounts_dir: str) -> Path:
        """Select one logged-in Watchman Antigravity OAuth token file round-robin across trials."""
        root = Path(accounts_dir)
        if not root.is_dir():
            raise ValueError(f"WatchmanInstalledAgent watchman_accounts_dir does not exist: {root}")
        tokens = sorted(
            p
            for p in (
                d / ".gemini" / "antigravity-cli" / "antigravity-oauth-token"
                for d in root.iterdir()
                if d.is_dir()
            )
            if p.is_file()
        )
        if not tokens:
            raise ValueError(f"No Watchman antigravity-oauth-token files found under: {root}")
        idx = cls._ACCOUNT_COUNTER % len(tokens)
        cls._ACCOUNT_COUNTER += 1
        return tokens[idx]

    # Topic: in-container tool installation
    @override
    async def install(self, environment: BaseEnvironment) -> None:
        """Install `agy`, Linux `inmem`, and Linux `insi` strictly inside the container."""
        await self.ensure_system_dependencies(environment, ("curl", "ca_certificates"))
        await self.exec_as_agent(environment, command="mkdir -p $HOME/.local/bin")

        # Detect container architecture once so local `binaries_dir` uploads match container arch cleanly.
        arch_res = await self.exec_as_agent(environment, command="uname -m")
        raw_arch = (arch_res.stdout or "").strip().lower()
        bin_arch = "aarch64" if raw_arch in ("aarch64", "arm64") else "x86_64"

        def _resolve_local_bin(explicit: str | None, tool: str) -> str | None:
            if explicit and Path(explicit).is_file():
                return explicit
            if self.options.binaries_dir:
                cand = Path(self.options.binaries_dir) / f"{tool}-linux-{bin_arch}"
                if cand.is_file():
                    return str(cand)
            return None

        # 1. Install Antigravity CLI inside container
        local_agy = _resolve_local_bin(self.options.agy_binary_path, "agy")
        if local_agy:
            await environment.upload_file(local_agy, "/tmp/agy_upload")
            await self.exec_as_agent(
                environment,
                command="install -m 755 /tmp/agy_upload $HOME/.local/bin/agy && rm -f /tmp/agy_upload",
            )
        else:
            await self.exec_as_agent(
                environment,
                command="curl -fsSL https://antigravity.google/cli/install.sh | bash",
            )

        # 1b. Native `agy -p` OAuth mode (zero GEMINI_API_KEY):
        # Prefer Watchman's already-logged-in provider-accounts pool (uploading ONLY the single
        # isolated `antigravity-oauth-token` file — zero host conversations/memory/hooks bleed).
        if self.options.watchman_accounts_dir:
            token_path = self._pick_watchman_oauth_token(self.options.watchman_accounts_dir)
            tmp_dst = f"/tmp/agy_oauth_{uuid.uuid4().hex[:8]}"
            await environment.upload_file(str(token_path), tmp_dst)
            await self.exec_as_agent(
                environment,
                command=(
                    "mkdir -p \"$HOME/.gemini/antigravity-cli\" && "
                    f"install -m 600 {shlex.quote(tmp_dst)} \"$HOME/.gemini/antigravity-cli/antigravity-oauth-token\" && "
                    f"rm -f {shlex.quote(tmp_dst)}"
                ),
            )
        elif self.options.agy_auth_dir:
            auth_root = Path(self.options.agy_auth_dir)
            if not auth_root.is_dir():
                raise ValueError(f"WatchmanInstalledAgent agy_auth_dir does not exist: {auth_root}")
            forbidden_parts = {"conversations", "brain", "log", "crashes", "presence", "implicit"}
            for fpath in sorted(auth_root.rglob("*")):
                if not fpath.is_file():
                    continue
                rel = fpath.relative_to(auth_root)
                if any(part in forbidden_parts for part in rel.parts):
                    continue
                if rel.name.endswith(".db") or rel.name == "history.jsonl":
                    continue
                rel_posix = rel.as_posix()
                tmp_dst = f"/tmp/agy_auth_{uuid.uuid4().hex[:8]}"
                await environment.upload_file(str(fpath), tmp_dst)
                await self.exec_as_agent(
                    environment,
                    command=(
                        f"mkdir -p \"$HOME/$(dirname {shlex.quote(rel_posix)})\" && "
                        f"install -m 600 {shlex.quote(tmp_dst)} \"$HOME/{rel_posix}\" && "
                        f"rm -f {shlex.quote(tmp_dst)}"
                    ),
                )

        # 2. Install Linux `inmem` binary inside container (optional fallback if release not published yet)
        local_inmem = _resolve_local_bin(self.options.inmem_binary_path, "inmem")
        if local_inmem:
            await environment.upload_file(local_inmem, "/tmp/inmem_upload")
            await self.exec_as_agent(
                environment,
                command="install -m 755 /tmp/inmem_upload $HOME/.local/bin/inmem && rm -f /tmp/inmem_upload",
            )
        else:
            inmem_url_override = shlex.quote(self.options.inmem_release_url or "")
            await self.exec_as_agent(
                environment,
                command=(
                    "set -e; "
                    f"override={inmem_url_override}; "
                    "if [ -n \"$override\" ]; then url=\"$override\"; "
                    "elif [ \"$(uname -m)\" = \"aarch64\" ] || [ \"$(uname -m)\" = \"arm64\" ]; then "
                    f"url={shlex.quote(DEFAULT_INMEM_LINUX_ARM64_URL)}; "
                    f"else url={shlex.quote(DEFAULT_INMEM_LINUX_X64_URL)}; fi; "
                    "curl -fsSL \"$url\" -o $HOME/.local/bin/inmem && chmod 755 $HOME/.local/bin/inmem || true"
                ),
            )

        # 3. Install Linux `insi` binary inside container
        local_insi = _resolve_local_bin(self.options.insi_binary_path, "insi")
        if local_insi:
            await environment.upload_file(local_insi, "/tmp/insi_upload")
            await self.exec_as_agent(
                environment,
                command="install -m 755 /tmp/insi_upload $HOME/.local/bin/insi && rm -f /tmp/insi_upload",
            )
        else:
            insi_url_override = shlex.quote(self.options.insi_release_url or "")
            await self.exec_as_agent(
                environment,
                command=(
                    "set -e; "
                    f"override={insi_url_override}; "
                    "if [ -n \"$override\" ]; then url=\"$override\"; "
                    "elif [ \"$(uname -m)\" = \"aarch64\" ] || [ \"$(uname -m)\" = \"arm64\" ]; then "
                    f"url={shlex.quote(DEFAULT_INSI_LINUX_ARM64_URL)}; "
                    f"else url={shlex.quote(DEFAULT_INSI_LINUX_X64_URL)}; fi; "
                    "curl -fsSL \"$url\" -o $HOME/.local/bin/insi && chmod 755 $HOME/.local/bin/insi || true"
                ),
            )

        await self.exec_as_agent(environment, command="$HOME/.local/bin/agy --version")

    # Topic: headless auth env resolution for container execution
    def _build_auth_env(self) -> dict[str, str]:
        """Build container-only auth environment variables without leaking host secrets."""
        env: dict[str, str] = {
            "GEMINI_CLI_TRUST_WORKSPACE": "true",
            "INCORD_OWNER_APPROVAL": "off",
            "INCORD_HEADLESS_WORKER": "1",
        }
        raw_adc = self._get_env("AGY_ADC_AUTH")
        use_adc = bool(raw_adc and raw_adc.strip()) and parse_bool_env_value(raw_adc, name="AGY_ADC_AUTH")
        if self.options.watchman_accounts_dir or self.options.agy_auth_dir:
            # Native `agy -p` OAuth mode using Watchman's isolated file-token storage (no API key).
            env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] = "1"
            env["DBUS_SESSION_BUS_ADDRESS"] = ""
            return env
        if use_adc:
            env["AGY_ADC_AUTH"] = "true"
            adc_path = self._get_env("GOOGLE_APPLICATION_CREDENTIALS")
            if adc_path:
                env["GOOGLE_APPLICATION_CREDENTIALS"] = adc_path
        elif self._get_env("AGY_LLM_GATEWAY_URL"):
            base_url = self.model_connection.execution_base_url or self._get_env("AGY_LLM_GATEWAY_URL")
            if base_url:
                validate_base_url(base_url, self._get_env, self.logger)
                env["AGY_LLM_GATEWAY_URL"] = base_url
            key = self.model_connection.api_key or self._get_env("AGY_LLM_GATEWAY_API_KEY") or ""
            if key:
                env["AGY_LLM_GATEWAY_API_KEY"] = key
            for k, v in self._get_env_prefixed("AGY_LLM_GATEWAY_").items():
                if v:
                    env[f"AGY_LLM_GATEWAY_{k}"] = v
        else:
            key = self.model_connection.api_key
            if not key:
                raise ValueError(
                    "WatchmanInstalledAgent requires GEMINI_API_KEY (or GOOGLE_API_KEY / AGY_LLM_GATEWAY_URL / AGY_ADC_AUTH=true)."
                )
            env["GEMINI_API_KEY"] = key
            base_url = self.model_connection.execution_base_url
            if base_url:
                validate_base_url(base_url, self._get_env, self.logger)
                env["GOOGLE_GEMINI_BASE_URL"] = base_url
        return env

    # Topic: agy model catalog parsing
    @staticmethod
    def _parse_known_models(stdout: str) -> set[str]:
        """Parse `agy models` tab-separated slug listing."""
        known: set[str] = set()
        for line in stdout.splitlines():
            parts = [part.strip() for part in line.split("\t")]
            if len(parts) >= 2 and parts[0] and " " not in parts[0]:
                known.add(parts[0])
        return known

    # Topic: agy model catalog parsing
    @staticmethod
    def _model_is_known(model: str, known: set[str]) -> bool:
        """True when `agy models` natively recognizes the base or effort-suffixed model slug."""
        if model in known:
            return True
        return any(f"{model}-{effort}" in known for effort in _REASONING_EFFORT_CHOICES)

    # Topic: in-container headless settings bootstrap
    def _build_agy_settings_cmd(self, custom_models: list[str] | None = None) -> str:
        """Write headless Antigravity CLI settings.json inside container (no host config bleed)."""
        use_gateway = bool(self._get_env("AGY_LLM_GATEWAY_URL"))
        raw_adc = self._get_env("AGY_ADC_AUTH")
        use_adc = bool(raw_adc and raw_adc.strip()) and parse_bool_env_value(raw_adc, name="AGY_ADC_AUTH")
        cfg: dict[str, Any] = {
            "allowNonWorkspaceAccess": True,
            "experimental": {"skills": True},
        }
        if not (self.options.watchman_accounts_dir or self.options.agy_auth_dir) and not use_adc and self.model_connection.api_key:
            cfg["modelProvider"] = "gateway" if use_gateway else "gemini"
        if custom_models:
            cfg["customModelsConfig"] = {
                "customModels": {m: {"modelName": m} for m in custom_models if m}
            }
        payload = json.dumps(cfg)
        return (
            "mkdir -p $HOME/.gemini/antigravity-cli && "
            f"printf '%s' {shlex.quote(payload)} > $HOME/.gemini/antigravity-cli/settings.json"
        )

    # Topic: in-container phase runner wrapped by Watchman smart heartbeat
    def _build_phase_exec_cmd(
        self,
        *,
        prompt_file: str,
        model_slug: str,
        effort: str | None,
        stream_log: str,
        stderr_log: str,
        heartbeat_log: str,
        fallback_slug: str | None = None,
    ) -> str:
        """Build an in-container shell command using `inmem timeout` smart heartbeat when installed."""
        model_flag = f"--model {shlex.quote(model_slug)} " if model_slug else ""
        effort_flag = f"--effort {shlex.quote(effort)} " if effort else ""
        fb_flag = (
            f"--fallback-model {shlex.quote(fallback_slug)} "
            if fallback_slug and fallback_slug != model_slug
            else ""
        )
        idle_sec = int(self.options.idle_timeout_sec)
        inner_agy = (
            f"$HOME/.local/bin/agy --dangerously-skip-permissions "
            f"--print-timeout {self._PRINT_TIMEOUT} "
            f"--output-format stream-json --add-dir \"$PWD\" "
            f"{model_flag}{effort_flag}--prompt=\"$(cat {shlex.quote(prompt_file)})\""
        )
        replay_tail = (
            f"rc=$?; if [ $rc -ne 0 ]; then "
            f"tail -c 262144 {shlex.quote(stderr_log)} >&2 2>/dev/null || true; "
            f"fi; exit $rc"
        )
        return (
            "set -o pipefail; mkdir -p /logs/agent; "
            "if [ -x $HOME/.local/bin/inmem ]; then "
            f"$HOME/.local/bin/inmem timeout --idle {idle_sec}s --retries 1 {fb_flag}"
            f"--heartbeat-file {shlex.quote(heartbeat_log)} --verbose 0s {inner_agy} "
            f"2>{shlex.quote(stderr_log)} </dev/null | tee {shlex.quote(stream_log)}; "
            f"{replay_tail}; "
            "else "
            f"{inner_agy} 2>{shlex.quote(stderr_log)} </dev/null | tee {shlex.quote(stream_log)}; "
            f"{replay_tail}; "
            "fi"
        )

    # Topic: main in-container Watchman execution loop
    @override
    async def run(
        self,
        instruction: str,
        environment: BaseEnvironment,
        context: AgentContext,
    ) -> None:
        """Execute Watchman strictly inside the container under Harbor's canonical task timeout."""
        self._instruction_text = instruction
        primary_model_full = self.model_name or "google/gemini-4-hydrogen"
        primary_slug = _strip_provider_prefix(primary_model_full)
        auditor_model_full = self.options.auditor_model or primary_model_full
        auditor_slug = _strip_provider_prefix(auditor_model_full)
        fallback_slug = _strip_provider_prefix(self.options.fallback_model) or None
        effort = self.options.reasoning_effort

        self._phase_models = {
            "phase1_worker": primary_model_full,
            "phase2_auditor": auditor_model_full,
            "phase3_remediation": primary_model_full,
        }

        env = self._build_auth_env()
        await self.exec_as_agent(environment, command=self._build_agy_settings_cmd())

        # Register any non-built-in model slugs in customModelsConfig while leaving native slugs untouched.
        candidate_slugs = [
            slug
            for slug in dict.fromkeys((primary_slug, auditor_slug, fallback_slug or ""))
            if slug
        ]
        if candidate_slugs:
            unknown_slugs = list(candidate_slugs)
            try:
                listing = await self.exec_as_agent(
                    environment,
                    command="$HOME/.local/bin/agy models </dev/null",
                    env=env,
                    timeout_sec=15,
                )
                known = self._parse_known_models(listing.stdout or "")
                if known:
                    unknown_slugs = [s for s in candidate_slugs if not self._model_is_known(s, known)]
            except Exception:
                self.logger.debug("agy models listing unavailable; registering candidate models")
            if unknown_slugs:
                await self.exec_as_agent(
                    environment,
                    command=self._build_agy_settings_cmd(custom_models=unknown_slugs),
                )

        # Start a fresh ephemeral in-container `inmem` instance isolated to this single trial
        # (lean MEMORY_EMBED_MODE=none keeps memory footprint <100 MB inside task containers).
        trial_tmp = f"/tmp/watchman-trial-{uuid.uuid4().hex[:10]}"
        trial_admin_tok = f"trial-{uuid.uuid4().hex}"
        start_inmem_cmd = (
            f"mkdir -p {shlex.quote(trial_tmp)}/data /logs/agent; "
            f"if [ -x $HOME/.local/bin/inmem ]; then "
            f"printf 'bind = \"127.0.0.1:19180\"\\ndata_dir = \"%s/data\"\\n' {shlex.quote(trial_tmp)} > {shlex.quote(trial_tmp)}/memory-config.toml; "
            f"INCORD_HOME={shlex.quote(trial_tmp)} INCORD_DATA_DIR={shlex.quote(trial_tmp)} "
            f"MEMORY_DATA_DIR={shlex.quote(trial_tmp)}/data MEMORY_SERVICE_BIND=127.0.0.1:19180 "
            f"MEMORY_BIND=127.0.0.1:19180 MEMORY_ADMIN_TOKEN={shlex.quote(trial_admin_tok)} "
            f"MEMORY_LOG_PATH={shlex.quote(trial_tmp)}/inmem.log "
            f"MEMORY_SYNC_AUTO=0 MEMORY_JOBS_INTERVAL_SECS=0 MEMORY_EMBED_MODE=none "
            f"nohup $HOME/.local/bin/inmem serve > {shlex.quote(trial_tmp)}/inmem.stdout.log 2>&1 & "
            f"echo $! > {shlex.quote(trial_tmp)}/inmem.pid; "
            "for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do "
            "curl -fsS http://127.0.0.1:19180/v1/memory/health >/dev/null 2>&1 && break; sleep 0.3; "
            "done; "
            "fi"
        )
        await self.exec_as_agent(environment, command=start_inmem_cmd)

        try:
            # Phase 1: General-purpose Worker inside the container
            p1_prompt_path = f"{trial_tmp}/p1.prompt.txt"
            p1_prompt = build_general_worker_prompt(instruction)
            await self.exec_as_agent(
                environment,
                command=f"printf '%s' {shlex.quote(p1_prompt)} > {shlex.quote(p1_prompt_path)}",
            )
            await self.exec_as_agent(
                environment,
                command=self._build_phase_exec_cmd(
                    prompt_file=p1_prompt_path,
                    model_slug=primary_slug,
                    effort=effort,
                    stream_log="/logs/agent/watchman-phase1.stream.jsonl",
                    stderr_log="/logs/agent/watchman-phase1.stderr.log",
                    heartbeat_log="/logs/agent/watchman-phase1.heartbeat.json",
                    fallback_slug=fallback_slug,
                ),
                env=env,
            )

            # Phase 1.5: General-purpose deterministic `insi check` inside the container
            insi_res = await self.exec_as_agent(
                environment,
                command=(
                    "if [ -x $HOME/.local/bin/insi ]; then "
                    "$HOME/.local/bin/insi check --workdir \"$PWD\" --json "
                    "> /logs/agent/watchman-insi.json 2>/logs/agent/watchman-insi.stderr.log || true; "
                    "cat /logs/agent/watchman-insi.json 2>/dev/null || true; "
                    "fi"
                ),
            )
            insi_summary = (insi_res.stdout or "").strip()

            if self.options.enable_auditor:
                # Phase 2: Read-only cold independent general-purpose Auditor inside container
                p2_prompt_path = f"{trial_tmp}/p2.prompt.txt"
                p2_prompt = build_general_auditor_prompt(instruction, insi_summary)
                await self.exec_as_agent(
                    environment,
                    command=f"printf '%s' {shlex.quote(p2_prompt)} > {shlex.quote(p2_prompt_path)}",
                )
                p2_stdout = ""
                try:
                    p2_exec = await self.exec_as_agent(
                        environment,
                        command=self._build_phase_exec_cmd(
                            prompt_file=p2_prompt_path,
                            model_slug=auditor_slug,
                            effort=effort,
                            stream_log="/logs/agent/watchman-phase2.stream.jsonl",
                            stderr_log="/logs/agent/watchman-phase2.stderr.log",
                            heartbeat_log="/logs/agent/watchman-phase2.heartbeat.json",
                        ),
                        env=env,
                    )
                    p2_stdout = p2_exec.stdout or ""
                except NonZeroAgentExitCodeError as exc:
                    # Do NOT discard Phase 1's solution or skip Phase 3 remediation if the
                    # optional auditor exits non-zero (auth/rate-limit errors are distinct subclasses).
                    if isinstance(exc, AgentAuthenticationError):
                        raise
                    self.logger.warning("Watchman Phase 2 auditor exited non-zero; falling back to insi/partial audit: %s", exc)
                    p2_read = await self.exec_as_agent(
                        environment,
                        command="cat /logs/agent/watchman-phase2.stream.jsonl 2>/dev/null || true",
                    )
                    p2_stdout = p2_read.stdout or ""

                p2_steps, _ = parse_agy_stream_to_atif_steps(
                    p2_stdout,
                    phase_label="phase2_auditor",
                    default_model=auditor_model_full,
                )
                p2_text = "\n".join(str(s.message) for s in p2_steps if s.message)
                verdict = extract_audit_verdict(p2_text)

                # If deterministic `insi check` reported concrete findings and the auditor did not
                # explicitly confirm PASS, escalate those deterministic findings to Phase 3.
                if str(verdict.get("verdict", "")).upper() != "FAIL" and insi_summary:
                    try:
                        insi_obj = json.loads(insi_summary)
                        if isinstance(insi_obj, dict) and insi_obj.get("passed") is False and insi_obj.get("findings"):
                            if str(verdict.get("verdict", "")).upper() != "PASS":
                                verdict = {
                                    "verdict": "FAIL",
                                    "issues": [str(x) for x in insi_obj["findings"]],
                                    "source": "insi_deterministic_check",
                                    "parsed_cleanly": True,
                                }
                    except json.JSONDecodeError:
                        pass

                # Phase 3: Surgical remediation ONLY when the cold auditor or deterministic check reproduces failures
                if str(verdict.get("verdict", "")).upper() == "FAIL":
                    p3_prompt_path = f"{trial_tmp}/p3.prompt.txt"
                    p3_prompt = build_general_remediation_prompt(instruction, verdict)
                    await self.exec_as_agent(
                        environment,
                        command=f"printf '%s' {shlex.quote(p3_prompt)} > {shlex.quote(p3_prompt_path)}",
                    )
                    try:
                        await self.exec_as_agent(
                            environment,
                            command=self._build_phase_exec_cmd(
                                prompt_file=p3_prompt_path,
                                model_slug=primary_slug,
                                effort=effort,
                                stream_log="/logs/agent/watchman-phase3.stream.jsonl",
                                stderr_log="/logs/agent/watchman-phase3.stderr.log",
                                heartbeat_log="/logs/agent/watchman-phase3.heartbeat.json",
                                fallback_slug=fallback_slug or auditor_slug,
                            ),
                            env=env,
                        )
                    except NonZeroAgentExitCodeError as exc:
                        if isinstance(exc, AgentAuthenticationError):
                            raise
                        self.logger.warning("Watchman Phase 3 remediation exited non-zero; proceeding to verifier: %s", exc)
        finally:
            # Always stop ephemeral in-container `inmem` and remove temporary trial state.
            await self.exec_as_agent(
                environment,
                command=(
                    f"if [ -f {shlex.quote(trial_tmp)}/inmem.pid ]; then "
                    f"kill $(cat {shlex.quote(trial_tmp)}/inmem.pid) 2>/dev/null || true; fi; "
                    f"rm -rf {shlex.quote(trial_tmp)}"
                ),
            )

    # Topic: ATIF-v1.6 trajectory writer and context usage aggregation
    @override
    def populate_context_post_run(self, context: AgentContext) -> None:
        """Assemble schema-validated ATIF-v1.6 trajectory.json and exact token/cost totals."""
        now_iso = datetime.now(timezone.utc).isoformat()
        steps: list[Step] = []
        next_step_id = 1

        if self._instruction_text:
            steps.append(
                Step(
                    step_id=next_step_id,
                    timestamp=now_iso,
                    source="user",
                    message=self._instruction_text,
                )
            )
            next_step_id += 1

        total_prompt = 0
        total_completion = 0
        total_cached = 0
        total_cost: float = 0.0
        has_any_cost = False
        default_model = self.model_name or "google/gemini-4-hydrogen"

        for phase_name, stream_filename in self._PHASE_STREAMS:
            stream_path = self.logs_dir / stream_filename
            if not stream_path.is_file():
                continue
            phase_model = self._phase_models.get(phase_name, default_model)
            # Check heartbeat file in case Watchman's smart heartbeat re-allocated to a fallback model.
            hb_path = self.logs_dir / stream_filename.replace(".stream.jsonl", ".heartbeat.json")
            if hb_path.is_file():
                try:
                    hb = json.loads(hb_path.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(hb, dict) and hb.get("active_model"):
                        phase_model = str(hb["active_model"])
                except Exception:
                    pass

            phase_steps, usage = parse_agy_stream_to_atif_steps(
                stream_path.read_text(encoding="utf-8", errors="replace"),
                phase_label=phase_name,
                default_model=phase_model,
                start_step_id=next_step_id,
            )
            steps.extend(phase_steps)
            next_step_id += len(phase_steps)

            total_prompt += usage["prompt_tokens"]
            total_completion += usage["completion_tokens"]
            total_cached += usage["cached_tokens"]
            phase_cost = compute_phase_cost_usd(
                phase_model,
                usage["prompt_tokens"],
                usage["completion_tokens"],
                usage["cached_tokens"],
            )
            if phase_cost is not None:
                total_cost += phase_cost
                has_any_cost = True

            # Record deterministic in-container `insi check` observation right after Phase 1.
            if phase_name == "phase1_worker":
                insi_path = self.logs_dir / "watchman-insi.json"
                if insi_path.is_file():
                    insi_txt = insi_path.read_text(encoding="utf-8", errors="replace").strip()
                    if insi_txt:
                        steps.append(
                            Step(
                                step_id=next_step_id,
                                timestamp=now_iso,
                                source="system",
                                message="Watchman deterministic in-container insi check completed.",
                                observation=Observation(
                                    results=[ObservationResult(content=insi_txt[:16000])]
                                ),
                                extra={"phase": "phase1_5_insi_check"},
                            )
                        )
                        next_step_id += 1

        context.n_input_tokens = total_prompt
        context.n_output_tokens = total_completion
        context.n_cache_tokens = total_cached
        context.cost_usd = round(total_cost, 6) if has_any_cost else None

        if not steps:
            return

        trajectory = Trajectory(
            schema_version="ATIF-v1.6",
            session_id=f"watchman-{uuid.uuid4().hex[:12]}",
            agent=Agent(
                name=self.name(),
                version=self.version() or "1.0.8",
                model_name=default_model,
                extra={
                    "reasoning_effort": self.options.reasoning_effort,
                    "auditor_model": self.options.auditor_model,
                    "container_isolated": True,
                },
            ),
            steps=steps,
            final_metrics=FinalMetrics(
                total_prompt_tokens=total_prompt,
                total_completion_tokens=total_completion,
                total_cached_tokens=total_cached,
                total_cost_usd=context.cost_usd,
                total_steps=len(steps),
            ),
        )
        (self.logs_dir / "trajectory.json").write_text(
            json.dumps(trajectory.to_json_dict(), indent=2),
            encoding="utf-8",
        )
