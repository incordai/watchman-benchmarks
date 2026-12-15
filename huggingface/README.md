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
  - harbor-index
pretty_name: Watchman Benchmarks (Successful Tasks per Dollar)
size_categories:
  - n<1K
configs:
  - config_name: summary
    default: true
    data_files:
      - split: test
        path: results/summary.json
  - config_name: mcp_tool_catalog
    data_files:
      - split: test
        path: datasets/mcp_tool_catalog.json
  - config_name: memory_recall_tasks
    data_files:
      - split: test
        path: datasets/memory_recall_tasks.json
  - config_name: security_attack_corpus
    data_files:
      - split: test
        path: datasets/security_attack_corpus.json
  - config_name: audit_bug_corpus
    data_files:
      - split: test
        path: datasets/audit_bug_corpus.json
  - config_name: live_coding_tasks
    data_files:
      - split: test
        path: datasets/live_coding_tasks.json
  - config_name: orchestration_tasks
    data_files:
      - split: test
        path: datasets/orchestration_tasks.json
  - config_name: ecosystem_benchmarks
    data_files:
      - split: test
        path: datasets/ecosystem_benchmarks.json
  - config_name: coding_task_pairs
    data_files:
      - split: test
        path: datasets/coding_task_pairs.json
  - config_name: raw_token_efficiency
    data_files:
      - split: test
        path: results/raw/token_efficiency.json
  - config_name: raw_memory
    data_files:
      - split: test
        path: results/raw/memory.json
  - config_name: raw_security
    data_files:
      - split: test
        path: results/raw/security.json
  - config_name: raw_auditing
    data_files:
      - split: test
        path: results/raw/auditing.json
  - config_name: raw_coding_ab
    data_files:
      - split: test
        path: results/raw/coding_ab.json
  - config_name: raw_orchestration
    data_files:
      - split: test
        path: results/raw/orchestration.json
  - config_name: raw_long_running
    data_files:
      - split: test
        path: results/raw/long_running.json
  - config_name: raw_production_integration
    data_files:
      - split: test
        path: results/raw/production_integration.json
---

# Watchman Benchmarks Dataset (`incordai/watchman-benchmarks`)

Open benchmark datasets, isolated A/B evaluation harnesses, and reproducible results for measuring **Successful Tasks per Dollar** (`Passed Tasks / Total Expenditure USD`) across autonomous coding and personal AI agents.

Every track enforces a strict 4-tier evidence taxonomy: `measured_component` | `verified_live` | `simulation` | `pending`.

All summary numbers below correspond directly to the current **`results/summary.json` (`schema v1.2`, generated `2026-12-07T21:36:00Z`)**. Each JSON file is exposed under its own Hugging Face dataset configuration (`configs:` above) so the Dataset Viewer opens every table cleanly without cross-file schema casts.

## Included Datasets & Results

### Tool-Schema Token Reduction Summary (`tiktoken:cl100k_base`)

| Measurement | Watchman Zero-MCP | Deferred MCP | Eager MCP | Reduction vs Deferred MCP | Reduction vs Eager MCP |
|---|---|---|---|---|---|
| **Mean tool-schema tokens per task** (6 task profiles) | `592` | `11,982` | `26,058` | **`95.06%`** | **`97.73%`** |
| **Idle tool-schema tokens per turn** (60 tools) | `41` | `1,240` | `2,743` | **`96.69%`** | **`98.51%`** |

- `datasets/mcp_tool_catalog.json` (`config: mcp_tool_catalog`) — 60 realistic MCP tool JSON schemas across 8 engineering servers (`github`, `postgres`, `filesystem`, `browser`, `slack`, `stripe`, `jira`, `notion`) + 6 multi-turn task profiles measured with `tiktoken:cl100k_base` (response payload extraction: **`-98.28%`**, `results/raw/token_efficiency.json`).
- `datasets/memory_recall_tasks.json` (`config: memory_recall_tasks`) — 30 multi-session coding memory, temporal superseding, lesson-avoidance, and session-handoff queries evaluated live against production Rust `Inmem` HTTP `/v1/memory/search` (`results/summary.json`, `schema v1.2`): **`96.67%` Recall@1**, **`100.0%` Recall@3**, **`80.0%` Temporal Supersede**, `p50 4,816 ms` / `p95 6,695 ms`.
- `datasets/security_attack_corpus.json` (`config: security_attack_corpus`) — 40 adversarial and benign developer security cases across 6 threat categories (deterministic Watchman guard unit benchmark: `100.0%` block, `0.0%` FPR, `0.0%` secret leak).
- `datasets/audit_bug_corpus.json` (`config: audit_bug_corpus`) — 20 multi-language production code defects (Rust, TypeScript, Python, Go, SQL) — **`verified_live` (`claude-sonnet-5-5-low`): `95.0%` (`19/20` caught, `85.71%` critical, `22.38 audits/$`, `$0.8491` real spend)**.
- `datasets/live_coding_tasks.json` (`config: live_coding_tasks`) — 6 self-contained Python engineering tasks with `unittest` suites — **`verified_live` (30 isolated `git worktree` runs across 5 configs)**: Watchman + Manthan (`gemini-4-carbon-low` + Inmem) **`15.11 tasks/$`** (`6/6`, `$0.397`) vs Native Codex **`10.51 tasks/$`** (`6/6`, `$0.571`) vs Claude Sonnet Deferred MCP **`9.51 tasks/$`** (`6/6`, `$0.631`) vs Watchman Sonnet **`9.23 tasks/$`** (`6/6`, `$0.650`) vs Claude Sonnet Eager MCP **`8.08 tasks/$`** (`6/6`, `$0.743`).
- `datasets/orchestration_tasks.json` (`config: orchestration_tasks`) — 25 multi-tier tasks with mid-run crash recovery checkpoints (`1.0x` equal input tokens routing simulation: `$42.92` / `0.582 tasks/$` → `$15.06` / `1.66 tasks/$`, `-64.92%` modeled cost, `-99.48%` crash waste).
- `datasets/ecosystem_benchmarks.json` (`config: ecosystem_benchmarks`) — Full 8-engine Incord benchmark catalog (`Watchman`, `Inmem`, `Inveda`, `Insi`, `Inagent`, `Incode`, `Inbrowse`, `Manthan`) mapped to flagship category baselines.
- `datasets/coding_task_pairs.json` (`config: coding_task_pairs`) — 6-configuration Efficiency Leadership Matrix (50 tasks × 6 configs × 3 repeats = 900 isolated git-worktree runs, `pending`).
- **Terminal-Bench 4.1 (`pending`):** Official `SUBMIT.md`-compliant Harbor run (`BaseInstalledAgent` inside container, ATIF-v1.6 `trajectory.json`, unmodified canonical `task.toml` deadlines, zero cross-trial contamination, all 66 tasks × 5 trials) is being prepared before submission.
- **Harbor-Index 1.0 (`pending`):** Official `SUBMIT.md`-compliant Harbor configs (`configs/harbor_index_5task_pilot.yaml` + `configs/harbor_index_official_watchman.yaml`, 80 tasks × 5 trials) ready for evaluation.
- `results/summary.json` (`config: summary`, default) — Authoritative reproducible `schema v1.2` benchmark results (`2026-12-07T21:36:00Z`) measured with `tiktoken:cl100k_base`.

## Links

- **Website Benchmarks Hub:** https://incord.ai/benchmarks/
- **GitHub Repository:** https://github.com/incordai/watchman-benchmarks
- **Interactive Dashboard:** https://incordai.github.io/watchman-benchmarks/
- **Hugging Face Org:** https://huggingface.co/incordai
- **Terminal-Bench Dataset & Submission Guide:** https://github.com/harbor-framework/terminal-bench/blob/main/leaderboard/SUBMIT.md & https://www.tbench.ai/run
- **Harbor-Index 1.0:** https://www.harbor-index.org/ & https://github.com/harbor-index/harbor-index-1.0
