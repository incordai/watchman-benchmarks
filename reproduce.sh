#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  PYTHON_BIN="python"
fi

echo "==> Running Watchman Benchmark Suite (Intelligence per Dollar)"
"$PYTHON_BIN" benchmarks/token-efficiency/run_token_efficiency.py
"$PYTHON_BIN" benchmarks/memory/run_memory_bench.py
"$PYTHON_BIN" benchmarks/security/run_security_bench.py
"$PYTHON_BIN" benchmarks/auditing/run_auditing_bench.py
"$PYTHON_BIN" benchmarks/orchestration/run_orchestration_bench.py
"$PYTHON_BIN" benchmarks/coding/run_coding_ab.py
"$PYTHON_BIN" benchmarks/aggregate_results.py

echo "==> Complete! Results written to results/summary.json and dashboard/index.html"
