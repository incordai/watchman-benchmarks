# Watchman Benchmarks — Complete Multi-Channel Publishing & Leaderboard Checklist

This checklist tracks every technical leaderboard, dataset registry, documentation hub, and developer community where `incordai/watchman-benchmarks` is published or ready to submit.

---

## 1. Live & Automated Channels

| Channel | URL / Command | Status |
|---|---|---|
| **GitHub Repository** | https://github.com/incordai/watchman-benchmarks (10 topics + CI green) | Published |
| **GitHub Pages Live Dashboard** | https://incordai.github.io/watchman-benchmarks/ | Auto-deployed on push |
| **Incord AI Website** | https://incord.ai/benchmarks (with Schema.org `Dataset` JSON-LD for Google Dataset Search) | Wired in `incord-website` |
| **Watchman Main Repo README** | https://github.com/incordai/Watchman | Linked |

---

## 2. Public Evaluation Leaderboards & Dataset Registries

1. **Hugging Face Datasets (`huggingface.co/datasets/incordai/watchman-benchmarks`)**
   ```bash
   hf auth login
   python scripts/publish_hf.py --repo-id incordai/watchman-benchmarks
   ```
2. **Terminal-Bench 2.1 (`tbench.ai`)** — Official Harbor submission (`k = 5`, public upload, PR via `uv run lb submit`). See `benchmarks/coding/SUBMIT_LEADERBOARDS.md`.
3. **SWE-bench Live (`microsoft/SWE-bench-Live` -> `SWE-bench-Live/submissions`)** — Anti-contaminated Python / MultiLang / Windows splits with Verified trajectories (`trajs/`). See `baselines/swebench_live_runner.py`.
4. **SWE-bench Verified (`swebench.com` -> `SWE-bench/experiments`)** — Submit `evaluation/{split}/{YYYYMMDD}_watchman_{model}/` with `preds.json`, `results.json`, and `logs/`.
5. **LongMemEval & LoCoMo** — Evaluate `Inmem` HTTP recall against `xiaowu0162/LongMemEval` and `snap-research/locomo`.
6. **Awesome Lists (GitHub PRs)** — Submit clean 1-line benchmark links to `awesome-ai-agents`, `awesome-llm-eval`, and `awesome-coding-agents` once live Terminal-Bench / SWE-bench-Live trajectories land.

---

## 3. Developer Community Launch Drafts (Draft-First — Approve Before Posting)

### Hacker News (`Show HN`)
- **Title:** `Show HN: Watchman Benchmarks – Measuring Intelligence per Dollar for AI Coding Agents`
- **URL:** `https://github.com/incordai/watchman-benchmarks`
- **Comment:**
  > We built an open, one-command benchmark suite (`./reproduce.sh`) measuring **Intelligence per Dollar** — task accuracy divided by real cost per successful task — instead of accuracy alone.
  >
  > Using exact `tiktoken:cl100k_base` accounting on a 60-tool MCP catalog, multi-session memory queries, 40 security cases, 20 multi-language code defects, and 25 routed orchestration tasks:
  > - On-demand tool retrieval + extraction + compact handoff cuts total prompt tokens by **91.53%** (65,498 -> 5,547 tok/task; tool schema tax **-97.73%**; **4.24x** cost efficiency).
  > - Persistent FTS5 + temporal superseding raises temporal memory accuracy from **40% -> 80%** at **0.283ms p95** while cutting context dump size by **89.93%**.
  > - Deterministic pre-execution guards block **100%** of 30 adversarial payloads with **0% FPR** and **0% secret leaks**.
  > - Worker + independent diff auditor raises bug catch rate from **35% -> 100%** at **$0.00069 per extra bug**.
  >
  > External LLM coding tracks (Terminal-Bench 2.1 via Harbor and Microsoft SWE-bench Live) are explicitly marked `pending_live_run` with ready-to-run anti-contamination adapters — zero synthetic LLM scores. Feedback on methodology and failure modes welcome.

### X (Twitter) 3-Tweet Thread (Policy-Checked: <= 280 chars, <= 2 hashtags each)
1. **Tweet 1:**
   > Accuracy alone hides token burn. We open-sourced Watchman Benchmarks to measure Intelligence per Dollar across AI coding agents — with one-command reproduction and zero synthetic LLM scores. https://github.com/incordai/watchman-benchmarks #AIAgents #OpenSource
2. **Tweet 2:**
   > Real cl100k_base numbers from our local suite:
   > • -97.73% MCP tool schema tax (-91.53% total tokens/task, 4.24x cost efficiency)
   > • 100% Recall@3 memory at 0.283ms p95
   > • 100% adversarial guard block rate (0% FPR, 0% secret leak)
   > • 4.23x routing + crash-resume savings
3. **Tweet 3:**
   > Full interactive dashboard, datasets, and protocol-compliant adapters for Terminal-Bench 2.1 (Harbor) and SWE-bench Live are public now. Run `./reproduce.sh` yourself and tell us what to break next: https://incordai.github.io/watchman-benchmarks/ #Rust

### LinkedIn (Assisted Human Submit)
> Most AI agent benchmarks only measure accuracy — hiding 60,000+ wasted tokens per task from eager MCP schemas, repeated codebase scans, and cold session restarts.
>
> Today we open-sourced **Watchman Benchmarks** (`incordai/watchman-benchmarks`), a reproducible evaluation suite built around one practical metric: **Intelligence per Dollar**.
>
> Verified local highlights (`tiktoken:cl100k_base`, reproducible via `./reproduce.sh`):
> 1. **-97.73% tool definition tax** and **-91.53% total tokens/task** (4.24x cost efficiency) via on-demand retrieval + compact handoffs
> 2. **100% Recall@3** and **2x temporal supersede accuracy** at **0.283ms p95** with persistent local memory
> 3. **100% adversarial block rate** with **0% false positives** and **0% secret leaks**
> 4. **100% critical bug detection** using an independent diff auditor ($0.00069 per extra defect caught)
> 5. Protocol-compliant adapters ready for **Terminal-Bench 2.1** and **SWE-bench Live** (zero fabricated LLM scores).
>
> Explore the live dashboard & repo: https://github.com/incordai/watchman-benchmarks

### Reddit (`r/LocalLLaMA` / `r/ClaudeAI` — Non-Promotional Technical Breakdown)
> We open-sourced a reproducible benchmark repo (`./reproduce.sh`) focused on measuring token overhead and **Intelligence per Dollar** across MCP tool loading, multi-session memory superseding, deterministic security guards, independent diff auditing, and checkpointed crash recovery.
>
> Everything runs locally with `tiktoken:cl100k_base` and writes raw JSON under `results/raw/`. External LLM coding tracks (Harbor / Terminal-Bench 2.1 & SWE-bench Live) are left explicitly `pending_live_run` with strict anti-contamination runners so there are zero made-up scores. Repo: https://github.com/incordai/watchman-benchmarks — curious what real-world MCP catalogs or memory failure modes we should add next.
