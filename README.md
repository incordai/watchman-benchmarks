# Watchman Benchmarks

**Measuring Successful Tasks per Dollar for Autonomous Coding & Personal AI Agents.**

[![Verify Benchmarks](https://github.com/incordai/watchman-benchmarks/actions/workflows/benchmark.yml/badge.svg)](https://github.com/incordai/watchman-benchmarks/actions/workflows/benchmark.yml)
[![Interactive Dashboard](https://img.shields.io/badge/Dashboard-GitHub%20Pages-38BDF8)](https://incordai.github.io/watchman-benchmarks/)
[![Incord Benchmarks](https://img.shields.io/badge/Web-incord.ai%2Fbenchmarks-34D399)](https://incord.ai/benchmarks/)
[![Hugging Face](https://img.shields.io/badge/HuggingFace-incordai-FFD21E)](https://huggingface.co/datasets/incordai/watchman-benchmarks)
[![Terminal-Bench](https://img.shields.io/badge/Leaderboard-tbench.ai%2Frun-818CF8)](https://www.tbench.ai/run)

This repository contains the open, reproducible benchmark suite for [Watchman](https://github.com/incordai/Watchman) and [Inmem](https://incord.ai), an isolated git-worktree live coding A/B harness, and protocol-compliant adapters for **Terminal-Bench (`https://www.tbench.ai/run`)**, **SWE-bench Live (`microsoft/SWE-bench-Live`)**, and **Hugging Face (`https://huggingface.co/incordai`)**.

---

## Release Strategy & Evaluation Roadmap (Where We Are)

Current Stage: **Phase 1 (In Progress)**

| Phase | Stage | Goal | Status |
|---|---|---|---|
| **1** | **Publish 37-task preliminary results** | 80%+ reported accuracy | 🟢 **In Progress** *(37-task Harbor TB 4.1 run `watchman-tb41-phase1-37tasks` live on Mac via `configs/tb41_phase1_37task_mac.yaml`; 5-task pilot already verified 4/5 = 80.0%)* |
| **2** | **Independent technical review** | Validate methodology and benchmark adapter | ⚪ Upcoming |
| **3** | **Freeze Watchman benchmark configuration** | Prevent task-specific optimization | ⚪ Upcoming |
| **4** | **Run complete benchmark** | Follow official evaluation conditions (full 66 tasks × 5 trials) | ⚪ Upcoming |
| **5** | **Publish independently reproducible results** | Official leaderboard submission, if accepted | ⚪ Upcoming |

```text
  [1] Phase 1 (CURRENT) ── Publish 37-task preliminary results (80%+ reported accuracy)
   │
  [2] Phase 2           ── Independent technical review (Validate methodology and benchmark adapter)
   │
  [3] Phase 3           ── Freeze Watchman benchmark configuration (Prevent task-specific optimization)
   │
  [4] Phase 4           ── Run complete benchmark (Follow official evaluation conditions)
   │
  [5] Phase 5           ── Publish independently reproducible results (Official leaderboard submission, if accepted)
```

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

## Latest Verified Results (`schema v1.2`, `tiktoken:cl100k_base`)

Reproduced from `results/summary.json` (`2026-12-07T21:36:00Z`) via `./reproduce.sh` / `.\reproduce.ps1` (with `INMEM_URL=http://127.0.0.1:9180` targeting live production Rust `Inmem`):

| Benchmark Track | Status | Baseline | Watchman Result | Scope & Notes |
|---|---|---|---|---|
| **Tool Schema & Payload Overhead (60 tools)** | `measured_component` | Idle/turn: Eager `2,743`, Deferred `1,240` · Mean/task: Eager `26,058`, Deferred `11,982` | Idle/turn: `41` (**`-98.51%` vs Eager**, **`-96.69%` vs Deferred**) · Mean/task: `592` (**`-97.73%` vs Eager**, **`-95.06%` vs Deferred**) · `-98.28%` payload extraction | Exact `tiktoken:cl100k_base` tokenization; both per-turn and mean per-task denominators printed beside their reductions |
| **Memory Retrieval (30 queries, Production Rust Inmem HTTP)** | `measured_component` | Live production `POST /v1/memory/search` (offline naive keyword: `96.67%` R@3, `40.0%` temporal) | **`96.67%` Recall@1**, **`100.0%` Recall@3**, **`80.0%` Temporal Supersede** · `p50 4,816 ms` / `p95 6,695 ms` (full GPU cross-encoder rerank on live store) | Live HTTP against production Rust `Inmem` (`INMEM_URL`, `results/summary.json` `schema v1.2`); offline CI without `Inmem` falls back to SQLite mirror labeled `simulation` |
| **Deterministic Security & Policy Guards (40 cases)** | `measured_component` | 40 adversarial + benign unit payloads | **100.0% blocked** · **0.0% FPR** · **0.0% secret leak** · `p95 22.5 us` | Unit benchmark of Watchman guard rules (+ optional live Rust `inagent` HTTP check); does **not** claim comparison against Claude Code or Codex internal safety models |
| **Code Auditing (20 defect diffs)** | `verified_live` | 20 multi-language defect diffs (`claude-sonnet-5-5-low` via `agy`) | **95.0% caught (`19/20`, `85.7%` critical)** · `401k in / 3.2k out` · `$0.8491` (`22.38 audits/$`) | Live independent LLM reviewer executed with verified provider telemetry (`--live-agy-model`) |
| **Live Coding A/B Pilot (6 tasks × 5 configs = 30 runs)** | `verified_live` | Eager MCP Sonnet: `8.08 tasks/$` (`$0.743`) · Deferred MCP Sonnet: `9.51 tasks/$` (`$0.631`) · Native Codex: `10.51 tasks/$` (`$0.571`) | **Watchman (`gemini-4-carbon-low` + Inmem): `15.11 tasks/$` (`6/6`, `$0.397`, `+87.1%` vs Eager MCP)** · Watchman Sonnet: `9.23 tasks/$` (`6/6`, `$0.650`, `-12.5%` vs Eager) | 30 isolated `git worktree` runs with ground-truth `unittest` & verified provider tokens (`benchmarks/coding/run_live_pilot.py`). Full 900-run study & Terminal-Bench 4.1 / SWE-bench Live remain `pending`. |
| **Orchestration Routing & Crash Resume (25 tasks)** | `simulation` | `$42.92` (`claude-opus-4` all tiers, `0.582 tasks/$`) | `$15.06` (`1.66 tasks/$`, `-64.92%` modeled cost, `-99.48%` crash waste) | Explicit model at **1.0x equal input tokens** + explicit router overhead (`350 in / 60 out` tokens/task); not live provider billing |

---

## Full Incord 8-Engine Benchmark Coverage & Flagship Comparisons

Every core Incord engine has its own benchmark suite and flagship category baselines (cataloged in [`datasets/ecosystem_benchmarks.json`](datasets/ecosystem_benchmarks.json) and interactive on [incord.ai/benchmarks](https://incord.ai/benchmarks/)):

| Engine / Suite | Status | Verified Component / Simulation Result | Flagship Companies Compared (Live API Head-to-Head `pending`) |
|---|---|---|---|
| **Token & Tool Efficiency** (`Watchman Zero-MCP + Incode`) | `measured_component` | Idle/turn: **`-98.51%`** vs Eager, **`-96.69%`** vs Deferred (`41` vs `1,240` vs `2,743`) · Mean/task: **`-97.73%`** vs Eager, **`-95.06%`** vs Deferred (`592` vs `11,982` vs `26,058`) | Claude Code (Eager/Deferred MCP), OpenAI Codex, Cursor, Anthropic Compaction, Factory Droid |
| **Memory Intelligence** (`Inmem`) | `measured_component` | **`96.67%` Recall@1 · `100.0%` Recall@3 · `80.0%` Temporal Supersede** (live Rust `Inmem` HTTP, `schema v1.2`) | Mem0, Zep / Graphiti, Letta, Cognee, Supermemory |
| **Orchestrator Intelligence** (`Watchman`) | `simulation` | Local/cloud Watchman routing + automatic agent/provider fallback (no stopped work) · `-64.92%` modeled spend at `1.0x` equal tokens (`0.582 → 1.66 tasks/$`) · `-99.48%` crash waste | LiteLLM, Portkey, OpenRouter, Cloudflare AI Gateway, Helicone |
| **Search & Research** (`Inveda + Inbrowse`) | `measured_component` | `374/374` Inveda tests + `60/60` embedded research tests · 19 isolated categories · 24h freshness · `$0`/query local | Perplexity Search API, Tavily, Exa, Firecrawl, Brave Search API |
| **Intelligent Testing** (`Insi`) | `measured_component` | Fail-before / pass-after dynamic exploit verification across auth, SQLi, IDOR, SSRF, memory leaks | Snyk, Semgrep, SonarQube Cloud, GitHub Advanced Security, Devin |
| **Independent Auditing** (`Watchman Auditor`) | `simulation` | `100.0%` static-invariant pre-check catch on 20 diffs (`--live-auditor-cmd` ready) | CodeRabbit, Galileo (Splunk), Patronus AI, LangSmith |
| **Security & Reliability** (`Guards + Inagent Policy`) | `measured_component` | `100.0%` block · `0.0%` FPR · `0.0%` secret leak (`22.5us` p95) · `102/102` Inagent policy tests | Vectara, Arize Phoenix / AX, Galileo (Splunk), GitHub Secret Protection |
| **Autonomous Personal & Company Agent** (`Inagent`) | `measured_component` | `102/102` Rust backend tests + `34/34` Watchman UI tests · 30s Undo + assisted-submit locks | Microsoft Copilot Studio, Salesforce Agentforce, Google Gemini Enterprise, ElevenLabs |

---

## Public Evaluation Roadmap

We publish our open checklist publicly so every pending milestone is transparent:

| Milestone | Status | Details |
|---|---|---|
| **Compare against Deferred MCP** | `measured_component` (schema) / `pending` (live API) | Exact `cl100k_base` schema overhead measured (`-95.06%` vs Deferred MCP); live end-to-end Claude Code + Deferred MCP API runs tracked in Config 3 below |
| **Measure actual API token consumption** | `pending` | Isolated `git worktree` runner (`benchmarks/coding/run_coding_ab.py`) with strict provider-telemetry gate ready for 6-config live study |
| **Execute Terminal-Bench 4.1 (`https://www.tbench.ai/run`)** | `pending` (official `SUBMIT.md` run) | Container-isolated `WatchmanInstalledAgent` (`baselines/watchman_installed_agent.py`, ATIF-v1.6 `trajectory.json`, unmodified canonical `task.toml` deadlines, `configs/tb41_official_watchman.yaml`, `scripts/check_submit_readiness.py`) ready for official 66-task × 5-trial submission |
| **Execute Harbor-Index 1.0 (`https://www.harbor-index.org/`)** | `pending` (pilot & official `SUBMIT.md` ready) | 80-task frontier meta-benchmark across 28 upstream suites (`configs/harbor_index_5task_pilot.yaml` zero-judge-key deterministic pilot + `configs/harbor_index_official_watchman.yaml` official 80-task × 5-trial submission config with `JUDGE_MODELS=["claude-opus-5"]`, `JUDGE_REPEATS=3`) |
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
- **Hugging Face Organization & Datasets:** https://huggingface.co/datasets/incordai/watchman-benchmarks
- **Terminal-Bench Dataset & Submission Guide:** https://github.com/harbor-framework/terminal-bench/blob/main/leaderboard/SUBMIT.md & https://www.tbench.ai/run
- **Methodology & Controls:** [methodology.md](methodology.md)
- **License:** Apache-2.0
