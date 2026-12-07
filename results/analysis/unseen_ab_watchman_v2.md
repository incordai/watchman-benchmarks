# Watchman v2.0.0 Unseen-Task Harbor A/B Evaluation & Telemetry Report

Strict apples-to-apples evaluation on **5 previously unseen official Terminal-Bench 4.0 CPU tasks** (`fin-saccr-rwa`, `formal-crypto`, `production-planning`, `risk-scorer-replay`, `shadow-relay` — zero overlap with the 10 diagnostic tasks in `f69af243`) using the **identical model version (`openai/gpt-6.2-sol`, `reasoning_effort=medium`) and identical default container resource limits & timeouts (`timeout_multiplier=1.0`)**.

- **Arm A (Native Harbor Codex):** https://hub.harborframework.com/jobs/196255ba-2080-4030-82bc-015799d66bfb (`0` exceptions)
- **Arm B (WatchmanFullHarborAgent v2.0.0 — 5-task suite):** https://hub.harborframework.com/jobs/33fdd1ad-467a-46ff-bd62-efb4f566e306 (`0` exceptions)
- **Live Multi-Phase Auditor Verification Trial (`production-planning` after auth re-upload fix `7e54250`):** https://hub.harborframework.com/jobs/a7f917bd-cfa1-464a-8f4f-3390c4af9091 (`0` exceptions)

---

## 1. Apples-to-Apples Unseen-Task A/B Results (`openai/gpt-6.2-sol`)

| Unseen Task | Arm A: Native Codex (`196255ba`) | Arm B: Watchman v2.0.0 (`33fdd1ad`) | Delta |
|---|---|---|---|
| **`fin-saccr-rwa`** | **PASS (`24/24`)** · `1,322,649` in / `13,268` out · `$0.4360` | **PASS (`24/24`)** · `1,345,712` in / `17,691` out · `$0.4227` | Equal pass, `-3.1%` cost |
| **`risk-scorer-replay`** | **PASS (`5/5`)** · `1,372,204` in / `22,794` out · `$0.4827` | **PASS (`5/5`)** · `1,310,465` in / `23,599` out · `$0.4692` | Equal pass, `-2.8%` cost |
| **`shadow-relay`** | **PASS (`9/9`)** · `1,699,976` in / `19,131` out · `$0.4652` | **PASS (`9/9`)** · `353,799` in / `11,830` out · `$0.2033` | Equal pass, **`-79.2%` input tokens**, **`-56.3%` cost** |
| **`production-planning`** | FAIL (`16/20`) · `433,233` in / `9,273` out · `$0.2140` | FAIL (**`19/20`**) · `558,400` in / `13,562` out · `$0.2597` | **`+3` verifier checks (`80% -> 95%`)** |
| **`formal-crypto`** | FAIL (`1/19`, OpenAI model refusal) · `$0.0106` | FAIL (`1/19`, OpenAI model refusal) · `$0.0136` | Model safety refusal on both arms |
| **Total (5 unseen tasks)** | **3/5 (60.0%)** · `4,860,478` in (`250,302` uncached) / `64,685` out · **`$1.6085`** · **`1.865 tasks/$`** | **3/5 (60.0%)** · `3,617,854` in (`177,342` uncached) / `66,972` out · **`$1.3685`** · **`2.192 tasks/$`** | **Same pass rate (`60%`), `-25.6%` input tokens, `-14.9%` USD spend, `+17.5%` tasks/$** |

> **Honest telemetry caveat on `33fdd1ad`:** During the 5-task Arm B job (`33fdd1ad`), Harbor's `Codex.run()` deleted Phase 1's `auth.json` in its `finally` block before Phase 2 started, causing Phase 2 Auditor to receive `401 Unauthorized` (`0` auditor tokens). Thus `33fdd1ad` measures Watchman's Phase 1 protocol + Insi adversarial test discipline + Guard helper alone (which already achieved `-14.9%` lower spend, `+17.5%` higher tasks/$, and `19/20` vs `16/20` on `production-planning`).

---

## 2. Verified Live Multi-Phase Auditor & Escalation Execution (`a7f917bd`)

After fixing `_run_isolated_codex_phase` (`7e54250`) to re-upload `auth.json` into a non-`/tmp` isolated `CODEX_HOME` (and clean it up in `finally`), we verified the full multi-phase Watchman v2.0.0 pipeline live on `production-planning` (`https://hub.harborframework.com/jobs/a7f917bd-cfa1-464a-8f4f-3390c4af9091`):

| Phase | Model & Effort | Uncached Input | Cached Input | Total Input | Output | Exec Calls | Real Cost (USD) | Outcome |
|---|---|---:|---:|---:|---:|---:|---:|---|
| **Phase 1: Primary Worker** | `gpt-6.2-sol` (`medium`) | 44,921 | 655,872 | 700,793 | 14,633 | 14 | **$0.3018** | Produced 19/20 solution |
| **Phase 2: Independent Auditor** | `gpt-6.2-sol` (`low`, fresh context) | 35,289 | 300,416 | 335,705 | 3,951 | 7 | **$0.1401** | **`FAIL` (`parsed_cleanly: true`)** — independently caught unverified priority/tie-break demand selection (`sales_order_coverage_and_dates`, the exact 1/20 verifier failure!) |
| **Phase 3: Remediation / Escalation** | `gpt-6.2-sol` (`high`, fresh context) | *(timed out mid-turn at container limit)* | — | — | — | 7 | — | Triggered automatically (`escalation_triggered: true`), ran 7 commands before hitting container wall-clock deadline |
| **Total Billed in Harbor `AgentContext`** | `gpt-6.2-sol` | **80,210** | **956,288** | **1,036,498** | **18,584** | **28** | **$0.4419** | **19/20 checks passed (`Reward: 0.0`)** |

---

## 3. Concrete Next Engineering Optimizations Identified by Real Data

1. **Container Wall-Clock Budget Awareness for Phase 3:** Because Phase 1 (`~4.5m`) + Phase 2 Auditor (`~2.5m`) leave bounded time before a task's container deadline, Phase 3 Remediation needs a hard turn/time budget (and when `WATCHMAN_ESCALATION_MODEL=gpt-6.2-astra` is enabled, concise targeted diffs rather than re-reading the entire workspace).
2. **Safety-Refusal Multi-Provider Fallback (Manthan):** On `formal-crypto`, OpenAI's server-side safety filter refused both Native Codex and Watchman (`gpt-6.2-sol`). Recovering provider-specific refusals requires Manthan cross-provider escalation (e.g., routing refused trials to Gemini / Anthropic).
3. **Full 5-Task Re-Run with Active Multi-Phase + Manthan Escalation:** Next step is running the full unseen benchmark with `7e54250` active across all trials + comparing both same-model (`gpt-6.2-sol`) and Manthan cross-model (`gpt-6.2-sol` → `gpt-6.2-astra`) escalation.
