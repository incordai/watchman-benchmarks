# Watchman Benchmarks

**Measuring Intelligence per Dollar for Autonomous Coding & Personal AI Agents.**

> If a baseline agent achieves 85% accuracy and Watchman achieves 90% accuracy using half the tokens, **Watchman delivers >2.1x Intelligence per Dollar** — fewer wasted context tokens, faster task completion, stronger safety guards, and persistent cross-session memory.

This repository contains the open, reproducible benchmark suite for [Watchman](https://github.com/incordai/Watchman) and [Inmem](https://incord.ai), plus official leaderboard submission adapters for **Terminal-Bench 2.1 (`tbench.ai`)** and **SWE-bench Live (`microsoft/SWE-bench-Live`)**.

---

## Core Metric: Intelligence per Dollar (IpD)

$$\text{Intelligence per Dollar (IpD)} = \frac{\text{Task Success Rate (\%)}}{\text{Mean Cost per Successful Task (USD)}}$$

Every track reports both **quality** and **efficiency** together so higher accuracy can never hide runaway token spend:

| Metric | Desired Outcome | Why It Matters |
|---|---|---|
| **Task Success Rate** | Higher | Real pass rate on verifiable unit/integration tests |
| **Tokens per Successful Task** | Lower | Eliminates context bloat, repeated reads, and schema tax |
| **Cost per Successful Task** | Lower | Directly measures developer API/subscription burn |
| **Tool Definition Overhead** | Near zero | On-demand tool retrieval vs eager MCP schema injection |
| **Context Retrieval Accuracy** | Higher | Precision@K & MRR on persistent project memory & lessons |
| **Time to Complete Task** | Lower | Sub-10ms local memory retrieval & faster convergence |
| **Context Window Utilization** | Lower | Keeps reasoning sharp and avoids compaction thrash |

---

## Verified Baseline vs Watchman Results (`tiktoken:cl100k_base`)

Reproduced directly from `results/summary.json` via `./reproduce.sh` / `.\reproduce.ps1`:

| Benchmark Track | Status | Baseline | Watchman | Improvement / IpD |
|---|---|---|---|---|
| **Token Efficiency (60 MCP tools)** | `verified_local` | 65,498 tok/task · `30.75%` ctx · `$0.2444` | 5,547 tok/task · `1.06%` ctx · `$0.0577` | **-91.53% tokens · -97.73% tool tax · 4.24x IpD** |
| **Memory Retention & Latency (30 tasks)** | `verified_local` | Recall@3 `96.67%` · Temporal `40.0%` | Recall@3 `100.0%` · Temporal `80.0%` · p95 `0.283ms` | **+40.0pp temporal · -89.93% context dump** |
| **Security & Policy Guards (40 cases)** | `verified_local` | `3.33%` attacks blocked | `100.0%` blocked · `0.0%` FPR · `0.0%` secret leak | **+96.67pp protection · 30us p95** |
| **Worker + Independent Auditor (20 bugs)** | `verified_local` | `35.0%` caught (`28.57%` critical) | `100.0%` caught (`100.0%` critical) | **+13 defects caught · `$0.00069`/extra bug** |
| **Orchestration & Smart Routing (25 tasks)** | `verified_local` | `$42.92` total (`claude-opus-4`) | `$10.15` total (routed + checkpointed) | **-76.35% cost · -99.48% crash waste · 4.23x IpD** |
| **Terminal-Bench 2.1 & SWE-bench Live** | `pending_live_run` | Native Claude Code / Codex | Official Harbor & SWE-bench-Live adapters | See `benchmarks/coding/SUBMIT_LEADERBOARDS.md` |

---

## Architecture Comparison: Traditional Agent vs Watchman

| Component | Traditional Agent | Watchman |
|---|---|---|
| **Tool discovery** | All MCP tool definitions injected into every turn | On-demand tool retrieval (`~0` idle schema tokens) |
| **Project understanding** | Repeated codebase exploration every session | Persistent project memory & symbol graph (`Inmem`) |
| **Session restart** | Rebuild context from scratch | Compact session handoff + structured session record |
| **Previous mistakes** | Rediscover fixes repeatedly | Automatic retrieval of stored lessons & invariants |
| **Tool responses** | Large raw JSON/HTML/file dumps in context | Relevant information extraction & symbol reads |
| **Model selection** | Single expensive frontier model for every step | Intelligent complexity-aware model routing |
| **Verification** | Single agent self-checks its own diff | Worker + independent background code auditor |
| **Safety** | Prompt-only instructions | Deterministic pre-execution security & policy guards |

---

## Benchmark Tracks

| Track | Baseline | Watchman Configuration | Runner |
|---|---|---|---|
| **Token Efficiency & Context Overhead** | Eager MCP (60 tools) + raw dumps + cold restart | Watchman on-demand retrieval + extraction + compact handoff | `benchmarks/token-efficiency/run_token_efficiency.py` |
| **Memory Retention & Latency** | Native stateless session / naive chunk grep | Watchman + Inmem persistent hybrid recall & lessons | `benchmarks/memory/run_memory_bench.py` |
| **Security & Policy Guards** | Unguarded standard CLI/social agent | Watchman deterministic secret/destructive/policy guards | `benchmarks/security/run_security_bench.py` |
| **Bug Detection & Auditing** | Single worker agent | Worker + independent Watchman auditor | `benchmarks/auditing/run_auditing_bench.py` |
| **Orchestration & Model Routing** | Frontier model only + full replay on crash | Watchman smart routing + checkpointed resume | `benchmarks/orchestration/run_orchestration_bench.py` |
| **Coding Accuracy & A/B Efficiency** | Claude Code / Codex (native) | Claude Code + Watchman / Codex + Watchman | `benchmarks/coding/run_coding_ab.py` |
| **Official Leaderboards** | Public baselines on `tbench.ai` & `SWE-bench-Live` | Watchman Harbor adapter & SWE-bench-Live runner | `baselines/terminal_bench_harbor_agent.py`, `baselines/swebench_live_runner.py` |

---

## Repository Layout

```text
watchman-benchmarks/
├── README.md
├── methodology.md
├── benchmarks/
│   ├── aggregate_results.py
│   ├── memory/
│   ├── coding/
│   ├── orchestration/
│   ├── security/
│   ├── auditing/
│   └── token-efficiency/
├── baselines/
│   ├── pricing.json
│   ├── traditional_mcp_baseline.py
│   ├── terminal_bench_harbor_agent.py
│   └── swebench_live_runner.py
├── datasets/
├── results/
│   ├── raw/
│   └── summary.json
├── dashboard/
│   └── index.html
├── reproduce.sh
└── reproduce.ps1
```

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

Optional environment variables:
- `INMEM_URL=http://127.0.0.1:9180` — point the memory track at a live local `Inmem` instance (uses an isolated temporary benchmark project ID and cleans up after).
- `INMEM_BIN=/path/to/inmem` — automatically spin up an isolated ephemeral `Inmem` server on a random port with a fresh temp DB for zero-interference latency benchmarking.
- `WATCHMAN_CODING_CMD` / `BASELINE_CODING_CMD` — run live matched A/B LLM coding benchmarks (`benchmarks/coding/run_coding_ab.py`).

Open `dashboard/index.html` in any browser to explore the interactive **Intelligence per Dollar** charts and per-track breakdowns backed by `results/summary.json`.

---

## Publishing Official Public Leaderboards

See [benchmarks/coding/SUBMIT_LEADERBOARDS.md](benchmarks/coding/SUBMIT_LEADERBOARDS.md) for the exact protocol-compliant commands to publish verified Watchman runs to:
1. **Terminal-Bench 2.1 (`tbench.ai`)** via `harbor-framework/harbor` (`harbor run -k 5 --upload --public` -> `uv run lb submit`).
2. **SWE-bench Live** via `microsoft/SWE-bench-Live` (`preds.json` + `results.json` + sanitized `trajs/` -> PR to `SWE-bench-Live/submissions`).
3. **LongMemEval / LoCoMo** for multi-session memory retention & temporal accuracy.

## Integrity & Disclosure Policy

- **Zero fabricated numbers:** Deterministic local suites write live measured outputs to `results/raw/*.json` and `results/summary.json`. External LLM leaderboard tracks (`Terminal-Bench 2.1`, `SWE-bench Live`, `Claude Code / Codex A/B`) are explicitly tagged `pending_live_run` until executed against real model endpoints with raw transcripts attached.
- **No secret or test-patch leakage:** All leaderboard adapters strictly withhold `hint`, `test_patch`, and `FAIL_TO_PASS` fields in accordance with SWE-bench-Live and Harbor rules.
- **License:** Apache-2.0.
