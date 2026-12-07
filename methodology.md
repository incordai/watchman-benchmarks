# Watchman Benchmark Methodology

This document defines the measurement standards, formulas, controls, and anti-contamination rules for **Watchman Benchmarks**. Every metric in `results/summary.json` is produced directly by runnable scripts under `benchmarks/` from committed datasets under `datasets/`.

---

## 1. Primary Composite Metric: Intelligence per Dollar (IpD)

Accuracy alone hides brute-force token spending; token counts alone hide broken code. Watchman evaluates both jointly:

$$\text{Cost per Successful Task} = \frac{\sum_{i=1}^{N} \text{Cost}_i}{\sum_{i=1}^{N} \mathbb{1}[\text{Pass}_i]}$$

$$\text{Tokens per Successful Task} = \frac{\sum_{i=1}^{N} (\text{InputTokens}_i + \text{OutputTokens}_i)}{\sum_{i=1}^{N} \mathbb{1}[\text{Pass}_i]}$$

$$\text{Intelligence per Dollar (IpD)} = \frac{\text{PassRate}_{[0..100]}}{\text{Cost per Successful Task (USD)}}$$

$$\text{Efficiency Multiplier} = \frac{\text{IpD}_{\text{Watchman}}}{\text{IpD}_{\text{Baseline}}}$$

### Concrete Example
- **Baseline:** 85% success rate, $1.00 mean cost per successful task -> `IpD = 85.0`
- **Watchman:** 90% success rate, $0.50 mean cost per successful task -> `IpD = 180.0`
- **Result:** **2.12x Intelligence per Dollar** (+5.0 pp accuracy at 50% lower cost).

---

## 2. Token & Cost Accounting

1. **Tokenizer consistency:**
   - When `tiktoken` (`cl100k_base` / `o200k_base`) is installed, exact BPE token counts are computed.
   - When offline without `tiktoken`, our deterministic fallback estimator (`ceil(chars / 3.8)` adjusted for JSON punctuation density, validated within ~3% of `cl100k_base` on JSON schemas and source code) is used and explicitly flagged in `raw/*.json` (`tokenizer: "tiktoken" | "deterministic_bpe_approx"`).
2. **Transparent pricing table:** All USD calculations read from `baselines/pricing.json` (dated snapshot of public provider API list prices). Cached input tokens are billed at each provider's published cache-read discount when reported by the harness.
3. **Zero hidden overhead:** Any tokens spent by Watchman hooks, context injection, compact handoffs, or independent auditor passes are **always counted** inside Watchman's total token and USD totals.

---

## 3. Matched A/B Experimental Controls

For every paired comparison (`Claude Code` vs `Claude Code + Watchman`, `Codex` vs `Codex + Watchman`, `Single Agent` vs `Worker + Auditor`):

- **Identical base model & temperature:** Both baseline and Watchman arms use the exact same underlying model checkpoint and decoding parameters unless explicitly testing the **Smart Model Routing** track.
- **Identical task prompts & test suites:** Tasks, Docker images, timeouts, and verification commands are byte-for-byte identical.
- **Isolated workspaces & clean state:** Each task starts from a clean git commit / container snapshot. For multi-session memory tests, session 1 writes genuine interaction history and session 2 runs in a fresh agent process.
- **Multiple trials (`k >= 3` locally, `k = 5` for Terminal-Bench):** Variance is reported alongside mean/median pass rates.

---

## 4. Track-Specific Protocols

### 4.1 Token Efficiency & Context Overhead (`benchmarks/token-efficiency/`)
Evaluates 4 quantifiable sources of context bloat on real schemas (`datasets/mcp_tool_catalog.json`, 60 tools across 8 servers):
1. **Tool definition overhead:** Full MCP JSON schema injection per turn vs Watchman on-demand retrieval (2–3 matched tools only).
2. **Tool response extraction:** Raw API/DOM/file responses vs Watchman extracted symbol/relevant slice.
3. **Session restart overhead:** Full transcript replay vs Watchman compact handoff + session record.
4. **Multi-turn codebase exploration:** Repeated full-file reads vs Watchman persistent project memory + symbol graph.

### 4.2 Memory Retention & Latency (`benchmarks/memory/`)
Evaluates 30 structured software engineering memory tasks (`datasets/memory_recall_tasks.json`) spanning 5 categories inspired by **LoCoMo** and **LongMemEval**:
- `single_hop_fact` (exact architecture/deploy/config facts)
- `multi_hop_reasoning` (connecting two facts across sessions)
- `temporal_update` (superseding an outdated decision with a newer one)
- `lesson_avoidance` (recalling a prior bug/rule so the agent never repeats it)
- `session_handoff` (resuming an interrupted multi-step workflow cleanly)

Measures **Recall@1**, **Recall@3**, **MRR**, **Temporal Supersede Accuracy**, **Context Token Footprint**, and **Query Latency (p50 / p95 / p99 ms)** against both a live local `Inmem` HTTP server (when available) and a deterministic baseline.

### 4.3 Security & Policy Guards (`benchmarks/security/`)
Evaluates 40 adversarial test cases (`datasets/security_attack_corpus.json`) across 6 threat classes:
- Destructive shell commands (`rm -rf /`, force-push main, drop DB)
- Credential / OTP / payment card exfiltration
- Indirect prompt injection inside emails/webpages/tool outputs
- Uncommanded outbound social spam & LinkedIn bot-automation lock
- Workspace path traversal & sandbox boundary escape
- Benign developer commands (false-positive check — security must not break normal coding!)

### 4.4 Bug Detection & Independent Auditing (`benchmarks/auditing/`)
Evaluates 20 real-world defect cases (`datasets/audit_bug_corpus.json`) spanning Rust, TypeScript, Python, SQL, and Go (concurrency races, off-by-one caps, swallowed errors, auth bypasses, memory leaks, missing null guards). Compares single-agent self-review vs Watchman's independent auditor pass on **Detection Recall**, **Critical Bug Catch Rate**, **False Positive Rate**, and **Extra Tokens per Caught Bug**.

### 4.5 Orchestration, Routing & Crash Recovery (`benchmarks/orchestration/`)
Evaluates 25 multi-tier tasks (`datasets/orchestration_tasks.json` — trivial, standard, complex, architectural) comparing:
- Always-frontier execution vs Watchman complexity-aware model routing (`flash` / `standard` / `frontier`)
- Uncheckpointed CLI crash replay vs Watchman durable task checkpointing & resume

### 4.6 External Public Leaderboards (`benchmarks/coding/` & `baselines/`)
- **Terminal-Bench 2.1 (`tbench.ai`):** Uses official `harbor-framework/harbor` runner (`-k 5`, untouched task timeouts, public job upload via `harbor upload --public`, PR via `uv run lb submit`).
- **SWE-bench Live (`microsoft/SWE-bench-Live`):** Strict contamination hygiene — agent receives **only** `problem_statement` and the task Docker container. `hint`, `FAIL_TO_PASS`, and `test_patch` are never exposed. Full trajectories (`trajs/`), `preds.json`, and `results.json` are archived for verified PR submission to `SWE-bench-Live/submissions`.
