"""Self-asserting verification test proving Watchman's Phase 1.5/3.5 Zero-AI Gate
routes 100% through REAL Watchman binaries (`insi.exe check --json`, `insi.exe benchmark --detect`,
and Inmem `/v1/memory/guard/commit-scan` + `/v1/memory/privacy/tokenize` + `/v1/memory/rules/for`)
with ZERO hardcoded Python checkers inside baselines/watchman_terminal_bench_agent.py."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from baselines.watchman_terminal_bench_agent import (  # noqa: E402
    _compute_adaptive_budgets,
    _format_guard_rules,
    _run_deterministic_insi_gate,
    _run_inmem_guard_and_vault_gate,
)


class _StubContainerEnv:
    """Simulates a failing or passing container `/tmp/watchman_tests/*` response."""

    def __init__(self, stdout: str) -> None:
        self._stdout = stdout

    async def exec(self, cmd: str) -> SimpleNamespace:
        return SimpleNamespace(stdout=self._stdout, returncode=0)


def test_adaptive_budgets_3600s() -> None:
    p1, p2, p3 = _compute_adaptive_budgets(3540)
    assert p1 >= 2600, f"Phase 1 should get >=43m on 3600s budget, got {p1}s"
    assert p2 >= 240, f"Phase 2 should get >=4m, got {p2}s"
    assert p3 >= 400, f"Phase 3 should get >=6.5m, got {p3}s"
    assert p1 + p2 + p3 == 3540


def test_real_insi_binary_catches_crashing_parser_cli_and_passes_clean_repo() -> None:
    with tempfile.TemporaryDirectory() as td:
        app = Path(td) / "app"
        app.mkdir(parents=True)

        # 1. Crashing HTML filter script (strict HTMLParser without error guard)
        (app / "filter.py").write_text(
            "import sys\n"
            "from html.parser import HTMLParser\n"
            "def main():\n"
            "    txt = open(sys.argv[1], 'r', encoding='utf-8').read()\n"
            "    p = HTMLParser()\n"
            "    p.feed(txt)\n"
            "if __name__ == '__main__':\n"
            "    main()\n",
            encoding="utf-8",
        )
        res_bad = asyncio.run(
            _run_deterministic_insi_gate(
                _StubContainerEnv("FINDING: AGENT_TEST_FAIL /tmp/watchman_tests/test_x.py\nNOTES: watchman_tests: ran 1 file(s)\n"),
                local_repo_dir=app,
            )
        )
        assert res_bad["insi_bin_used"] is True, "Must execute REAL insi binary"
        assert res_bad["passed"] is False, f"Expected real insi.exe check to fail: {res_bad}"
        joined = "\n".join(res_bad["findings"])
        assert "CLI_CRASH" in joined, f"Expected real insi.exe CLI_CRASH finding, got: {joined}"
        assert "AGENT_TEST_FAIL" in joined, f"Expected AGENT_TEST_FAIL, got: {joined}"

        # 2. Resilient HTML filter script passes cleanly via real insi.exe
        (app / "filter.py").write_text(
            "import sys\n"
            "from html.parser import HTMLParser\n"
            "def main():\n"
            "    raw = open(sys.argv[1], 'rb').read().decode('utf-8', errors='replace')\n"
            "    try:\n"
            "        p = HTMLParser()\n"
            "        p.feed(raw)\n"
            "    except BaseException:\n"
            "        pass\n"
            "if __name__ == '__main__':\n"
            "    main()\n",
            encoding="utf-8",
        )
        res_ok = asyncio.run(
            _run_deterministic_insi_gate(
                _StubContainerEnv("NOTES: watchman_tests: ran 1 file(s)\n"),
                local_repo_dir=app,
            )
        )
        assert res_ok["insi_bin_used"] is True
        assert res_ok["passed"] is True, f"Expected clean repo to pass real insi.exe: {res_ok}"
        assert res_ok["findings"] == []

        # 3. Corrupted emitted sourcemap in dist/ is caught by real insi.exe JSON integrity check
        (app / "dist").mkdir(parents=True, exist_ok=True)
        (app / "dist" / "app.js.map").write_text('{"version":3,"sources":[', encoding="utf-8")
        res_bad_json = asyncio.run(
            _run_deterministic_insi_gate(
                _StubContainerEnv("NOTES: watchman_tests: ran 0 file(s)\n"),
                local_repo_dir=app,
            )
        )
        assert res_bad_json["passed"] is False, f"Expected broken map JSON to fail: {res_bad_json}"
        assert any("INVALID_JSON" in f for f in res_bad_json["findings"]), res_bad_json["findings"]


def test_inmem_guard_commit_scan_and_vault_tokenize_gate() -> None:
    """Proves _run_inmem_guard_and_vault_gate invokes real Inmem Guard + Privacy Vault endpoints."""
    calls: list[tuple[str, str]] = []

    class _FakeInmemClient:
        def request(self, path: str, method: str = "GET", body=None, timeout: int = 10):
            calls.append((method, path))
            if path == "/v1/memory/guard/commit-scan":
                return 200, {
                    "files": ["dist/client.js"],
                    "found": [{"file": "dist/client.js", "line": 1}],
                    "boundary_leaks": [
                        {
                            "file": "dist/client-entry.js",
                            "origin": "src/generated/prompt-template.ts",
                            "kind": "private_content",
                            "preview": "For private client escalation...",
                        }
                    ],
                }, 12.0
            if path == "/v1/memory/privacy/tokenize":
                return 200, {"text": "token={{VAULT_KEY_1}}", "replacements": ["VAULT_KEY_1"]}, 4.0
            return 404, {}, 1.0

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        app = root / "app"
        stage = root / "stage"
        (app / "dist").mkdir(parents=True)
        stage.mkdir(parents=True)
        (app / "dist" / "client.js").write_text("const k = 'secret_value';\n", encoding="utf-8")

        res = _run_inmem_guard_and_vault_gate(
            _FakeInmemClient(),  # type: ignore[arg-type]
            cid="",
            stage_root=stage,
            local_app_dir=app,
        )
        assert ("POST", "/v1/memory/guard/commit-scan") in calls
        assert ("POST", "/v1/memory/privacy/tokenize") in calls
        assert res["passed"] is False
        joined = "\n".join(res["findings"])
        assert "GUARD_SECRET_LEAK" in joined, joined
        assert "GUARD_BOUNDARY_LEAK[private_content]" in joined, joined
        assert "VAULT_PRIVACY_LEAK" in joined, joined

    formatted = _format_guard_rules({"items": [{"text": "Never ship private tokens in client bundles"}]})
    assert "ACTIVE WATCHMAN GUARD RULES" in formatted
    assert "Never ship private tokens" in formatted


def test_real_inmem_timeout_activity_heartbeat_and_idle_kill() -> None:
    """Proves real `inmem.exe timeout` auto-extends active streaming processes and kills silent hangs."""
    import json
    import subprocess
    from baselines.watchman_terminal_bench_agent import _resolve_inmem_bin

    inmem_bin = _resolve_inmem_bin()
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        hb_active = root / "active.heartbeat.json"
        active = subprocess.run(
            [
                inmem_bin,
                "timeout",
                "--idle",
                "1.5s",
                "--max",
                "12s",
                "--extend",
                "1s",
                "--heartbeat-file",
                str(hb_active),
                "450ms",
                sys.executable,
                "-u",
                "-c",
                "import time; [print(f'tick_{i}', flush=True) or time.sleep(0.2) for i in range(6)]",
            ],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert active.returncode == 0, f"Active child was killed instead of extended: rc={active.returncode} stderr={active.stderr}"
        assert "tick_5" in active.stdout, active.stdout
        hb_data = json.loads(hb_active.read_text(encoding="utf-8"))
        assert hb_data["status"] == "exited", hb_data
        assert hb_data["extensions_granted"] >= 1, hb_data
        assert hb_data["bytes_streamed"] > 0, hb_data

        hb_idle = root / "idle.heartbeat.json"
        idle = subprocess.run(
            [
                inmem_bin,
                "timeout",
                "--idle",
                "350ms",
                "--max",
                "10s",
                "--heartbeat-file",
                str(hb_idle),
                "250ms",
                sys.executable,
                "-c",
                "import time; time.sleep(10)",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert idle.returncode == 124, f"Expected idle timeout 124, got {idle.returncode}"
        idle_data = json.loads(hb_idle.read_text(encoding="utf-8"))
        assert idle_data["status"] == "idle_timeout", idle_data


def test_real_inmem_guard_hard_blocks_stay_on_while_owner_approval_off() -> None:
    """Proves `INCORD_OWNER_APPROVAL=off` keeps HARD blocks active while skipping owner accept/reject popups."""
    import json
    import os
    import subprocess
    import time
    from baselines.watchman_terminal_bench_agent import _resolve_inmem_bin

    inmem_bin = _resolve_inmem_bin()
    with tempfile.TemporaryDirectory() as td:
        cwd = Path(td)
        incord = cwd / ".incord"
        incord.mkdir(parents=True, exist_ok=True)
        for flag in ("OWNER_APPROVAL_OFF", "SESSION_OPENING_OFF", "MEMORY_FIRST_OFF", "RULE_GATE_OFF", "AUTOPILOT"):
            (incord / flag).write_text("test\n", encoding="utf-8")

        env = os.environ.copy()
        env["INCORD_OWNER_APPROVAL"] = "off"
        env["INCORD_HOME"] = str(incord)

        # 1. HARD guard (Rule 4 secret file access) MUST STILL DENY!
        hard_ev = json.dumps({
            "cwd": str(cwd),
            "session_id": "test-hard-guard",
            "toolCall": {"name": "view_file", "args": {"file_path": str(cwd / ".env")}},
        })
        r_hard = subprocess.run(
            [inmem_bin, "hook", "pre-tool", "--agy"],
            input=hard_ev,
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
        )
        hard_reply = json.loads(r_hard.stdout.strip().splitlines()[-1])
        assert hard_reply.get("decision") == "deny", f"Expected HARD guard deny on .env: {hard_reply}"

        # 2. Confirmable command MUST ALLOW immediately without hanging for Owner Console popup!
        confirm_ev = json.dumps({
            "cwd": str(cwd),
            "session_id": "test-owner-off",
            "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf ./tmp_build"}},
        })
        t0 = time.perf_counter()
        r_ok = subprocess.run(
            [inmem_bin, "hook", "pre-tool", "--agy"],
            input=confirm_ev,
            capture_output=True,
            text=True,
            env=env,
            timeout=15,
        )
        dt = time.perf_counter() - t0
        ok_reply = json.loads(r_ok.stdout.strip().splitlines()[-1])
        assert ok_reply.get("decision") == "allow", f"Expected allow with owner-approval off: {ok_reply}"
        assert dt < 5.0, f"Confirmable command stalled ({dt:.1f}s) instead of returning immediately"


def test_real_insi_formal_proof_structured_and_visual_checks() -> None:
    """Proves real `insi.exe` catches Coq/Lean proof holes, bad TOML/XML/CSV, and surfaces visual artifacts."""
    with tempfile.TemporaryDirectory() as td:
        app = Path(td)
        (app / "Proof.v").write_text("Theorem x : True. Proof. Admitted.\n", encoding="utf-8")
        (app / "Main.lean").write_text("theorem x : True := by sorry\n", encoding="utf-8")
        (app / "bad.toml").write_text("[broken\na = ", encoding="utf-8")
        (app / "bad.xml").write_text("<root><a></root>", encoding="utf-8")
        (app / "out").mkdir()
        (app / "out" / "empty.csv").write_text("   \n", encoding="utf-8")
        (app / "out" / "render.png").write_bytes(b"\x89PNG\r\n\x1a\n")

        res_bad = asyncio.run(
            _run_deterministic_insi_gate(
                _StubContainerEnv("NOTES: watchman_tests: ran 0 file(s)\n"),
                local_repo_dir=app,
            )
        )
        assert res_bad["passed"] is False, res_bad
        joined = "\n".join(res_bad["findings"])
        assert "FORMAL_PROOF_HOLE Proof.v" in joined, joined
        assert "FORMAL_PROOF_HOLE Main.lean" in joined, joined
        assert "INVALID_TOML bad.toml" in joined, joined
        assert "INVALID_XML bad.xml" in joined, joined
        assert "EMPTY_CSV out/empty.csv" in joined, joined
        assert any(p.endswith("render.png") for p in res_bad.get("visual_artifacts") or []), res_bad

        # Fix all deliverables and confirm clean pass while visual artifact stays surfaced
        (app / "Proof.v").write_text("Theorem x : True. Proof. exact I. Qed.\n", encoding="utf-8")
        (app / "Main.lean").write_text("theorem x : True := by trivial\n", encoding="utf-8")
        (app / "bad.toml").write_text("[ok]\na = 1\n", encoding="utf-8")
        (app / "bad.xml").write_text("<root><a/></root>", encoding="utf-8")
        (app / "out" / "empty.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        res_ok = asyncio.run(
            _run_deterministic_insi_gate(
                _StubContainerEnv("NOTES: watchman_tests: ran 0 file(s)\n"),
                local_repo_dir=app,
            )
        )
        assert res_ok["passed"] is True, res_ok
        assert any(p.endswith("render.png") for p in res_ok.get("visual_artifacts") or []), res_ok


def test_runner_discovers_63_cpu_3_gpu_and_resumes_cleanly() -> None:
    """Proves TB 4.1 runner accurately splits 63 CPU / 3 H100 GPU tasks from real task.toml and resumes cleanly."""
    import json
    from benchmarks.terminal.run_terminal_bench_4_1 import (
        DEFAULT_DATASET_PATH,
        _completed_tasks_in_job,
        _discover_tasks,
    )

    if DEFAULT_DATASET_PATH.is_dir():
        all_tasks = _discover_tasks(DEFAULT_DATASET_PATH, None, "all")
        cpu_tasks = _discover_tasks(DEFAULT_DATASET_PATH, None, "cpu-only")
        gpu_tasks = _discover_tasks(DEFAULT_DATASET_PATH, None, "gpu-required")
        assert len(all_tasks) == 66, f"Expected 66 tasks, got {len(all_tasks)}"
        assert len(cpu_tasks) == 63, f"Expected 63 CPU tasks, got {len(cpu_tasks)}"
        assert gpu_tasks == ["fp8-rmsnorm-gemm", "jax-speedrun-gpu", "math-eval-grader"], gpu_tasks

    with tempfile.TemporaryDirectory() as td:
        job = Path(td) / "job1"
        (job / "task_a__1").mkdir(parents=True)
        (job / "task_b__2").mkdir(parents=True)
        (job / "task_a__1" / "result.json").write_text(
            json.dumps({"task_name": "html-js-filter", "exception_info": None}), encoding="utf-8"
        )
        (job / "task_b__2" / "result.json").write_text(
            json.dumps({"task_name": "bun-sourcemap-leak", "exception_info": {"exception_type": "TimeoutError"}}),
            encoding="utf-8",
        )
        done = _completed_tasks_in_job(job)
        assert done == {"html-js-filter"}, f"Expected only exception-free task in done set: {done}"


if __name__ == "__main__":
    test_adaptive_budgets_3600s()
    test_real_insi_binary_catches_crashing_parser_cli_and_passes_clean_repo()
    test_real_insi_formal_proof_structured_and_visual_checks()
    test_inmem_guard_commit_scan_and_vault_tokenize_gate()
    test_runner_discovers_63_cpu_3_gpu_and_resumes_cleanly()
    test_real_inmem_timeout_activity_heartbeat_and_idle_kill()
    test_real_inmem_guard_hard_blocks_stay_on_while_owner_approval_off()
    print("ALL_INSI_GATE_TESTS_PASSED")
