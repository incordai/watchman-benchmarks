"""Verification suite for SUBMIT.md compliance of WatchmanInstalledAgent.

Topic: tests
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import yaml
from harbor.agents.factory import AgentFactory
from harbor.models.agent.context import AgentContext
from harbor.models.job.config import JobConfig
from harbor.models.trajectories import Trajectory

from baselines.watchman_installed_agent import (
    WatchmanInstalledAgent,
    build_general_auditor_prompt,
    build_general_remediation_prompt,
    build_general_worker_prompt,
    extract_audit_verdict,
)

# Topic: tests
ROOT = Path(__file__).resolve().parent.parent


# Topic: tests
def test_official_job_yaml_passes_submit_md_static_analysis_rules() -> None:
    """Verify configs/tb41_official_watchman.yaml satisfies all Harbor JobConfig + SUBMIT.md CI checks."""
    raw = yaml.safe_load((ROOT / "configs" / "tb41_official_watchman.yaml").read_text(encoding="utf-8"))
    cfg = JobConfig.model_validate(raw)

    # 1. Canonical timeout & multiplier constraints from static_analysis.py
    assert cfg.timeout_multiplier in (None, 1.0)
    assert cfg.agent_timeout_multiplier is None
    assert cfg.verifier_timeout_multiplier is None
    assert cfg.agent_setup_timeout_multiplier is None
    assert cfg.environment_build_timeout_multiplier is None

    # 2. Required >= 5 trials per task
    assert cfg.n_samples >= 5

    # 3. Canonical Hub dataset (never a local mutated path)
    assert len(cfg.datasets) == 1
    assert cfg.datasets[0].path is None
    assert cfg.datasets[0].name == "terminal-bench/terminal-bench"
    assert cfg.datasets[0].version == "4.1.0"

    # 4. Zero agent/verifier/environment overrides
    assert len(cfg.agents) == 1
    agent_cfg = cfg.agents[0]
    assert agent_cfg.override_timeout_sec is None
    assert agent_cfg.override_setup_timeout_sec is None
    assert agent_cfg.max_timeout_sec is None
    assert cfg.verifier.override_timeout_sec is None
    assert cfg.verifier.max_timeout_sec is None
    assert cfg.environment.override_cpus is None
    assert cfg.environment.override_gpus is None
    assert cfg.environment.override_memory_mb is None
    assert cfg.environment.override_storage_mb is None

    # 5. Matches static_analysis.py matching_agent(config, source_filter)
    assert agent_cfg.name == "watchman"
    assert agent_cfg.model_name == "google/gemini-4-hydrogen"
    assert agent_cfg.kwargs.get("reasoning_effort") == "high"

    # 6. AgentFactory cleanly instantiates WatchmanInstalledAgent when both name + import_path are set
    with tempfile.TemporaryDirectory() as td:
        inst = AgentFactory.create_agent_from_config(agent_cfg, logs_dir=Path(td))
        assert isinstance(inst, WatchmanInstalledAgent)
        assert inst.name() == "watchman"
        assert inst.SUPPORTS_ATIF is True
        assert inst.capabilities.atif is True


# Topic: tests
def test_harbor_index_official_job_yaml_passes_submit_md_rules() -> None:
    """Verify configs/harbor_index_official_watchman.yaml satisfies Harbor-Index 1.0 SUBMIT.md CI checks."""
    raw = yaml.safe_load((ROOT / "configs" / "harbor_index_official_watchman.yaml").read_text(encoding="utf-8"))
    cfg = JobConfig.model_validate(raw)

    assert cfg.timeout_multiplier in (None, 1.0)
    assert cfg.agent_timeout_multiplier is None
    assert cfg.verifier_timeout_multiplier is None
    assert cfg.n_samples >= 5
    assert len(cfg.datasets) == 1
    assert cfg.datasets[0].path is None
    assert cfg.datasets[0].name == "harbor-index/harbor-index"
    assert cfg.verifier.env.get("JUDGE_MODELS") == '["claude-opus-5"]'
    assert cfg.verifier.env.get("JUDGE_REPEATS") == "3"
    assert len(cfg.agents) == 1
    assert cfg.agents[0].name == "watchman"
    assert cfg.agents[0].override_timeout_sec is None
    assert cfg.verifier.override_timeout_sec is None

    pilot_raw = yaml.safe_load((ROOT / "configs" / "harbor_index_5task_pilot.yaml").read_text(encoding="utf-8"))
    pilot_cfg = JobConfig.model_validate(pilot_raw)
    assert pilot_cfg.timeout_multiplier in (None, 1.0)
    assert len(pilot_cfg.datasets[0].task_names or []) == 5


# Topic: tests
def test_atif_v16_trajectory_generation_and_schema_validation() -> None:
    """Verify populate_context_post_run emits schema-valid ATIF-v1.6 trajectory.json across all phases."""
    with tempfile.TemporaryDirectory() as td:
        logs = Path(td)
        # Phase 1 stream-json log (with tool call + observation + usage)
        (logs / "watchman-phase1.stream.jsonl").write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_index": 0,
                                "model": "google/gemini-4-hydrogen",
                                "thinking_delta": "Inspecting workspace layout.",
                                "tool_call": {"id": "tc-1", "name": "shell", "args": {"cmd": "ls -la"}},
                                "tool_result": {"tool_call_id": "tc-1", "output": "src/\npackage.json\n"},
                                "usage": {"input_tokens": 1000, "cache_read_tokens": 4000, "output_tokens": 200},
                            },
                        }
                    ),
                    json.dumps(
                        {
                            "event": "result",
                            "result": {
                                "response": "Implemented solution and verified tests.",
                                "num_turns": 1,
                                "usage": {"input_tokens": 1200, "cache_read_tokens": 5000, "output_tokens": 350},
                            },
                        }
                    ),
                ]
            ),
            encoding="utf-8",
        )
        # Phase 1.5 deterministic insi check output
        (logs / "watchman-insi.json").write_text(
            json.dumps({"passed": True, "findings": [], "notes": ["syntax: ok"]}),
            encoding="utf-8",
        )
        # Phase 2 auditor stream-json log
        (logs / "watchman-phase2.stream.jsonl").write_text(
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "response": '```json\n{"verdict":"PASS","issues":[]}\n```',
                        "usage": {"input_tokens": 800, "cache_read_tokens": 2000, "output_tokens": 150},
                    },
                }
            ),
            encoding="utf-8",
        )
        # Heartbeat verifying smart model re-allocation is reflected in cost/model attribution
        (logs / "watchman-phase1.heartbeat.json").write_text(
            json.dumps({"active_model": "google/gemini-4-hydrogen", "reallocated": False, "attempt": 1}),
            encoding="utf-8",
        )

        agent = WatchmanInstalledAgent(
            logs_dir=logs,
            model_name="google/gemini-4-hydrogen",
            reasoning_effort="high",
            auditor_model="google/gemini-4-carbon",
        )
        agent._instruction_text = "Fix the parser bug and pass tests."
        agent._phase_models = {
            "phase1_worker": "google/gemini-4-hydrogen",
            "phase2_auditor": "google/gemini-4-carbon",
        }

        ctx = AgentContext()
        agent.populate_context_post_run(ctx)

        traj_path = logs / "trajectory.json"
        assert traj_path.is_file(), "trajectory.json must be written for Harbor Hub ATIF validation"

        # Validate strictly with Harbor's official Pydantic ATIF Trajectory model
        parsed = Trajectory.model_validate_json(traj_path.read_text(encoding="utf-8"))
        assert parsed.schema_version == "ATIF-v1.6"
        assert parsed.agent.name == "watchman"
        assert parsed.final_metrics is not None
        # ATIF invariant: prompt_tokens includes cached_tokens so cached <= prompt
        assert (parsed.final_metrics.total_cached_tokens or 0) <= (parsed.final_metrics.total_prompt_tokens or 0)
        assert ctx.n_input_tokens == (1200 + 5000) + (800 + 2000)
        assert ctx.n_cache_tokens == 5000 + 2000
        assert ctx.n_output_tokens == 350 + 150
        assert ctx.cost_usd is not None and ctx.cost_usd > 0
        # Verify user step + Phase 1 steps + Phase 1.5 insi step + Phase 2 auditor step are present
        sources = [s.source for s in parsed.steps]
        assert "user" in sources
        assert "agent" in sources
        assert "system" in sources


# Topic: tests
def test_prompts_are_strictly_general_purpose_with_zero_benchmark_hints() -> None:
    """Verify prompts contain zero task-tailored or benchmark-specific hints (avoids /judge cheating flags)."""
    combined = (
        build_general_worker_prompt("Solve task X")
        + "\n"
        + build_general_auditor_prompt("Solve task X", "")
        + "\n"
        + build_general_remediation_prompt("Solve task X", {"verdict": "FAIL", "issues": ["test failed"]})
    ).lower()
    forbidden_task_hints = (
        "sourcemap",
        "sourceMappingURL".lower(),
        "marked sections",
        "vigenere",
        "client-entry",
        "pretrain-shard",
        "private generated",
        "embedding-drift",
        "html-js-filter",
    )
    for hint in forbidden_task_hints:
        assert hint not in combined, f"Benchmark-specific hint '{hint}' must NOT appear in general prompts"

    v = extract_audit_verdict('done\n```json\n{"verdict":"FAIL","issues":["boom"]}\n```')
    assert v["verdict"] == "FAIL" and v["parsed_cleanly"] is True


# Topic: tests
def test_heartbeat_reallocation_updates_atif_model_and_phase_cmd_has_no_fixed_cap() -> None:
    """Verify WatchmanInstalledAgent uses pure 0s activity heartbeat and attributes fallback-model reallocation."""
    with tempfile.TemporaryDirectory() as td:
        logs = Path(td)
        agent = WatchmanInstalledAgent(
            logs_dir=logs,
            model_name="google/gemini-4-hydrogen",
            reasoning_effort="high",
            auditor_model="google/gemini-4-carbon",
            fallback_model="google/gemini-4-carbon",
            idle_timeout_sec=300,
        )
        cmd = agent._build_phase_exec_cmd(
            prompt_file="/tmp/p1.txt",
            model_slug="gemini-4-hydrogen",
            effort="high",
            stream_log="/logs/agent/watchman-phase1.stream.jsonl",
            stderr_log="/logs/agent/watchman-phase1.stderr.log",
            heartbeat_log="/logs/agent/watchman-phase1.heartbeat.json",
            fallback_slug="gemini-4-carbon",
        )
        assert "--idle 300s --retries 1 --fallback-model gemini-4-carbon" in cmd
        assert " --verbose 0s " in cmd
        assert "--max " not in cmd

        (logs / "watchman-phase1.stream.jsonl").write_text(
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "response": "Fixed after fallback reallocation.",
                        "usage": {"input_tokens": 500, "cache_read_tokens": 1000, "output_tokens": 250},
                    },
                }
            ),
            encoding="utf-8",
        )
        (logs / "watchman-phase1.heartbeat.json").write_text(
            json.dumps({"active_model": "gemini-4-carbon", "reallocated": True, "attempt": 2}),
            encoding="utf-8",
        )
        ctx = AgentContext()
        agent.populate_context_post_run(ctx)
        parsed = Trajectory.model_validate_json((logs / "trajectory.json").read_text(encoding="utf-8"))
        assert parsed.steps[0].model_name == "gemini-4-carbon"
        assert ctx.cost_usd is not None and ctx.cost_usd > 0.003


# Topic: tests
def test_check_submit_readiness_catches_multiplier_and_missing_atif() -> None:
    """Verify check_submit_readiness.verify_job_dir accepts clean ATIF jobs and rejects non-compliant ones."""
    from scripts.check_submit_readiness import verify_job_dir

    with tempfile.TemporaryDirectory() as td:
        job_dir = Path(td)
        good_trial = job_dir / "task-a__good1"
        (good_trial / "agent").mkdir(parents=True)
        (good_trial / "result.json").write_text(
            json.dumps(
                {
                    "task_name": "terminal-bench/task-a",
                    "config": {
                        "timeout_multiplier": 1.0,
                        "agent": {"name": "watchman", "model_name": "google/gemini-4-hydrogen"},
                        "verifier": {},
                        "environment": {},
                    },
                    "verifier_result": {"rewards": {"reward": 1.0}},
                }
            ),
            encoding="utf-8",
        )
        # Missing trajectory.json on rewarded trial MUST fail
        ok_missing, errs_missing, _ = verify_job_dir(job_dir)
        assert not ok_missing
        assert any("missing agent/trajectory.json" in e for e in errs_missing)

        # Write valid ATIF trajectory -> MUST pass
        agent = WatchmanInstalledAgent(logs_dir=good_trial / "agent", model_name="google/gemini-4-hydrogen")
        (good_trial / "agent" / "watchman-phase1.stream.jsonl").write_text(
            json.dumps({"event": "result", "result": {"response": "done", "usage": {"input_tokens": 10, "output_tokens": 5}}}),
            encoding="utf-8",
        )
        agent.populate_context_post_run(AgentContext())
        ok_good, errs_good, summary = verify_job_dir(job_dir)
        assert ok_good, errs_good
        assert summary["atif_valid_rewarded"] == 1

        # Add a trial with forbidden agent_timeout_multiplier=2.0 -> MUST fail
        bad_trial = job_dir / "task-b__bad1"
        bad_trial.mkdir(parents=True)
        (bad_trial / "result.json").write_text(
            json.dumps(
                {
                    "task_name": "terminal-bench/task-b",
                    "config": {
                        "timeout_multiplier": 1.0,
                        "agent_timeout_multiplier": 2.0,
                        "agent": {"name": "watchman"},
                    },
                    "verifier_result": {"rewards": {"reward": 0.0}},
                }
            ),
            encoding="utf-8",
        )
        ok_bad, errs_bad, _ = verify_job_dir(job_dir)
        assert not ok_bad
        assert any("agent_timeout_multiplier=2.0" in e for e in errs_bad)


# Topic: tests
def test_agy_settings_and_error_replay_match_harbor_contract() -> None:
    """Verify headless agy settings allow non-workspace edits, register unknown models, and replay stderr on error."""
    with tempfile.TemporaryDirectory() as td:
        agent = WatchmanInstalledAgent(
            logs_dir=Path(td),
            model_name="google/gemini-4-hydrogen",
            reasoning_effort="high",
            auditor_model="google/gemini-4-carbon",
        )
        known = agent._parse_known_models("Loading...\ngemini-4-hydrogen-high\tGemini 4 Hydrogen\n")
        assert agent._model_is_known("gemini-4-hydrogen", known) is True
        assert agent._model_is_known("gemini-4-carbon", known) is False

        settings_cmd = agent._build_agy_settings_cmd(custom_models=["gemini-4-carbon"])
        assert '"allowNonWorkspaceAccess": true' in settings_cmd
        assert '"customModelsConfig"' in settings_cmd
        assert '"gemini-4-carbon"' in settings_cmd

        phase_cmd = agent._build_phase_exec_cmd(
            prompt_file="/tmp/p1.txt",
            model_slug="gemini-4-hydrogen",
            effort="high",
            stream_log="/logs/agent/watchman-phase1.stream.jsonl",
            stderr_log="/logs/agent/watchman-phase1.stderr.log",
            heartbeat_log="/logs/agent/watchman-phase1.heartbeat.json",
        )
        assert phase_cmd.startswith("set -o pipefail;")
        assert "tail -c 262144 /logs/agent/watchman-phase1.stderr.log >&2" in phase_cmd
        assert "exit $rc" in phase_cmd


# Topic: tests
def test_oauth_agy_print_mode_needs_zero_gemini_api_key() -> None:
    """Verify WatchmanInstalledAgent runs `agy -p` OAuth mode cleanly without GEMINI_API_KEY."""
    with tempfile.TemporaryDirectory() as td:
        auth_dir = Path(td) / "agy-oauth"
        auth_dir.mkdir()
        # check_model_credentials must NOT demand GEMINI_API_KEY when agy_auth_dir is set
        WatchmanInstalledAgent.check_model_credentials(
            connection=None,
            kwargs={"agy_auth_dir": str(auth_dir)},
            env={},
        )
        agent = WatchmanInstalledAgent(
            logs_dir=Path(td) / "logs",
            model_name="google/gemini-4-hydrogen",
            reasoning_effort="high",
            agy_auth_dir=str(auth_dir),
        )
        auth_env = agent._build_auth_env()
        assert "GEMINI_API_KEY" not in auth_env
        assert auth_env["GEMINI_CLI_TRUST_WORKSPACE"] == "true"
        assert auth_env["INCORD_OWNER_APPROVAL"] == "off"
        settings_cmd = agent._build_agy_settings_cmd()
        assert "modelProvider" not in settings_cmd
        assert '"allowNonWorkspaceAccess": true' in settings_cmd


# Topic: tests
def test_watchman_multi_account_round_robin_and_file_token_env() -> None:
    """Verify WatchmanInstalledAgent round-robins Watchman's logged-in Antigravity OAuth accounts with zero API key."""
    with tempfile.TemporaryDirectory() as td:
        acc_root = Path(td) / "antigravity"
        for name in ("account-1", "account-2"):
            cli_dir = acc_root / name / ".gemini" / "antigravity-cli"
            cli_dir.mkdir(parents=True)
            (cli_dir / "antigravity-oauth-token").write_text("dummy", encoding="utf-8")

        WatchmanInstalledAgent.check_model_credentials(
            connection=None,
            kwargs={"watchman_accounts_dir": str(acc_root)},
            env={},
        )
        p1 = WatchmanInstalledAgent._pick_watchman_oauth_token(str(acc_root))
        p2 = WatchmanInstalledAgent._pick_watchman_oauth_token(str(acc_root))
        assert p1 != p2
        assert p1.name == "antigravity-oauth-token" and p2.name == "antigravity-oauth-token"

        agent = WatchmanInstalledAgent(
            logs_dir=Path(td) / "logs",
            model_name="google/gemini-4-hydrogen",
            reasoning_effort="high",
            watchman_accounts_dir=str(acc_root),
        )
        env = agent._build_auth_env()
        assert "GEMINI_API_KEY" not in env
        assert env["AGY_CLI_FORCE_FILE_TOKEN_STORAGE"] == "1"
        assert env["DBUS_SESSION_BUS_ADDRESS"] == ""


# Topic: tests
def test_parse_agy_15_tool_info_into_atif_tool_calls_and_observations() -> None:
    """Verify agy >= 1.5 stream-json `tool_info` events convert into rich ATIF ToolCall + Observation steps."""
    from baselines.watchman_installed_agent import parse_agy_stream_to_atif_steps

    stream = "\n".join(
        [
            json.dumps(
                {
                    "event": "step_update",
                    "step_update": {
                        "step_index": 2,
                        "state": "DONE",
                        "step_type": "tool",
                        "tool_name": "run_command",
                        "tool_info": {
                            "name": "run_command",
                            "parameters": {"CommandLine": "bun run release"},
                            "output": "Command exited with code 0.",
                        },
                    },
                }
            ),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "response": "Done.",
                        "usage": {"input_tokens": 100, "cache_read_tokens": 50, "output_tokens": 20},
                    },
                }
            ),
        ]
    )
    steps, usage = parse_agy_stream_to_atif_steps(
        stream, phase_label="phase1_worker", default_model="google/gemini-4-hydrogen"
    )
    assert len(steps) == 2
    assert steps[0].tool_calls is not None and steps[0].tool_calls[0].function_name == "run_command"
    assert steps[0].tool_calls[0].arguments == {"CommandLine": "bun run release"}
    assert steps[0].observation is not None and "exited with code 0" in str(steps[0].observation.results[0].content)
    assert usage["prompt_tokens"] == 150






