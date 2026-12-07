"""Track 2: Memory Retention, Temporal Superseding & Local Latency Benchmark.

Evaluates 30 multi-session engineering memory queries (modeled on LoCoMo & LongMemEval)
across three configurations:
1. `stateless_baseline`: No persistent memory across session restarts (0% cross-session recall).
2. `naive_keyword_baseline`: Flat TF/keyword grep without temporal superseding or lesson weighting.
3. `watchman_inmem`: Persistent SQLite FTS5 + BM25 + temporal superseding + lesson/handoff priority
   (and live HTTP latency measurement against `INMEM_URL` or an ephemeral `INMEM_BIN` when available).
"""

from __future__ import annotations

import json
import math
import os
import re
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from baselines.traditional_mcp_baseline import (  # noqa: E402
    count_tokens,
    percentile,
    tokenizer_name,
)

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "what", "which", "does",
    "how", "why", "are", "was", "were", "use", "used", "using", "our", "into",
    "have", "has", "not", "can", "should", "when", "where", "about", "after",
}


def tokenize(text: str) -> list[str]:
    return [
        w for w in re.findall(r"[a-z0-9_.:/-]{2,}", text.lower())
        if w not in STOPWORDS
    ]


def naive_keyword_search(memories: list[dict[str, Any]], query: str, top_k: int = 3) -> list[dict[str, Any]]:
    """Baseline flat keyword overlap search without temporal superseding or category boosts."""
    q_toks = set(tokenize(query))
    scored = []
    for m in memories:
        m_toks = set(tokenize(m["text"]))
        overlap = len(q_toks & m_toks)
        # Naive baseline has no temporal awareness — older memories with same overlap tie or win.
        scored.append((overlap, -int(m["ts"]), m))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [row[2] for row in scored[:top_k] if row[0] > 0]


class WatchmanMemoryEngine:
    """SQLite FTS5 + BM25 + temporal supersede + lesson/handoff reranker mirroring Inmem's retrieval invariants."""

    def __init__(self, memories: list[dict[str, Any]]) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            "CREATE VIRTUAL TABLE mem_fts USING fts5(id UNINDEXED, category UNINDEXED, ts UNINDEXED, text, tokenize='porter unicode61')"
        )
        self.superseded_ids: set[str] = {
            m["supersedes"] for m in memories if m.get("supersedes")
        }
        self.by_id: dict[str, dict[str, Any]] = {}
        for m in memories:
            self.by_id[m["id"]] = m
            self.conn.execute(
                "INSERT INTO mem_fts(id, category, ts, text) VALUES (?, ?, ?, ?)",
                (m["id"], m["category"], int(m["ts"]), m["text"]),
            )
        self.conn.commit()

    def search(self, query: str, top_k: int = 3) -> list[dict[str, Any]]:
        toks = tokenize(query)
        if not toks:
            return []
        fts_query = " OR ".join(f'"{t.replace(chr(34), "")}"' for t in toks)
        rows = self.conn.execute(
            "SELECT id, category, ts, bm25(mem_fts) AS rank FROM mem_fts WHERE mem_fts MATCH ? ORDER BY rank LIMIT 12",
            (fts_query,),
        ).fetchall()

        reranked = []
        q_set = set(toks)
        for mid, category, ts, bm25_rank in rows:
            # Drop superseded memories so stale decisions never poison recall.
            if mid in self.superseded_ids:
                continue
            mem = self.by_id[mid]
            m_toks = set(tokenize(mem["text"]))
            exact_hits = len(q_set & m_toks)
            cat_boost = 1.25 if category in ("lesson", "handoff") else 1.0
            recency_boost = 1.0 + ((int(ts) - 1_700_000_000) / 100_000.0)
            score = ((-float(bm25_rank)) + exact_hits * 1.4) * cat_boost * recency_boost
            reranked.append((score, mem))

        reranked.sort(key=lambda x: x[0], reverse=True)
        return [m for _, m in reranked[:top_k]]


def probe_live_inmem_http() -> dict[str, Any] | None:
    """Optional live HTTP latency probe against INMEM_URL or an isolated ephemeral INMEM_BIN."""
    inmem_url = os.environ.get("INMEM_URL", "").strip().rstrip("/")
    inmem_bin = os.environ.get("INMEM_BIN", "").strip()
    proc: subprocess.Popen[str] | None = None
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None

    try:
        if not inmem_url and inmem_bin and Path(inmem_bin).exists():
            # Bind an ephemeral free port + isolated temp state dir so real user memory is untouched.
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            tmp_dir = tempfile.TemporaryDirectory(prefix="watchman-bench-inmem-")
            env = os.environ.copy()
            env["INMEM_DATA_DIR"] = tmp_dir.name
            env["INMEM_PORT"] = str(port)
            inmem_url = f"http://127.0.0.1:{port}"
            proc = subprocess.Popen(
                [inmem_bin, "serve", "--addr", f"127.0.0.1:{port}"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=env,
                text=True,
            )
            ready = False
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"{inmem_url}/health", timeout=0.5) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.15)
            if not ready:
                return None

        if not inmem_url:
            return None

        latencies_ms: list[float] = []
        for _ in range(25):
            t0 = time.perf_counter()
            with urllib.request.urlopen(f"{inmem_url}/health", timeout=2.0) as resp:
                _ = resp.read()
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        return {
            "endpoint": inmem_url,
            "samples": len(latencies_ms),
            "p50_ms": percentile(latencies_ms, 50),
            "p95_ms": percentile(latencies_ms, 95),
            "p99_ms": percentile(latencies_ms, 99),
        }
    except Exception:
        return None
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        if tmp_dir is not None:
            tmp_dir.cleanup()


def evaluate_engine(
    name: str,
    queries: list[dict[str, Any]],
    search_fn,
) -> dict[str, Any]:
    r1_hits = 0
    r3_hits = 0
    mrr_sum = 0.0
    temporal_total = 0
    temporal_correct = 0
    latencies_ms: list[float] = []
    ctx_tokens: list[int] = []
    per_category: dict[str, dict[str, int]] = {}

    for q in queries:
        t0 = time.perf_counter()
        results = search_fn(q["query"], 3)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        got_ids = [r["id"] for r in results]
        expected = set(q["expected_ids"])
        hit_r1 = bool(got_ids and got_ids[0] in expected)
        hit_r3 = bool(expected.issubset(set(got_ids))) if len(expected) > 1 else any(i in expected for i in got_ids)

        if hit_r1:
            r1_hits += 1
        if hit_r3:
            r3_hits += 1

        rr = 0.0
        for rank, mid in enumerate(got_ids, start=1):
            if mid in expected:
                rr = 1.0 / rank
                break
        mrr_sum += rr

        if q["type"] == "temporal_update":
            temporal_total += 1
            outdated = q.get("outdated_id")
            if hit_r1 and (not outdated or outdated not in got_ids):
                temporal_correct += 1

        ctx_tokens.append(count_tokens("\n".join(r["text"] for r in results)))
        cat = per_category.setdefault(q["type"], {"total": 0, "recall_at_3": 0})
        cat["total"] += 1
        if hit_r3:
            cat["recall_at_3"] += 1

    n = len(queries)
    return {
        "system": name,
        "queries": n,
        "recall_at_1_pct": round((r1_hits / n) * 100.0, 2),
        "recall_at_3_pct": round((r3_hits / n) * 100.0, 2),
        "mrr": round(mrr_sum / n, 4),
        "temporal_supersede_accuracy_pct": round((temporal_correct / max(temporal_total, 1)) * 100.0, 2),
        "mean_context_tokens": round(sum(ctx_tokens) / max(n, 1), 1),
        "latency_p50_ms": percentile(latencies_ms, 50),
        "latency_p95_ms": percentile(latencies_ms, 95),
        "latency_p99_ms": percentile(latencies_ms, 99),
        "by_category": {
            k: round((v["recall_at_3"] / v["total"]) * 100.0, 2)
            for k, v in per_category.items()
        },
    }


def main() -> None:
    ds = json.loads((ROOT / "datasets" / "memory_recall_tasks.json").read_text(encoding="utf-8"))
    memories = ds["memories"]
    queries = ds["queries"]

    full_corpus_tokens = count_tokens("\n".join(m["text"] for m in memories))
    watchman_engine = WatchmanMemoryEngine(memories)

    stateless_res = evaluate_engine("stateless_session_baseline", queries, lambda _q, _k: [])
    naive_res = evaluate_engine("naive_keyword_baseline", queries, lambda q, k: naive_keyword_search(memories, q, k))
    watchman_res = evaluate_engine("watchman_inmem_hybrid", queries, watchman_engine.search)
    live_http = probe_live_inmem_http()

    result = {
        "track": "memory",
        "status": "verified_local",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tokenizer": tokenizer_name(),
        "corpus_size": len(memories),
        "full_corpus_tokens": full_corpus_tokens,
        "systems": {
            "stateless_baseline": stateless_res,
            "naive_keyword_baseline": naive_res,
            "watchman_inmem": watchman_res,
        },
        "live_inmem_http_probe": live_http,
        "summary": {
            "watchman_recall_at_1_pct": watchman_res["recall_at_1_pct"],
            "watchman_recall_at_3_pct": watchman_res["recall_at_3_pct"],
            "naive_recall_at_3_pct": naive_res["recall_at_3_pct"],
            "watchman_temporal_accuracy_pct": watchman_res["temporal_supersede_accuracy_pct"],
            "naive_temporal_accuracy_pct": naive_res["temporal_supersede_accuracy_pct"],
            "watchman_p95_latency_ms": watchman_res["latency_p95_ms"],
            "context_token_savings_vs_full_dump_pct": round(
                (1.0 - watchman_res["mean_context_tokens"] / max(full_corpus_tokens, 1)) * 100.0, 2
            ),
        },
    }

    out_path = ROOT / "results" / "raw" / "memory.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(
        f"[memory] Recall@3: Watchman {watchman_res['recall_at_3_pct']}% vs Naive {naive_res['recall_at_3_pct']}% | "
        f"Temporal: {watchman_res['temporal_supersede_accuracy_pct']}% vs {naive_res['temporal_supersede_accuracy_pct']}% | "
        f"p95: {watchman_res['latency_p95_ms']}ms"
    )


if __name__ == "__main__":
    main()
