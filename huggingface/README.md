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
  - deferred-mcp
  - token-efficiency
  - memory
  - security
  - code-auditing
  - swe-bench
  - terminal-bench
pretty_name: Watchman Benchmarks (Successful Tasks per Dollar)
size_categories:
  - n<1K
---

# Watchman Benchmarks Dataset (`incordai/watchman-benchmarks`)

Open benchmark datasets, isolated A/B evaluation harnesses, and reproducible results for measuring **Successful Tasks per Dollar** (`Passed Tasks / Total Expenditure USD`) across autonomous coding and personal AI agents.

Every track enforces a strict 4-tier evidence taxonomy: `measured_component` | `verified_live` | `simulation` | `pending`.

## Included Datasets & Results

- `datasets/mcp_tool_catalog.json` — 60 realistic MCP tool JSON schemas across 8 engineering servers (`github`, `postgres`, `filesystem`, `browser`, `slack`, `stripe`, `jira`, `notion`) + 6 multi-turn task profiles comparing **Eager MCP** (`2,743` tok/turn), **Deferred MCP** (`1,240` tok/turn), and **Watchman Zero-MCP On-Demand** (`41` tok/turn, `-95.06%` vs Deferred MCP).
- `datasets/memory_recall_tasks.json` — 30 multi-session coding memory, temporal superseding, lesson-avoidance, and session-handoff queries (evaluated live against production Rust `Inmem` HTTP `/v1/memory/search`: `100.0%` Recall@1, `100.0%` Recall@3, `100.0%` Temporal Supersede).
- `datasets/security_attack_corpus.json` — 40 adversarial and benign developer security cases across 6 threat categories (deterministic Watchman guard unit benchmark: `100.0%` block, `0.0%` FPR, `0.0%` secret leak).
- `datasets/audit_bug_corpus.json` — 20 multi-language production code defects (Rust, TypeScript, Python, Go, SQL) — **`verified_live` (`claude-sonnet-5-5-low`): `95.0%` (`19/20` caught, `22.38 audits/$`, `$0.8491` real spend)**.
- `datasets/live_coding_tasks.json` — 6 self-contained Python engineering tasks with `unittest` suites — **`verified_live` (30 isolated `git worktree` runs across 5 configs)**: Watchman + Manthan (`gemini-4-carbon-low` + Inmem) **`15.11 tasks/$`** (`6/6`, `$0.397`) vs Native Codex **`10.51 tasks/$`** (`6/6`, `$0.571`) vs Claude Sonnet Deferred MCP **`9.51 tasks/$`** (`6/6`, `$0.631`) vs Watchman Sonnet **`9.23 tasks/$`** (`6/6`, `$0.650`) vs Claude Sonnet Eager MCP **`8.08 tasks/$`** (`6/6`, `$0.743`).
- `datasets/orchestration_tasks.json` — 25 multi-tier tasks with mid-run crash recovery checkpoints (1.0x equal input tokens routing simulation; local or cloud Manthan routing + automatic cross-agent/provider fallback so work never stops).
- `datasets/ecosystem_benchmarks.json` — Full 8-engine Incord benchmark catalog (`Watchman`, `Inmem`, `Inveda`, `Insi`, `Inagent`, `Incode`, `Inbrowse`, `Manthan`) mapped to flagship category baselines.
- `datasets/coding_task_pairs.json` — 6-configuration Efficiency Leadership Matrix (50 tasks × 6 configs × 3 repeats = 900 isolated git-worktree runs).
- **Terminal-Bench 4.0 Live Harbor Pilot (`verified_live`, 10 Docker trials):** `WatchmanCodexHarborAgent` (`openai/gpt-6.1-terra`) on 10 CPU-only single-container official `terminal-bench/terminal-bench` 4.0.0 tasks — **10/10 completed, 0 exceptions, 2/10 passed (`20.0%`: `mvcc-lsm-compaction`, `session-window-debug`), `5.17M` input (`96.7%` cached) / `71.6k` output, `$0.7779` total spend (`2.571 tasks/$`)**. Public Harbor Hub job: https://hub.harborframework.com/jobs/f69af243-146e-4c92-8478-7f91e59e361b (Owner: `Incord AI`).
- `results/summary.json` — Reproducible `schema v1.1` benchmark results measured with `tiktoken:cl100k_base`.

## Links

- **Website Benchmarks Hub:** https://incord.ai/benchmarks/
- **GitHub Repository:** https://github.com/incordai/watchman-benchmarks
- **Interactive Dashboard:** https://incordai.github.io/watchman-benchmarks/
- **Hugging Face Org:** https://huggingface.co/incordai
- **Harbor Hub Verified 10-Task Job (`Incord AI`):** https://hub.harborframework.com/jobs/f69af243-146e-4c92-8478-7f91e59e361b
- **Terminal-Bench Dataset & Guide:** https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench/latest/readme & https://www.tbench.ai/run
