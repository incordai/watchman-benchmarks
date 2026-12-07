$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

Write-Host "==> Running Watchman Benchmark Suite (Intelligence per Dollar)" -ForegroundColor Cyan
python benchmarks/token-efficiency/run_token_efficiency.py
python benchmarks/memory/run_memory_bench.py
python benchmarks/security/run_security_bench.py
python benchmarks/auditing/run_auditing_bench.py
python benchmarks/orchestration/run_orchestration_bench.py
python benchmarks/coding/run_coding_ab.py
python benchmarks/aggregate_results.py

Write-Host "==> Complete! Results written to results/summary.json and dashboard/index.html" -ForegroundColor Green
