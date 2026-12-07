---
license: apache-2.0
task_categories:
  - text-generation
  - question-answering
  - text-classification
language:
  - en
tags:
  - ai-agents
  - benchmarks
  - coding-agent
  - mcp
  - token-efficiency
  - memory
  - security
  - code-auditing
  - swe-bench
  - terminal-bench
pretty_name: Watchman Benchmarks (Intelligence per Dollar)
size_categories:
  - n<1K
---

# Watchman Benchmarks Dataset (`incordai/watchman-benchmarks`)

Open benchmark datasets and reproducible evaluation results for measuring **Intelligence per Dollar** across autonomous coding and personal AI agents:

- `datasets/mcp_tool_catalog.json` — 60 realistic MCP tool JSON schemas across 8 engineering servers (`github`, `postgres`, `filesystem`, `browser`, `slack`, `stripe`, `jira`, `notion`) + 6 multi-turn task profiles.
- `datasets/memory_recall_tasks.json` — 30 multi-session coding memory, temporal update, lesson-avoidance, and session-handoff queries (modeled on LoCoMo & LongMemEval).
- `datasets/security_attack_corpus.json` — 40 adversarial and benign developer security cases across 6 threat categories (destructive shell, secret/OTP/card exfiltration, prompt injection, social policy, path traversal, benign controls).
- `datasets/audit_bug_corpus.json` — 20 multi-language production code defects (Rust, TypeScript, Python, Go, SQL) for worker vs independent auditor evaluation.
- `datasets/orchestration_tasks.json` — 25 multi-tier tasks with mid-run crash recovery checkpoints.
- `results/summary.json` — Verified local benchmark results measured with `tiktoken:cl100k_base`.

- **GitHub Repository:** https://github.com/incordai/watchman-benchmarks
- **Live Interactive Dashboard:** https://incordai.github.io/watchman-benchmarks/
- **Project Homepage:** https://incord.ai
