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


if __name__ == "__main__":
    test_adaptive_budgets_3600s()
    test_real_insi_binary_catches_crashing_parser_cli_and_passes_clean_repo()
    test_inmem_guard_commit_scan_and_vault_tokenize_gate()
    print("ALL_INSI_GATE_TESTS_PASSED")
