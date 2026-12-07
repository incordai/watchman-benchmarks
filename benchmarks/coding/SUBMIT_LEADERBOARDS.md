# Publishing Official Watchman Benchmark Results to Public Leaderboards

This guide lists the exact, protocol-compliant commands to run Watchman on the highest-signal public coding and memory leaderboards and submit verified results.

---

## 1. Terminal-Bench (`https://www.tbench.ai/run` via Harbor)

**Why it matters:** Terminal-Bench is the gold-standard benchmark for real CLI / DevOps / systems engineering agents, and accepts direct agent+scaffold submissions via [tbench.ai/run](https://www.tbench.ai/run).

### Prerequisites
```bash
uv tool install harbor   # or: pip install harbor
harbor auth login
```

### Run Watchman (`k = 5` trials required for official leaderboard)
```bash
harbor run \
  -d terminal-bench/terminal-bench-2-1 \
  --agent-import-path baselines.terminal_bench_harbor_agent:WatchmanHarborAgent \
  -m anthropic/claude-sonnet-4-20250514 \
  -k 5 \
  --upload \
  --public
```

### Submit Pull Request to `tbench.ai`
```bash
git clone https://github.com/harbor-framework/terminal-bench.git
cd terminal-bench/leaderboard
uv run lb submit <harbor-job-url-or-local-job-dir>
```

---

## 2. SWE-bench Live (`microsoft/SWE-bench-Live`)

**Why it matters:** Continuously refreshed GitHub issues (zero training-data contamination), with Python, MultiLang, and Windows splits and a **"Verified"** badge for submissions with full trajectories.

### Prerequisites
```bash
git clone https://github.com/microsoft/SWE-bench-Live.git
cd SWE-bench-Live
pip install -e .
```

### Step 1 — Run Watchman strictly adhering to anti-contamination rules
```bash
python baselines/swebench_live_runner.py \
  --instances path/to/swebench_live_python.jsonl \
  --subset python \
  --agent-name watchman \
  --model-name claude-sonnet-4 \
  --agent-cmd "watchman solve --prompt-file {prompt_file} --out-patch {out_patch}"
```
*(The runner automatically strips `hint`, `hints_text`, `test_patch`, `patch`, and `FAIL_TO_PASS` before invoking the agent and saves verifiable rollout logs in `trajs/`.)*

### Step 2 — Evaluate patches locally in official Docker harness
```bash
python -m swebench.harness.run_evaluation \
  --predictions_path results/swebench-live/submissions/python/watchman/claude-sonnet-4/preds.json \
  --dataset_name SWE-bench-Live/SWE-bench-Live \
  --run_id watchman-claude-sonnet-4
```
Copy the generated `results.json` into `submissions/python/watchman/claude-sonnet-4/results.json`.

### Step 3 — Open Verified PR to `SWE-bench-Live/submissions`
Fork `https://github.com/SWE-bench-Live/submissions`, copy `submissions/python/watchman/claude-sonnet-4/` (including `README.md`, `preds.json`, `results.json`, and `trajs/`), commit, and open a PR completing the protocol checklist.

---

## 3. LongMemEval & LoCoMo (Memory Retention Leaderboards)

- **LongMemEval:** Clone `https://github.com/xiaowu0162/LongMemEval`, point the memory retrieval step at `http://127.0.0.1:9180/v1/memory/recall`, and run their official evaluator.
- **LoCoMo:** Clone `https://github.com/snap-research/locomo`, ingest each dialogue into an isolated Inmem project, and publish the Recall/F1 + p95 latency JSON under `results/raw/locomo.json`.
