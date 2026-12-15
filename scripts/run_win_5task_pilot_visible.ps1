# Visible PowerShell runner for the 5-task Windows Terminal-Bench 4.1 pilot (video-recordable).
# Streams live Watchman phases, Insi deterministic checks, AI thinking/tool calls, auditor
# verdicts, heartbeats, and verifier rewards in real time to BOTH the visible console and a
# timestamped log file.
param(
    [switch]$AutoStart,
    [string]$JobName = ""
)

$ErrorActionPreference = "Continue"
$Host.UI.RawUI.WindowTitle = "Watchman TB 4.1 - 5-Task Windows Official Pilot (Live Telemetry)"
try {
    $raw = $Host.UI.RawUI
    $targetW = [Math]::Min(140, $raw.MaxWindowSize.Width)
    $targetH = [Math]::Min(42, $raw.MaxWindowSize.Height)
    if ($raw.BufferSize.Width -lt $targetW) {
        $raw.BufferSize = New-Object System.Management.Automation.Host.Size($targetW, [Math]::Max($raw.BufferSize.Height, 3000))
    }
    if ($raw.WindowSize.Width -lt $targetW -or $raw.WindowSize.Height -lt $targetH) {
        $raw.WindowSize = New-Object System.Management.Automation.Host.Size($targetW, $targetH)
    }
} catch {}

$benchDir = "D:\Projects\watchman-benchmarks"
$configPath = Join-Path $benchDir "configs\tb41_official_win_5task_pilot.yaml"
$uvPy = Join-Path $env:APPDATA "uv\tools\harbor\Scripts\python.exe"
$ts = Get-Date -Format "yyyyMMdd-HHmmss"
if (-not $JobName) {
    $JobName = "watchman-tb41-win-5task-pilot-$ts"
}
$logDir = Join-Path $benchDir "jobs"
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$liveLogPath = Join-Path $logDir "pilot-live-$ts.log"

Set-Location $benchDir
$env:PYTHONPATH = $benchDir
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

$esc = [char]27
$clay = "${esc}[38;2;217;119;87m"
$bold = "${esc}[1m"
$rst = "${esc}[0m"
Write-Host ""
Write-Host "${bold}${clay}██╗    ██╗ █████╗ ████████╗ ██████╗██╗  ██╗███╗   ███╗ █████╗ ███╗   ██╗${rst}"
Write-Host "${bold}${clay}██║    ██║██╔══██╗╚══██╔══╝██╔════╝██║  ██║████╗ ████║██╔══██╗████╗  ██║${rst}"
Write-Host "${bold}${clay}██║ █╗ ██║███████║   ██║   ██║     ███████║██╔████╔██║███████║██╔██╗ ██║${rst}"
Write-Host "${bold}${clay}██║███╗██║██╔══██║   ██║   ██║     ██╔══██║██║╚██╔╝██║██╔══██║██║╚██╗██║${rst}"
Write-Host "${bold}${clay}╚███╔███╔╝██║  ██║   ██║   ╚██████╗██║  ██║██║ ╚═╝ ██║██║  ██║██║ ╚████║${rst}"
Write-Host "${bold}${clay} ╚══╝╚══╝ ╚═╝  ╚═╝   ╚═╝    ╚═════╝╚═╝  ╚═╝╚═╝     ╚═╝╚═╝  ╚═╝╚═╝  ╚═══╝${rst}"
Write-Host "${clay}========================================================================${rst}"
Write-Host "  ${bold}${clay}WATCHMAN v1.0.9 — TERMINAL-BENCH 4.1 OFFICIAL 5-TASK WINDOWS PILOT${rst}"
Write-Host "${clay}========================================================================${rst}"
Write-Host ("  Started  : " + (Get-Date -Format "yyyy-MM-dd HH:mm:ss zzz"))
Write-Host ("  Job Name : " + $JobName)
Write-Host ("  Config   : " + $configPath)
Write-Host ("  Live Log : " + $liveLogPath)
Write-Host "  Coder    : google/gemini-4-hydrogen (reasoning_effort: high)"
Write-Host "  Auditor  : google/gemini-4-carbon   (reasoning_effort: high)"
Write-Host "  Account  : account-win-default (isolated in-container OAuth)"
Write-Host ""

Write-Host "--- 1. Docker Engine ---" -ForegroundColor Yellow
docker info --format "Server={{.ServerVersion}} MemTotal={{.MemTotal}} CPUs={{.NCPU}} OSType={{.OSType}}"

Write-Host ""
Write-Host "--- 2. Updated Linux x86_64 Binaries (.linux-bins) ---" -ForegroundColor Yellow
Get-ChildItem (Join-Path $benchDir ".linux-bins") | Sort-Object Name | ForEach-Object {
    $h = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.Substring(0, 12)
    "{0,-24} {1,11:N0} bytes  {2:yyyy-MM-dd HH:mm}  sha256:{3}" -f $_.Name, $_.Length, $_.LastWriteTime, $h
}

Write-Host ""
Write-Host "--- 3. SUBMIT.md Official Pre-Flight Check ---" -ForegroundColor Yellow
& $uvPy (Join-Path $benchDir "scripts\check_submit_readiness.py") --config $configPath
if ($LASTEXITCODE -ne 0) {
    Write-Host "SUBMIT readiness check failed! Aborting." -ForegroundColor Red
    Read-Host "Press Enter to close"
    exit 1
}

Write-Host ""
if (-not $AutoStart) {
    Write-Host ">>> Start your screen recording now, then press ENTER to launch Harbor <<<" -ForegroundColor Green
    Read-Host
}

Write-Host "========================================================================" -ForegroundColor Green
Write-Host "  LIVE WATCHMAN + INSI + AI TELEMETRY STREAM" -ForegroundColor Green
Write-Host "========================================================================" -ForegroundColor Green

& $uvPy (Join-Path $benchDir "scripts\watch_live_pilot.py") `
    --config $configPath `
    --job-name $JobName `
    --jobs-dir (Join-Path $benchDir "jobs") `
    --log-file $liveLogPath
$rc = $LASTEXITCODE

Write-Host ""
Write-Host "--- 4. Post-Run SUBMIT.md + ATIF-v1.6 Validation ---" -ForegroundColor Yellow
& $uvPy (Join-Path $benchDir "scripts\check_submit_readiness.py") --job-dir (Join-Path $logDir $JobName)

Write-Host ""
Write-Host "========================================================================" -ForegroundColor Cyan
Write-Host "  HARBOR RUN FINISHED (exit code: $rc)" -ForegroundColor Cyan
Write-Host "  Finished : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss zzz')" -ForegroundColor Cyan
Write-Host "  Live Log : $liveLogPath" -ForegroundColor Cyan
Write-Host "========================================================================" -ForegroundColor Cyan

Read-Host "Press Enter to close this window"
