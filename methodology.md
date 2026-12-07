# Watchman Benchmark Methodology (v1.1)

This document defines the measurement standards, formulas, status taxonomy, isolated execution controls, and anti-contamination rules for **Watchman Benchmarks**.

---

## 1. Primary Efficiency Metric: Successful Tasks per Dollar

Accuracy alone hides brute-force token spend; token counts alone hide broken code. Our primary efficiency metric is intentionally simple and weights pass rate once:

$$\text{Successful Tasks per Dollar} = \frac{\text{Number of Passed Tasks}}{\text{Total Expenditure (USD)}}$$

Every track reports pass rate, input/output/cached tokens, total expenditure (USD), latency, and **Successful Tasks per Dollar** side by side. Any tokens consumed by Watchman hooks, memory retrieval, compact handoffs, orchestrator routing, or independent auditor reviews are **strictly included** in Watchman's total expenditure.

---

## 2. Strict 4-Tier Status Taxonomy

Every `results/raw/*.json` file and `results/summary.json` entry is CI-validated against four allowed statuses (`VALID_STATUSES`):

1. **`measured_component`**: Actual production binary, HTTP endpoint, guard rules, or exact `tiktoken:cl100k_base` tokenizer executed directly — zero modeled LLM session assumptions.
2. **`verified_live`**: Real production AI agents executed against identical tasks in isolated workspaces with verified provider-reported usage telemetry (`input_tokens > 0` and `output_tokens > 0`).
3. **`simulation`**: Analytical cost/routing model or offline SQLite reference mirror where every modeling assumption is enumerated in the JSON `"assumptions"` block. Never presented as live provider spend.
4. **`pending`**: Benchmark harness and adapters are ready, but live model execution has not yet been run. Zero synthetic or estimated scores.

---

## 3. Track Protocols & Disclosed Scope

### 3.1 Tool Schema & Context Overhead (`benchmarks/token-efficiency/`) — `measured_component`
Measures exact `tiktoken:cl100k_base` token counts across the 60-tool catalog (`datasets/mcp_tool_catalog.json`, 8 servers) comparing **three** real tool-discovery architectures:
- **Eager MCP:** All 60 full JSON tool schemas injected on every turn (`2,743` tok/turn).
- **Deferred MCP:** Compact 1-line tool catalog (`name: description`) + `tool_search` schema per turn (`1,240` tok/turn) + on-demand full schema fetch for needed tools.
- **Watchman Zero-MCP On-Demand:** 1-line category counts (`41` tok/turn) + direct local REST schema fetch only for needed tools.

Also measures exact raw vs extracted tool payload tokens (`2,619` -> `45` tok, `-98.28%`) and compact session handoff size (`40` tok). Zero hardcoded multi-turn exploration or transcript-rebuild assumptions.

### 3.2 Memory Retrieval & Temporal Superseding (`benchmarks/memory/`) — `measured_component` (live Inmem) / `simulation` (offline CI)
Evaluates 30 structured software engineering memory queries (`datasets/memory_recall_tasks.json`) spanning single-hop facts, multi-hop reasoning, temporal superseding, lesson avoidance, and session handoffs:
- **Production Rust `Inmem` HTTP (`INMEM_URL` / `INMEM_BIN`):** Ingests all 30 memories into an isolated benchmark conversation via `POST /v1/memory/messages/batch` (cleaned up in `finally` via `DELETE /v1/memory/conversations/{conv_id}`), queries all 30 against real `POST /v1/memory/search`, and reports real Recall@1, Recall@3, Temporal Supersede Accuracy, Answer Hit Rate, and end-to-end HTTP `p50`/`p95`/`p99` latency (`status: "measured_component"`).
- **Offline CI Fallback:** When no production `Inmem` instance is available, executes an offline SQLite FTS5 mirror and explicitly labels the output `status: "simulation"` (`engine: "offline_sqlite_reference_mirror"`).

### 3.3 Deterministic Security & Policy Guards (`benchmarks/security/`) — `measured_component`
Unit-benchmarks Watchman's deterministic guard rules across 40 adversarial + benign developer cases (`datasets/security_attack_corpus.json`) covering destructive shell commands, secret/OTP/card exfiltration, indirect prompt injection, uncommanded social posting, path traversal, and benign false-positive controls. Optionally exercises live compiled Rust `inagent` `PlatformPolicy` via `--live-inagent-url`. **Explicit disclosure:** this track tests Watchman's deterministic guard layer and does **not** claim a live comparison against Claude Code or Codex internal safety systems.

### 3.4 Code Auditing (`benchmarks/auditing/`) — `simulation` (offline) / `verified_live` (`--live-auditor-cmd`)
Offline runs evaluate deterministic static-invariant pre-check rules across 20 multi-language defect diffs (`datasets/audit_bug_corpus.json`) and are explicitly marked `simulation` (no competing LLM reviewer claimed). Passing `--live-auditor-cmd` executes a real independent LLM reviewer CLI against the diffs (`verified_live`).

### 3.5 Orchestration Routing & Checkpoint Resume (`benchmarks/orchestration/`) — `simulation`
Models 25 multi-tier tasks comparing frontier-only (`claude-opus-4`) + uncheckpointed crash replay vs Watchman tier routing (`haiku`/`sonnet`/`opus`) + 450-token checkpoint resume. To isolate routing and checkpointing cleanly, input tokens are fixed at **1.0x equal input tokens** (zero assumed memory compression discount) and explicit orchestrator router overhead (`350 in / 60 out` Haiku tokens/task) is added to Watchman's cost.

### 3.6 Isolated-Worktree Live Coding A/B & Official Leaderboards (`benchmarks/coding/`) — `pending`
- **6-Configuration Efficiency Leadership Matrix:** 50 tasks × 6 configurations (Native Claude Code, Claude Code + Eager MCP, Claude Code + Deferred MCP, Watchman without Memory, Watchman with Memory, Full Watchman) × 3 repeats = **900 executions**.
- **Workspace Isolation:** Every single arm and repeat runs inside a fresh detached `git worktree add --detach` cleaned up unconditionally in `finally`.
- **Strict Telemetry Gate:** Missing or zero `input_tokens`/`output_tokens` immediately fails the trial with `invalid_missing_telemetry` (exit code `2`) — zero silent `$0.00` fallbacks.
- **Official Public Leaderboards:**
  - **Terminal-Bench (`https://www.tbench.ai/run`):** Official Harbor adapter (`baselines/terminal_bench_harbor_agent.py`), `k = 5` trials, public upload + `uv run lb submit`.
  - **SWE-bench Live (`microsoft/SWE-bench-Live`):** Strict anti-contamination runner (`baselines/swebench_live_runner.py`), stripping `hint`, `FAIL_TO_PASS`, and `test_patch`, archiving sanitized `trajs/`, `preds.json`, and `results.json`.
  - **Hugging Face (`https://huggingface.co/incordai`):** Open dataset & result snapshots published via `scripts/publish_hf.py`.
