"""Official Harbor (`harbor-framework/harbor` >= 0.28) Agent Adapters for Terminal-Bench.

Dataset & Hub:
- Latest dataset on Harbor Hub: `terminal-bench/terminal-bench` (4.0.0 rev 5, 66 tasks)
  https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench/latest/readme
- Official run guide (4.1.0): https://www.tbench.ai/run

Quickstart (requires `uv tool install "harbor[modal,daytona]"`):
1. Authenticate with Harbor Hub (GitHub OAuth):
       harbor auth login

2. Run Terminal-Bench with Watchman + Codex (uses `~/.codex/auth.json` or `OPENAI_API_KEY`):
       PYTHONPATH=. harbor run -d terminal-bench/terminal-bench \\
         --agent-import-path baselines.terminal_bench_harbor_agent:WatchmanCodexHarborAgent \\
         -m openai/gpt-5-codex \\
         -e modal -n 10 --upload --public --org incordai

   Or with Watchman + Claude Code (uses `ANTHROPIC_API_KEY`):
       PYTHONPATH=. harbor run -d terminal-bench/terminal-bench@4.1.0 \\
         --agent-import-path baselines.terminal_bench_harbor_agent:WatchmanClaudeHarborAgent \\
         -m anthropic/claude-sonnet-5 \\
         -e modal -k 5 --upload --public --org incordai

3. Upload any completed local Harbor job directory to Harbor Hub:
       harbor upload "jobs/<job-name>" --public --org incordai

Design invariants:
- Subclasses Harbor's real `Codex` / `ClaudeCode` (`BaseInstalledAgent`) classes so Harbor
  handles container installation, ATIF trajectory export, exact provider token/cost accounting,
  and Harbor Hub schema verification natively.
- Never modifies task timeouts, container network/filesystem rules, or verifier test scripts.
- Applies Watchman's zero-MCP compact context & pre-finish verification discipline without
  injecting eager MCP tool schemas into the model context.
"""

from __future__ import annotations

import os
from typing import Any

WATCHMAN_COMPACT_PREFIX = (
    "[Watchman Zero-MCP Execution Protocol — 41-token compact policy]\n"
    "1. Inspect the relevant workspace files directly with minimal targeted reads; avoid redundant full-file dumps.\n"
    "2. Make surgical, clean edits and avoid unnecessary dependencies or side effects.\n"
    "3. Before finishing, run an independent self-audit of your diff and execute the real build/tests/commands "
    "to verify every requirement end-to-end.\n"
    "4. Never fabricate test output or skip edge cases.\n\n"
    "Task instruction:\n"
)

try:
    from harbor.agents.installed.claude_code import ClaudeCode as _HarborClaudeCode
    from harbor.agents.installed.codex import Codex as _HarborCodex
    from harbor.environments.base import BaseEnvironment
    from harbor.models.agent.context import AgentContext

    HARBOR_AVAILABLE = True
except ImportError:  # Lightweight offline CI without harbor installed
    HARBOR_AVAILABLE = False
    _HarborCodex = object  # type: ignore[misc,assignment]
    _HarborClaudeCode = object  # type: ignore[misc,assignment]
    BaseEnvironment = Any  # type: ignore[misc,assignment]
    AgentContext = Any  # type: ignore[misc,assignment]


if HARBOR_AVAILABLE:

    class WatchmanCodexHarborAgent(_HarborCodex):
        """Watchman Zero-MCP discipline layered cleanly onto Harbor's native Codex agent."""

        @staticmethod
        def name() -> str:
            return "watchman-codex"

        def version(self) -> str | None:
            return self._version or "1.1.0"

        async def run(
            self,
            instruction: str,
            environment: BaseEnvironment,
            context: AgentContext,
        ) -> None:
            wrapped = (
                instruction
                if instruction.startswith("[Watchman Zero-MCP")
                else f"{WATCHMAN_COMPACT_PREFIX}{instruction}"
            )
            await super().run(wrapped, environment, context)

    class WatchmanClaudeHarborAgent(_HarborClaudeCode):
        """Watchman Zero-MCP discipline layered cleanly onto Harbor's native Claude Code agent."""

        @staticmethod
        def name() -> str:
            return "watchman-claude-code"

        def version(self) -> str | None:
            return self._version or "1.1.0"

        async def run(
            self,
            instruction: str,
            environment: BaseEnvironment,
            context: AgentContext,
        ) -> None:
            wrapped = (
                instruction
                if instruction.startswith("[Watchman Zero-MCP")
                else f"{WATCHMAN_COMPACT_PREFIX}{instruction}"
            )
            await super().run(wrapped, environment, context)

    # Default import path alias (`baselines.terminal_bench_harbor_agent:WatchmanHarborAgent`)
    WatchmanHarborAgent = WatchmanCodexHarborAgent

else:

    class WatchmanHarborAgent:  # type: ignore[no-redef]
        """Fallback stub when `harbor` is not installed in the active Python environment."""

        def __init__(self, model_name: str | None = None, **kwargs: Any) -> None:
            self.model_name = model_name or os.environ.get("WATCHMAN_MODEL", "openai/gpt-5-codex")
            self.extra_kwargs = kwargs

        @staticmethod
        def name() -> str:
            return "watchman-codex"

        def version(self) -> str:
            return "1.1.0"

    WatchmanCodexHarborAgent = WatchmanHarborAgent
    WatchmanClaudeHarborAgent = WatchmanHarborAgent
