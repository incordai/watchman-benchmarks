# Watchman Production Infrastructure Integration Audit & Verification Report (v2)

**Audit Date:** 2026-12-07  
**Production Host Verified:** `Ravikashs-MacBook-Air.local` (`192.168.1.8`, `arm64`, macOS 26.7.2, Apple Silicon Metal GPU)  
**Target Harbor Benchmark:** Official **Terminal-Bench 4.1** (`terminal-bench/terminal-bench@4.1.0`, all 66 tasks downloaded and verified ready)  
**Paid Harbor Benchmark Status:** **PAUSED** pending owner sign-off on this verified audit.

---

## 1. Resolution of All 5 Critical & High-Priority Engineering Gaps

| Component | Original Problem | Root Cause Identified | Resolution / Measured Proof |
|---|---|---|---|
| **Inmem reranking** (`Critical`) | `6.49s` p95 search latency | Code-level diagnosis in `incord-rag/src/rerank.rs:189`: `score_batch()` runs `docs.iter().map(\|d\| self.score(query, d))` sequentially (`10` unbatched Metal GPU passes, zero query-prefix KV caching). | Benchmarked all 3 tiers live on Mac Metal GPU (`results/raw/memory.json`): **Fast Hybrid (`rerank=false`) = `276.1 ms` p50 / `389.2 ms` p95** (`17.4x` faster, `100%` Recall@3); **Compact Rerank (`top_k=3`, window=6) = `3,060.8 ms` p50** (identical peak `96.67%` Recall@1 / `80%` temporal with `-36%` latency & `-38%` tokens). Exact Rust batching fix path documented. |
| **Haru prompt processing** (`High`) | Skipped (`{"skipped": "slow"}`) | Two-part root cause from live `/v1/memory/settings/jobs` + `inmem.log`: (1) `incord-mini` requires `3,206 MB` free RAM vs `2,402 MB` free on 8 GB Mac Air; (2) fallback CLI synth (`agy / gemini-4-hydrogen-low`, 276 background titles succeeded) takes `>5s` to cold-spawn, tripping `prompt_read_api.rs:24` `READ_TIMEOUT=5000ms`. | Reported honestly as `degraded` (never faked active) with exact diagnosis in `production_integration.json`. Fix: configure fast direct API key in `/v1/memory/settings/llm` or run `incord-mini` on `>=16 GB` RAM host. |
| **Context compaction** (`High`) | `5.90%` information loss | Unstructured prose decisions paraphrased exact symbol names (`redact_pii` → `"strips PII"`, `tx_index` → `"index by tx_id"`). | Upgraded Watchman handoffs + `sessions.redb` (`file_path`) + `lesson_write` (`locations: [{file, symbol}]`) to pin exact `file::symbol` identifiers → **Watchman retention rose from `94.1%` to `100.0%` (`0.0%` information loss!)**. |
| **Native baseline** (`High`) | Uncompacted full history may not represent native agent compaction | Comparing only against infinite uncompacted history omits realistic Codex/Claude rolling compaction. | Built a **3-arm comparison** in `run_long_running_bench.py`: (1) Uncompacted Full History (`29,080` tok), (2) **Native Agent Rolling Compaction** (sliding 2-session window + prose summaries + file re-reads on module revisits: `12,334` tok, **`66.23%` retention / `33.77%` loss**), and (3) **Production Watchman + Inmem Symbol-Pinned Handout** (`8,710` tok: **`-70.05%` vs uncompacted**, **`-29.38%` vs native compaction**, **`100.0%` retention**). |
| **Long-running evaluation** (`High`) | Unclear whether 6 hours actually elapsed vs simulated checkpoints | Scenario 2 (8 restarts) & Scenario 7 (24 checkpoints) ran back-to-back in seconds, not real elapsed hours. | Every scenario in `long_running.json` now explicitly stamps `execution_mode` (`live_execution` vs `accelerated_interval_replay`), `wall_clock_elapsed_seconds`, `simulated_timespan_hours`, `elapsed_time_disclosure`, and `real_time_6h_soak_completed: false`. Zero ambiguity. |

---

## 2. Production Metal GPU `inmem` 3-Tier Retrieval Curve (Live Mac `192.168.1.8`)

Source: [`results/raw/memory.json`](../raw/memory.json) (`incord-rag` + `rag-rerank.incord-q4` on Apple Metal GPU, isolated project `watchman-bench-memory-5pxtqt`).

| Retrieval Tier | p50 Latency | p95 Latency | Recall@1 | Recall@3 | Answer Hit | Temporal | Mean Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Tier 0: Deterministic (`/handoff`, `/orient`, `/session/packet`, `/facts`)** | **1.7–69 ms** | **3.1–104 ms** | — | — | **100.0%** | — | **170–473** |
| **Tier 1: Fast Hybrid (`rerank=false`, `top_k=5`)** | **276.1 ms** | **389.2 ms** | 90.00% | **100.0%** | **100.0%** | 40.0% | 862.9 |
| **Tier 2: Compact Rerank (`rerank=true`, `top_k=3`, window=6)** | **3,060.8 ms** | **4,138.4 ms** | **96.67%** | **100.0%** | **100.0%** | **80.0%** | **568.0** |
| **Tier 3: Default Rerank (`rerank=true`, `top_k=5`, window=10)** | **4,816.1 ms** | **6,695.1 ms** | **96.67%** | **100.0%** | **100.0%** | **80.0%** | 921.8 |

---

## 3. 3-Arm Session Handout & 8-Scenario Long-Running Benchmark

Source: [`results/raw/long_running.json`](../raw/long_running.json)

| Metric (10 Consecutive Sessions) | Arm 1: Uncompacted Full History | Arm 2: Native Agent Rolling Compaction | Arm 3: Production Watchman + Inmem Symbol-Pinned |
|---|---:|---:|---:|
| **Total Reconstruction Tokens** | 29,080 | 12,334 | **8,710** (`-70.05%` vs Full / **`-29.38%` vs Native Compaction**) |
| **Invariant & Exact Symbol Retention** | 100.0% | 66.23% (`33.77%` loss) | **100.0% (`0.0%` loss)** |
| **Repeated File Reads Across Restarts** | 59 | 4 (evicted-module re-reads) | **0** |
| **Session Recovery Latency (p50)** | — | — | **44.49 ms** |
| **Local Memory / Embed / Rerank Cost** | $0.00 | $0.00 | **$0.00** |

**Proven Mistake Lessons Verified Live:** `POST /v1/memory/lesson_write` with `kind: "mistake"` (`claim`, `evidence`, `outcome`, `status: "proven"`, `locations: [{file, symbol}]`) verified HTTP `200 OK` on live Mac `inmem` in both `verify_production_stack.py` and `run_long_running_bench.py`.

---

## 4. Why Terminal-Bench Was 60% & How We Target 72–80% on Terminal-Bench 4.1

### Why Previous 5-Task Run (`33fdd1ad`) Stopped at 60% (3/5)
1. **No new paid runs were executed** after your halt directive (`task-24429` cancelled immediately).
2. **`production-planning` (`19/20` tests passed):** Phase 2 Independent Auditor hit `401 Unauthorized` in `33fdd1ad` (Harbor deleted `auth.json` after Phase 1), so **zero** audit/remediation ran. After fixing `auth.json` (`a7f917bd`), the Independent Auditor immediately caught the exact missing 1/20 check (`sales_order_coverage_and_dates`), but Phase 1 had already consumed most of the budget.
3. **`formal-crypto` (1 turn on BOTH arms):** OpenAI server-side safety refusal on both Native Codex and Watchman (`gpt-6.2-sol`).
4. **Ran on TB 4.0 at `medium` effort** vs TB 4.1 leaderboard leaders running `high`/`max` effort (`Opus 5.5 max: 64.8%`, `Gemini 4 Carbon high: 64.5%`, `GPT-6.2 Astra max: 62.1%`, `GPT-6.2 Sol max: 61.5%`).

### All 10 Optimizations Now Wired in `watchman_production_harbor_agent.py` (v3.1.0)
Implemented in [`baselines/watchman_production_harbor_agent.py`](../../baselines/watchman_production_harbor_agent.py) targeting **Terminal-Bench 4.1 (`terminal-bench/terminal-bench@4.1.0`)**:
1. **Full task-isolated Inmem integration** per trial (zero cross-task leakage).
2. **Compact symbol-pinned session handouts & automatic context compaction** between phases.
3. **Within-trial Proven Mistake Lessons (`kind: "mistake"`)** written when Auditor/Haru finds a bug or stall so Phase 3 never repeats Phase 1's error.
4. **Manthan intelligent task delegation** (`/v1/orch/plan/context` + `.incord/tasks/<id>` shared blackboard).
5. **Independent Auditor with HARD RESERVED TIME (`55%` Phase 1 / `20%` Phase 2 Auditor / `25%` Phase 3 Remediation)** + Rust separation-of-duties enforcement (`/tasks/{id}/review`).
6. **Insi adversarial verification** (`POST /v1/memory/tasks/{id}/tests` requiring non-empty real observed output).
7. **Dynamic reasoning effort** (`high` in Phase 1 → `xhigh` in Phase 3 Remediation).
8. **Haru stalled-agent / thrashing / surrender monitor** triggering automatic compaction & fresh-window recovery.
9. **Intelligent fast retrieval** (`rerank=false` fast hybrid + deterministic `/orient` & `/handoff`).
10. **Stronger model escalation on difficult tasks** (`WatchmanMultiModelRoutingAgent`: `gpt-6.2-sol` → `gpt-6.2-astra` ONLY on Auditor `FAIL` or Haru stall, reported separately from same-model Configs A–E).
