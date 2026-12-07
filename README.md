# Watchman Benchmarks

**Measuring Successful Tasks per Dollar for Autonomous Coding & Personal AI Agents.**

[![Verify Benchmarks](https://github.com/incordai/watchman-benchmarks/actions/workflows/benchmark.yml/badge.svg)](https://github.com/incordai/watchman-benchmarks/actions/workflows/benchmark.yml)
[![Interactive Dashboard](https://img.shields.io/badge/Dashboard-GitHub%20Pages-38BDF8)](https://incordai.github.io/watchman-benchmarks/)
[![Incord Benchmarks](https://img.shields.io/badge/Web-incord.ai%2Fbenchmarks-34D399)](https://incord.ai/benchmarks/)
[![Hugging Face](https://img.shields.io/badge/HuggingFace-incordai-FFD21E)](https://huggingface.co/incordai)
[![Terminal-Bench](https://img.shields.io/badge/Leaderboard-tbench.ai%2Frun-818CF8)](https://www.tbench.ai/run)

This repository contains the open, reproducible benchmark suite for [Watchman](https://github.com/incordai/Watchman) and [Inmem](https://incord.ai), an isolated git-worktree live coding A/B harness, and protocol-compliant adapters for **Terminal-Bench (`https://www.tbench.ai/run`)**, **SWE-bench Live (`microsoft/SWE-bench-Live`)**, and **Hugging Face (`https://huggingface.co/incordai`)**.

---

## Primary Efficiency Metric

$$\text{Successful Tasks per Dollar} = \frac{\text{Number of Passed Tasks}}{\text{Total Expenditure (USD)}}$$

We adopt **Successful Tasks per Dollar** as our headline efficiency metric because it weights pass rate once, reflects actual developer API spend directly, and is trivially comparable across agents and models. All Watchman overhead (hooks, memory injection, compact handoffs, orchestrator routing, and auditor passes) is counted inside Watchman's total expenditure.

---

## Strict 4-Tier Benchmark Status Taxonomy

We strictly separate real measurements from modeling assumptions so readers always know what was actually executed:

| Status | Meaning |
|---|---|
| `measured_component` | Actual production component or exact tokenizer executed and measured (zero mocked LLM sessions) |
| `verified_live` | Actual production AI agents executed against identical tasks with verified provider-reported token telemetry |
| `simulation` | Results calculated from explicitly documented modeling assumptions or an offline reference mirror |
| `pending` | Not yet evaluated (zero fabricated or estimated scores) |

---

## Latest Verified Results (`schema v1.1`, `tiktoken:cl100k_base`)

Reproduced from `results/summary.json` via `./reproduce.sh` / `.\reproduce.ps1` (with `INMEM_URL=http://127.0.0.1:9180` targeting live production Rust `Inmem`):

| Benchmark Track | Status | Baseline | Watchman Result | Scope & Notes |
|---|---|---|---|---|
| **Tool Schema & Payload Overhead (60 tools)** | `measured_component` | Eager MCP: `2,743` tok/turn (`26,058`/task) · Deferred MCP: `1,240` tok/turn (`11,982`/task) | Watchman Zero-MCP: `41` tok/turn (`592`/task) · **-97.73% vs Eager**, **-95.06% vs Deferred** · `-98.28%` payload extraction | Exact `tiktoken:cl100k_base` tokenization; zero workflow assumptions |
| **Memory Retrieval (30 queries, Production Rust Inmem HTTP)** | `measured_component` | Live production `POST /v1/memory/search` (offline naive keyword: `96.67%` R@3, `40.0%` temporal) | **100.0% Recall@1**, **100.0% Recall@3**, **100.0% Temporal Supersede**, **100.0% Answer Hit** · `p50 6,534 ms` / `p95 7,880 ms` (full GPU cross-encoder rerank on live store) | Live HTTP against production Rust `Inmem` (`INMEM_URL`); offline CI without `Inmem` falls back to SQLite mirror labeled `simulation` |
| **Deterministic Security & Policy Guards (40 cases)** | `measured_component` | 40 adversarial + benign unit payloads | **100.0% blocked** · **0.0% FPR** · **0.0% secret leak** · `p95 22.5 us` | Unit benchmark of Watchman guard rules (+ optional live Rust `inagent` HTTP check); does **not** claim comparison against Claude Code or Codex internal safety models |
| **Code Auditing (20 defect diffs)** | `simulation` | 20 multi-language defect diffs | `100.0%` static-invariant pre-check catch (`100.0%` critical) | Deterministic static-invariant simulation offline; pass `--live-auditor-cmd` to run a real independent LLM reviewer (`verified_live`) |
| **Orchestration Routing & Crash Resume (25 tasks)** | `simulation` | `$42.92` (`claude-opus-4` all tiers, `0.582 tasks/$`) | `$15.06` (`1.66 tasks/$`, `-64.92%` modeled cost, `-99.48%` crash waste) | Explicit model at **1.0x equal input tokens** + explicit router overhead (`350 in / 60 out` tokens/task); not live provider billing |
| **Live Coding A/B & Official Leaderboards** | `pending` | Native Claude Code / Eager MCP / Deferred MCP | Isolated `git worktree` runner + strict telemetry rejection gate (`exit 2` on missing/zero tokens) | Ready for 900-run Efficiency Leadership Matrix, Terminal-Bench (`tbench.ai/run`), and SWE-bench Live |

---

## Public Evaluation Roadmap

We publish our open checklist publicly so every pending milestone is transparent:

| Milestone | Status | Details |
|---|---|---|
| **Compare against Deferred MCP** | `measured_component` (schema) / `pending` (live API) | Exact `cl100k_base` schema overhead measured (`-95.06%` vs Deferred MCP); live end-to-end Claude Code + Deferred MCP API runs tracked in Config 3 below |
| **Measure actual API token consumption** | `pending` | Isolated `git worktree` runner (`benchmarks/coding/run_coding_ab.py`) with strict provider-telemetry gate ready for 6-config live study |
| **Execute Terminal-Bench (`https://www.tbench.ai/run`)** | `pending` | Official Harbor adapter (`baselines/terminal_bench_harbor_agent.py`) ready for public trials & `uv run lb submit` |
| **Execute SWE-bench Live** | `pending` | Anti-contaminated runner (`baselines/swebench_live_runner.py`) ready for `preds.json` + verified `trajs/` PR to `SWE-bench-Live/submissions` |
| **Publish reproducible research paper** | `pending` | Will publish complete 900-run empirical paper + dataset bundle to `https://huggingface.co/incordai` once live API executions complete |

---

## Target Live Study: 6-Configuration Efficiency Leadership Matrix

To establish end-to-end efficiency leadership with real provider billing, `benchmarks/coding/run_coding_ab.py` evaluates **50 coding tasks × 6 configurations × 3 repeats = 900 isolated executions**:

1. **Native Claude Code** (`native_claude_code`)
2. **Claude Code with Eager MCP** (`claude_code_eager_mcp`)
3. **Claude Code with Deferred MCP** (`claude_code_deferred_mcp`)
4. **Watchman without Memory** (`watchman_no_memory`)
5. **Watchman with Memory (`Inmem`)** (`watchman_with_memory`)
6. **Full Watchman (Memory + Orchestration + Independent Auditor)** (`watchman_full_orchestrated_audited`)

Every single execution runs inside a clean detached `git worktree` (`git worktree add --detach`, removed unconditionally in `finally`), records real `input_tokens`, `output_tokens`, `cached_input_tokens`, and Watchman overhead tokens, and **hard-rejects (`exit 2`, `invalid_missing_telemetry`)** any run with missing or zero token usage.

---

## Quick Reproduction

### Linux / macOS
```bash
chmod +x reproduce.sh
./reproduce.sh
```

### Windows (PowerShell)
```powershell
.\reproduce.ps1
```

### Benchmarking Live Production Watchman Components
```powershell
# Benchmark real production Rust Inmem HTTP retrieval (uses isolated conv_id + DELETE cleanup)
$env:INMEM_URL = "http://127.0.0.1:9180"
# Optionally benchmark live Rust Inagent PlatformPolicy HTTP endpoint
$env:INAGENT_URL = "http://127.0.0.1:9186"
.\reproduce.ps1
```

### Links
- **Website Benchmarks Hub:** https://incord.ai/benchmarks/
- **Interactive Dashboard:** https://incordai.github.io/watchman-benchmarks/
- **Hugging Face Organization & Datasets:** https://huggingface.co/incordai
- **Terminal-Bench Submission Guide:** https://www.tbench.ai/run & [benchmarks/coding/SUBMIT_LEADERBOARDS.md](benchmarks/coding/SUBMIT_LEADERBOARDS.md)
- **Methodology & Controls:** [methodology.md](methodology.md)
- **License:** Apache-2.0
