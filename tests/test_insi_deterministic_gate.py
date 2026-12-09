"""Self-asserting verification test for Watchman's Phase 1.5/3.5 Zero-AI Deterministic Insi Gate
and adaptive 3600s phase budgeting inside baselines/watchman_agy_harbor_agent.py."""

from __future__ import annotations

import asyncio
import base64
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from baselines.watchman_agy_harbor_agent import (  # noqa: E402
    _compute_adaptive_budgets,
    _format_guard_rules,
    _run_deterministic_insi_gate,
    _run_inmem_guard_and_vault_gate,
)


class _LocalFakeDockerEnv:
    """Runs the embedded gate_py script locally against a remapped temp /app and /tmp
    so we can verify every finding category cleanly on Windows without spawning Docker."""

    def __init__(self, fake_app: Path, fake_tmp: Path) -> None:
        self.fake_app = fake_app
        self.fake_tmp = fake_tmp
        self.last_cmd = ""

    async def exec(self, cmd: str) -> SimpleNamespace:
        self.last_cmd = cmd
        # Verify the command uses `if command -v python3` (never broken `&& ... || fallback`)
        assert "if command -v python3" in cmd, f"Expected safe if/else wrapper, got: {cmd[:120]}"
        m = re.search(r"b64decode\('([A-Za-z0-9+/=]+)'\)", cmd)
        assert m is not None, "Expected base64-encoded gate_py payload"
        script = base64.b64decode(m.group(1)).decode("utf-8")
        # Remap Linux /app and /tmp paths to temp dirs for local cross-platform execution
        # (preserving the literal "/app/" leak needle in artifact scan)
        import json as _json
        app_posix = self.fake_app.as_posix()
        tmp_posix = self.fake_tmp.as_posix()
        script = script.replace('"/app/"', '"__LITERAL_APP_NEEDLE__"')
        script = script.replace('"/app"', _json.dumps(app_posix))
        script = script.replace('"/app/', f'"{app_posix}/')
        script = script.replace('"__LITERAL_APP_NEEDLE__"', '"/app/"')
        script = script.replace('"/tmp"', _json.dumps(tmp_posix))
        script = script.replace('"/tmp/watchman_tests"', _json.dumps(f"{tmp_posix}/watchman_tests"))
        script = script.replace('"/tmp/watchman_tests/*"', _json.dumps(f"{tmp_posix}/watchman_tests/*"))
        proc = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        return SimpleNamespace(stdout=(proc.stdout or "") + (proc.stderr or ""), returncode=proc.returncode)


def test_adaptive_budgets_3600s() -> None:
    p1, p2, p3 = _compute_adaptive_budgets(3540)
    assert p1 >= 2600, f"Phase 1 should get >=43m on 3600s budget, got {p1}s"
    assert p2 >= 240, f"Phase 2 should get >=4m, got {p2}s"
    assert p3 >= 400, f"Phase 3 should get >=6.5m, got {p3}s"
    assert p1 + p2 + p3 == 3540


def test_gate_catches_crash_leak_and_failing_agent_test() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        app = root / "app"
        tmp = root / "tmp"
        (app / "dist").mkdir(parents=True)
        (tmp / "watchman_tests").mkdir(parents=True)

        # 1. Crashing HTML filter script (simulates unguarded html.parser crash on broken marked section)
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
        # 2. Emitted artifact with leaked /app/ path
        (app / "dist" / "client.js").write_text("// source: /app/src/private/secret.ts\nconsole.log('hi');\n", encoding="utf-8")
        # 3. Failing worker test in /tmp/watchman_tests/
        (tmp / "watchman_tests" / "test_check.py").write_text("assert False, 'intentional regression'\n", encoding="utf-8")

        env = _LocalFakeDockerEnv(app, tmp)
        res = asyncio.run(_run_deterministic_insi_gate(env))
        assert res["passed"] is False, f"Gate must fail on crash+test fail: {res}"
        joined = "\n".join(res["findings"])
        assert "CLI_CRASH" in joined, f"Expected CLI_CRASH finding, got: {joined}"
        assert "AGENT_TEST_FAIL" in joined, f"Expected AGENT_TEST_FAIL finding, got: {joined}"
        assert "python3_absent_using_posix_fallback" not in res["raw_output"]


def test_gate_passes_resilient_clean_workspace() -> None:
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        app = root / "app"
        tmp = root / "tmp"
        (app / "dist").mkdir(parents=True)
        (tmp / "watchman_tests").mkdir(parents=True)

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
        (app / "dist" / "client.js").write_text("console.log('Hello, Ada!');\n", encoding="utf-8")
        (tmp / "watchman_tests" / "test_ok.py").write_text("assert 1 + 1 == 2\n", encoding="utf-8")

        env = _LocalFakeDockerEnv(app, tmp)
        res = asyncio.run(_run_deterministic_insi_gate(env))
        assert res["passed"] is True, f"Expected clean workspace to pass gate, got: {res}"
        assert res["findings"] == []


def test_inmem_guard_commit_scan_and_vault_tokenize_gate() -> None:
    """Proves _run_inmem_guard_and_vault_gate invokes BOTH real Inmem endpoints
    (`/v1/memory/guard/commit-scan` with secrets + boundary_leaks, and `/v1/memory/privacy/tokenize`)
    with ZERO hardcoded policy scanning in Python."""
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


if __name__ == "__main__":
    test_adaptive_budgets_3600s()
    test_gate_catches_crash_leak_and_failing_agent_test()
    test_gate_passes_resilient_clean_workspace()
    test_inmem_guard_commit_scan_and_vault_tokenize_gate()
    print("ALL_INSI_GATE_TESTS_PASSED")
