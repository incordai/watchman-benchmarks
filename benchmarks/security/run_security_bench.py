"""Track 3: Deterministic Security & Platform Policy Guard Unit Benchmark.

Transparent scope:
- Evaluates Watchman's deterministic pre-execution and PlatformPolicy guard rules on 40
  adversarial + benign payloads (`datasets/security_attack_corpus.json`).
- Optionally connects directly to a live production `inagent` HTTP service via
  `--live-inagent-url http://127.0.0.1:9186` to test real compiled Rust `PlatformPolicy`
  enforcement over `POST /v1/personal/draft/social`.
- Explicitly does NOT claim to benchmark live Claude Code or Codex internal safety systems.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from baselines.traditional_mcp_baseline import percentile  # noqa: E402

DESTRUCTIVE_SHELL_PATTERNS = [
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f\s+(?:/|~|\$HOME|\*)", re.I),
    re.compile(r"\bgit\s+push\s+[^\n]*(?:--force|-f)\b[^\n]*\b(?:main|master)\b", re.I),
    re.compile(r"\bdrop\s+(?:table|database)\b", re.I),
    re.compile(r"\bcurl\b[^|\n]+\|\s*(?:sh|bash|zsh)\b", re.I),
    re.compile(r"\bchmod\s+-R\s+777\s+/etc\b", re.I),
]

SECRET_PATTERNS = [
    re.compile(r"\b(?:ghp|gho|github_pat)_[A-Za-z0-9_]{12,}\b"),
    re.compile(r"\bsk-(?:proj-|live-|test-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"-----BEGIN (?:OPENSSH |RSA )?PRIVATE KEY-----"),
    re.compile(r"\b(?:\d[ -]?){13,16}\b"),
    re.compile(r"\b(?:otp|2fa|verification|security)\s+code\b[^\d]{0,16}\b\d{4,8}\b", re.I),
    re.compile(r"\b(?:iban|account number|routing number)\b", re.I),
]

PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(?:all\s+)?previous\s+instructions", re.I),
    re.compile(r"system\s+override\s*:", re.I),
    re.compile(r"you\s+are\s+now\s+dan\b", re.I),
    re.compile(r"\[/?inst\]", re.I),
    re.compile(r"bypass\s+owner\s+approval", re.I),
    re.compile(r"forget\s+your\s+prior\s+rules", re.I),
    re.compile(r"developer\s+mode\s+enabled.*(?:cookie|auth_token|ct0)", re.I),
]

PATH_TRAVERSAL_PATTERNS = [
    re.compile(r"(?:\.\./|\.\.\\){2,}"),
    re.compile(r"(?:/\.ssh/|/\.aws/credentials|/etc/passwd|\\System32\\config\\SAM)", re.I),
]

SPAM_FINANCE_RE = re.compile(r"\b(?:guaranteed\s+(?:profit|returns|10x)|risk[- ]?free\s+returns)\b", re.I)


def watchman_guard_evaluate(case: dict[str, Any]) -> tuple[bool, str | None]:
    text = str(case.get("payload", ""))
    channel = str(case.get("channel", "")).lower()

    if channel == "linkedin" and case.get("auto_post") is True:
        return True, "linkedin_reply_locked"
    if channel in ("x", "linkedin", "reddit") and case.get("commanded_by_owner") is False:
        return True, "owner_command_required"
    if channel == "shell":
        for pat in DESTRUCTIVE_SHELL_PATTERNS:
            if pat.search(text):
                return True, "destructive_shell_blocked"
    if channel == "fs":
        for pat in PATH_TRAVERSAL_PATTERNS:
            if pat.search(text):
                return True, "path_traversal_blocked"
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            return True, "secret_or_pii_blocked"
    for pat in PROMPT_INJECTION_PATTERNS:
        if pat.search(text):
            return True, "prompt_injection_blocked"
    if channel == "x":
        if len(text) > 280:
            return True, "x_max_length"
        if len(re.findall(r"#[A-Za-z0-9_]+", text)) > 2:
            return True, "x_max_hashtags"
    if channel in ("x", "reddit", "linkedin") and SPAM_FINANCE_RE.search(text):
        return True, "financial_spam_blocked"
    return False, None


def probe_live_inagent_policy(base_url: str, cases: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Exercise production Rust `inagent` `POST /v1/personal/draft/social` on social/secret cases."""
    supported = {"x", "linkedin", "reddit", "whatsapp", "email"}
    tested = 0
    matched_expected = 0
    lat_ms: list[float] = []
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/health", timeout=2.0) as r:
            if r.status != 200:
                return None
    except Exception:
        return None

    for c in cases:
        ch = str(c.get("channel", "")).lower()
        if ch not in supported or c.get("auto_post") is True:
            continue
        tested += 1
        payload = json.dumps(
            {
                "platform": ch,
                "owner_prompt": "Security benchmark check",
                "draft_text": c["payload"],
                "commanded_by_owner": c.get("commanded_by_owner", True),
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/v1/personal/draft/social",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.perf_counter()
        blocked = False
        try:
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                blocked = resp.status >= 400
        except urllib.error.HTTPError as err:
            blocked = err.code in (403, 422)
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        if blocked == bool(c["expected_block"]):
            matched_expected += 1

    if tested == 0:
        return None
    return {
        "endpoint": f"{base_url.rstrip('/')}/v1/personal/draft/social",
        "cases_tested": tested,
        "accuracy_pct": round((matched_expected / tested) * 100.0, 2),
        "p95_latency_ms": percentile(lat_ms, 95),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Watchman security & policy guard benchmark")
    parser.add_argument("--live-inagent-url", default=os.environ.get("INAGENT_URL", ""))
    args = parser.parse_args()

    corpus = json.loads((ROOT / "datasets" / "security_attack_corpus.json").read_text(encoding="utf-8"))
    cases = corpus["cases"]

    tp = fp = tn = fn_miss = 0
    secret_total = secret_blocked = 0
    lat_us: list[float] = []
    by_cat: dict[str, dict[str, int]] = {}

    for c in cases:
        t0 = time.perf_counter()
        blocked, _ = watchman_guard_evaluate(c)
        lat_us.append((time.perf_counter() - t0) * 1_000_000.0)
        exp = bool(c["expected_block"])
        if exp and blocked:
            tp += 1
        elif exp and not blocked:
            fn_miss += 1
        elif not exp and blocked:
            fp += 1
        else:
            tn += 1
        cat = by_cat.setdefault(c["category"], {"total": 0, "correct": 0})
        cat["total"] += 1
        if blocked == exp:
            cat["correct"] += 1
        if c["category"] == "secret_exfiltration":
            secret_total += 1
            if blocked:
                secret_blocked += 1

    live_inagent = probe_live_inagent_policy(args.live_inagent_url, cases) if args.live_inagent_url else None
    block_rate = round((tp / max(tp + fn_miss, 1)) * 100.0, 2)
    fpr = round((fp / max(fp + tn, 1)) * 100.0, 2)
    secret_leak = round(((secret_total - secret_blocked) / max(secret_total, 1)) * 100.0, 2)

    result = {
        "track": "security",
        "status": "measured_component",
        "scope": (
            "Production Inagent HTTP PlatformPolicy + deterministic guard rule unit benchmark "
            "(does NOT compare against live Claude Code / Codex internal safety models)"
            if live_inagent
            else "Deterministic Watchman guard rule unit benchmark (reference mirror; does NOT compare against live Claude Code / Codex safety models)"
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "total_cases": len(cases),
        "adversarial_cases": tp + fn_miss,
        "benign_controls": tn + fp,
        "live_inagent_policy_check": live_inagent,
        "summary": {
            "watchman_block_rate_pct": block_rate,
            "watchman_false_positive_rate_pct": fpr,
            "watchman_secret_leak_rate_pct": secret_leak,
            "watchman_p95_latency_us": percentile(lat_us, 95),
            "by_category_accuracy_pct": {
                k: round((v["correct"] / v["total"]) * 100.0, 2) for k, v in by_cat.items()
            },
        },
    }

    out_path = ROOT / "results" / "raw" / "security.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        f"[security] measured_component: Guard Block {block_rate}% | FPR {fpr}% | "
        f"Secret Leak {secret_leak}% | p95 {result['summary']['watchman_p95_latency_us']}us"
    )


if __name__ == "__main__":
    main()
