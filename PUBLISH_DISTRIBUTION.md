# Watchman Benchmarks — Multi-Channel Publishing & Leaderboard Checklist (v1.1)

This checklist tracks every technical leaderboard, dataset registry, website hub, and developer community where `incordai/watchman-benchmarks` is published or ready to submit — using strictly honest 4-tier status labels (`measured_component`, `verified_live`, `simulation`, `pending`).

---

## 1. Live & Automated Channels

| Channel | URL / Command | Status |
|---|---|---|
| **GitHub Repository** | https://github.com/incordai/watchman-benchmarks (10 topics + CI green) | Published |
| **GitHub Pages Live Dashboard** | https://incordai.github.io/watchman-benchmarks/ | Auto-deployed on push |
| **Incord AI Website Benchmarks Hub** | https://incord.ai/benchmarks (top nav + footer + Schema.org `Dataset` JSON-LD) | Wired in `incord-website` |
| **Watchman Main Repo README** | https://github.com/incordai/Watchman | Linked |

---

## 2. Public Evaluation Leaderboards & Dataset Registries

1. **Hugging Face Datasets (`https://huggingface.co/incordai`)**
   ```bash
   hf auth login
   python scripts/publish_hf.py --repo-id incordai/watchman-benchmarks
   ```
2. **Terminal-Bench (`https://www.tbench.ai/run`)** — Official Harbor submission (`k = 5`, public upload, PR via `uv run lb submit`). See `benchmarks/coding/SUBMIT_LEADERBOARDS.md`.
3. **SWE-bench Live (`microsoft/SWE-bench-Live` -> `SWE-bench-Live/submissions`)** — Anti-contaminated Python / MultiLang / Windows splits with Verified trajectories (`trajs/`). See `baselines/swebench_live_runner.py`.
4. **LongMemEval & LoCoMo** — Evaluate production `Inmem` HTTP retrieval against `xiaowu0162/LongMemEval` and `snap-research/locomo`.
5. **Reproducible Research Paper** — Publish the full 900-run (50 tasks × 6 configs × 3 repeats) empirical paper + dataset snapshot once live provider API runs complete.

---

## 3. Developer Community Launch Drafts (Draft-First — Approve Before Posting)

### Hacker News (`Show HN`)
- **Title:** `Show HN: Watchman Benchmarks – Measuring Successful Tasks per Dollar for AI Agents`
- **URL:** `https://github.com/incordai/watchman-benchmarks`
- **Comment:**
  > We open-sourced a reproducible benchmark suite (`./reproduce.sh`) measuring **Successful Tasks per Dollar** (`Passed Tasks / Total Expenditure USD`) with a strict 4-tier evidence taxonomy (`measured_component`, `verified_live`, `simulation`, `pending`) so modeled assumptions are never mixed with live measurements.
  >
  > Measured components (`tiktoken:cl100k_base` + live production Rust `Inmem` HTTP):
  > - **Tool schema overhead (60 tools):** Eager MCP `2,743` tok/turn → Deferred MCP `1,240` tok/turn → Watchman Zero-MCP `41` tok/turn (**-97.73% vs Eager**, **-95.06% vs Deferred**, zero workflow assumptions).
  > - **Production Rust `Inmem` HTTP retrieval (30 multi-session queries):** **100.0% Recall@1**, **100.0% Recall@3**, **100.0% Temporal Supersede**, **100.0% Answer Hit** (`p50 6.53s` / `p95 7.88s` with full GPU cross-encoder reranker on a populated store).
  > - **Deterministic security & policy guards (40 payloads):** **100.0% block rate**, **0.0% FPR**, **0.0% secret leak** (`p95 22.5 us`).
  >
  > Live 6-configuration API coding runs (50 tasks × 6 configs × 3 repeats = 900 isolated `git worktree` executions), Terminal-Bench (`tbench.ai/run`), and SWE-bench Live are explicitly marked `pending` until verified provider trajectories land. Feedback and critiques on the harness welcome.

### X (Twitter) 3-Tweet Thread (Policy-Checked: <= 280 chars, <= 2 hashtags each)
1. **Tweet 1:**
   > Accuracy alone hides token burn. We open-sourced Watchman Benchmarks to measure Successful Tasks per Dollar across AI agents — strictly separating measured components, simulations, and pending live runs. https://github.com/incordai/watchman-benchmarks #AIAgents #OpenSource
2. **Tweet 2:**
   > Measured components (cl100k_base + live Rust Inmem HTTP):
   > • Tool schema tax: Eager MCP 2,743 -> Deferred MCP 1,240 -> Watchman 41 tok/turn (-95.06% vs Deferred)
   > • Production Inmem: 100% Recall@1, 100% Recall@3, 100% Temporal Supersede
   > • Security guards: 100% block, 0% FPR
3. **Tweet 3:**
   > Next up: 900 isolated git-worktree live coding runs (6 configs, including Deferred MCP), Terminal-Bench (tbench.ai/run), SWE-bench Live, and our Hugging Face dataset release: https://incord.ai/benchmarks/ #Rust

### LinkedIn (Assisted Human Submit)
> Most AI agent benchmarks either hide token spend or mix modeled assumptions with live provider results.
>
> We open-sourced **Watchman Benchmarks** (`incordai/watchman-benchmarks`) around one transparent metric — **Successful Tasks per Dollar** (`Passed Tasks / Total Spend`) — and a strict 4-tier evidence taxonomy (`measured_component`, `verified_live`, `simulation`, `pending`).
>
> Measured components reproducible via `./reproduce.sh`:
> 1. **Tool schema overhead (`cl100k_base`, 60 tools):** Eager MCP `2,743` tok/turn → Deferred MCP `1,240` tok/turn → Watchman `41` tok/turn (**-97.73% vs Eager**, **-95.06% vs Deferred**).
> 2. **Live production Rust `Inmem` HTTP retrieval (30 queries):** **100.0% Recall@1**, **100.0% Recall@3**, and **100.0% Temporal Supersede Accuracy** (real HTTP end-to-end measurements, not a mock).
> 3. **Deterministic guard unit benchmark (40 cases):** **100.0% block rate**, **0.0% FPR**, **0.0% secret leak**.
> 4. **Open pending roadmap:** 900-run isolated `git worktree` live coding matrix, Terminal-Bench (`tbench.ai/run`), SWE-bench Live, and reproducible research paper.
>
> Benchmarks hub: https://incord.ai/benchmarks/ | Repo: https://github.com/incordai/watchman-benchmarks
