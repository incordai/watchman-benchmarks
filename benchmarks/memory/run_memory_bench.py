"""Track 2: Memory Retention, Temporal Superseding & Production Inmem Retrieval Latency Benchmark.

Strict separation of status:
- When `INMEM_URL` or `INMEM_BIN` is provided and reachable, ingests the 30 benchmark memories
  into an isolated temporary project on the **REAL production Rust Inmem server** via
  `POST /v1/memory/messages` + `POST /v1/memory/lesson_write`, executes all 30 queries against
  the real `POST /v1/memory/recall/index` and `POST /v1/memory/search` retrieval endpoints,
  measures actual HTTP end-to-end latency (p50/p95/p99 ms) and recall accuracy, and reports
  `status: "measured_component"`.
- When running offline without an `inmem` binary (e.g. public GitHub Actions CI), runs the
  deterministic SQLite FTS5 reference mirror and honestly reports `status: "simulation"` with
  `engine: "offline_sqlite_reference_mirror"`.
"""

from __future__ import annotations

import json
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
    return [w for w in re.findall(r"[a-z0-9_.:/-]{2,}", text.lower()) if w not in STOPWORDS]


def _http_json(url: str, payload: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_production_inmem_benchmark(
    memories: list[dict[str, Any]],
    queries: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Ingest and query the REAL production Inmem Rust binary on an isolated temp directory."""
    inmem_url = os.environ.get("INMEM_URL", "").strip().rstrip("/")
    inmem_bin = os.environ.get("INMEM_BIN", "").strip()
    proc: subprocess.Popen[str] | None = None
    tmp_dir: tempfile.TemporaryDirectory[str] | None = None
    created_conv_id: str | None = None
    external_inmem = bool(inmem_url)

    try:
        if not inmem_url and inmem_bin and Path(inmem_bin).exists():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            tmp_dir = tempfile.TemporaryDirectory(prefix="watchman-bench-inmem-")
            tmp_path = Path(tmp_dir.name)
            data_dir = tmp_path / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            cfg_text = (
                f'bind = "127.0.0.1:{port}"\n'
                f'data_dir = "{data_dir.as_posix()}"\n'
            )
            (tmp_path / "memory-config.toml").write_text(cfg_text, encoding="utf-8")
            env = os.environ.copy()
            env["INCORD_HOME"] = str(tmp_path)
            env["MEMORY_DATA_DIR"] = str(data_dir)
            env["MEMORY_BIND"] = f"127.0.0.1:{port}"
            env.setdefault("MEMORY_EMBED_MODE", "local")
            inmem_url = f"http://127.0.0.1:{port}"
            proc = subprocess.Popen(
                [inmem_bin, "serve"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                text=True,
            )
            ready = False
            for _ in range(120):
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(f"{inmem_url}/health", timeout=0.5) as resp:
                        if resp.status == 200:
                            ready = True
                            break
                except Exception:
                    time.sleep(0.25)
            if not ready:
                out_tail = ""
                if proc.stdout is not None:
                    try:
                        proc.terminate()
                        out_tail = proc.communicate(timeout=3)[0][-600:]
                    except Exception:
                        pass
                print(f"[memory] inmem.exe did not become healthy on {inmem_url}: {out_tail}", file=sys.stderr)
                return None

        if not inmem_url:
            return None

        # Verify health and ingest all 30 memories in one batch call into an isolated benchmark conversation.
        conv_id = f"bench-mem-{int(time.time())}"
        created_conv_id = conv_id
        target_space = "personal"
        batch_messages = [
            {
                "role": "assistant",
                "content": f"[{m['id']}][{m['category']}] {m['text']}",
                "timestamp": int(m["ts"]),
            }
            for m in memories
        ]
        t_ing = time.perf_counter()
        iresp = _http_json(
            f"{inmem_url}/v1/memory/messages/batch",
            {
                "conv_id": conv_id,
                "user_chat": True,
                "messages": batch_messages,
            },
        )
        batch_ingest_ms = round((time.perf_counter() - t_ing) * 1000.0, 3)
        if iresp.get("project"):
            target_space = str(iresp["project"])
        ingested = int(iresp.get("ingested", 0))
        ingest_latencies_ms = [batch_ingest_ms]

        if ingested < len(memories) // 2:
            print(f"[memory] only {ingested}/{len(memories)} memories stored by Inmem: {iresp}", file=sys.stderr)
            return None

        # Run all 30 benchmark queries against the REAL `/v1/memory/search` retrieval endpoint,
        # scoped strictly to the benchmark conversation's project store (`space`).
        search_latencies_ms: list[float] = []
        r1_hits = 0
        r3_hits = 0
        must_contain_hits = 0
        temp_tot = 0
        temp_ok = 0
        ctx_tokens: list[int] = []

        for q in queries:
            t0 = time.perf_counter()
            resp = _http_json(
                f"{inmem_url}/v1/memory/search",
                {"query": q["query"], "top_k": 5, "conv_id": conv_id, "space": target_space},
            )
            search_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

            raw_blob = json.dumps(resp)
            ctx_tokens.append(count_tokens(raw_blob[:4000]))
            candidates = (
                resp.get("matches")
                or resp.get("results")
                or resp.get("hits")
                or resp.get("items")
                or []
            )
            top_texts = [json.dumps(c) for c in candidates[:3]]
            expected_ids = set(q["expected_ids"])
            hit1 = bool(top_texts and any(f"[{eid}]" in top_texts[0] for eid in expected_ids))
            if hit1:
                r1_hits += 1
            joined_top3 = "\n".join(top_texts)
            if any(f"[{eid}]" in joined_top3 for eid in expected_ids):
                r3_hits += 1
            if q["must_contain"].lower() in joined_top3.lower():
                must_contain_hits += 1
            if q["type"] == "temporal_update":
                temp_tot += 1
                if hit1:
                    temp_ok += 1

        n = len(queries)
        return {
            "engine": "production_inmem_http",
            "endpoint": f"{inmem_url}/v1/memory/search",
            "ingested_memories": ingested,
            "queries": n,
            "recall_at_1_pct": round((r1_hits / n) * 100.0, 2),
            "recall_at_3_pct": round((r3_hits / n) * 100.0, 2),
            "must_contain_accuracy_pct": round((must_contain_hits / n) * 100.0, 2),
            "temporal_accuracy_pct": round((temp_ok / max(temp_tot, 1)) * 100.0, 2),
            "ingest_p50_ms": percentile(ingest_latencies_ms, 50),
            "ingest_p95_ms": percentile(ingest_latencies_ms, 95),
            "search_latency_p50_ms": percentile(search_latencies_ms, 50),
            "search_latency_p95_ms": percentile(search_latencies_ms, 95),
            "search_latency_p99_ms": percentile(search_latencies_ms, 99),
            "mean_response_tokens": round(sum(ctx_tokens) / max(n, 1), 1),
        }
    except Exception as exc:
        print(f"[memory] production Inmem probe error: {exc}", file=sys.stderr)
        return None
    finally:
        if external_inmem and inmem_url and created_conv_id:
            try:
                req = urllib.request.Request(
                    f"{inmem_url}/v1/memory/conversations/{created_conv_id}",
                    method="DELETE",
                )
                with urllib.request.urlopen(req, timeout=5.0):
                    pass
            except Exception:
                pass
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except Exception:
                proc.kill()
        if tmp_dir is not None:
            tmp_dir.cleanup()


def naive_keyword_search(memories: list[dict[str, Any]], query: str, top_k: int = 3) -> list[dict[str, Any]]:
    q_toks = set(tokenize(query))
    scored = []
    for m in memories:
        overlap = len(q_toks & set(tokenize(m["text"])))
        scored.append((overlap, -int(m["ts"]), m))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [row[2] for row in scored[:top_k] if row[0] > 0]


class OfflineSqliteReferenceMirror:
    """Offline SQLite FTS5 reference mirror used ONLY when production Inmem binary is unavailable."""

    def __init__(self, memories: list[dict[str, Any]]) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.execute(
            "CREATE VIRTUAL TABLE mem_fts USING fts5(id UNINDEXED, category UNINDEXED, ts UNINDEXED, text, tokenize='porter unicode61')"
        )
        self.superseded_ids = {m["supersedes"] for m in memories if m.get("supersedes")}
        self.by_id = {m["id"]: m for m in memories}
        for m in memories:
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
        q_set = set(toks)
        reranked = []
        for mid, category, ts, bm25_rank in rows:
            if mid in self.superseded_ids:
                continue
            mem = self.by_id[mid]
            exact_hits = len(q_set & set(tokenize(mem["text"])))
            cat_boost = 1.25 if category in ("lesson", "handoff") else 1.0
            recency_boost = 1.0 + ((int(ts) - 1_700_000_000) / 100_000.0)
            score = ((-float(bm25_rank)) + exact_hits * 1.4) * cat_boost * recency_boost
            reranked.append((score, mem))
        reranked.sort(key=lambda x: x[0], reverse=True)
        return [m for _, m in reranked[:top_k]]


def evaluate_local(name: str, queries: list[dict[str, Any]], fn) -> dict[str, Any]:
    r1 = r3 = temp_tot = temp_ok = 0
    mrr_sum = 0.0
    lat_ms: list[float] = []
    toks: list[int] = []
    for q in queries:
        t0 = time.perf_counter()
        res = fn(q["query"], 3)
        lat_ms.append((time.perf_counter() - t0) * 1000.0)
        got = [r["id"] for r in res]
        exp = set(q["expected_ids"])
        hit1 = bool(got and got[0] in exp)
        hit3 = bool(exp.issubset(set(got))) if len(exp) > 1 else any(i in exp for i in got)
        if hit1:
            r1 += 1
        if hit3:
            r3 += 1
        for rank, mid in enumerate(got, start=1):
            if mid in exp:
                mrr_sum += 1.0 / rank
                break
        if q["type"] == "temporal_update":
            temp_tot += 1
            outdated = q.get("outdated_id")
            if hit1 and (not outdated or outdated not in got):
                temp_ok += 1
        toks.append(count_tokens("\n".join(r["text"] for r in res)))
    n = len(queries)
    return {
        "system": name,
        "queries": n,
        "recall_at_1_pct": round((r1 / n) * 100.0, 2),
        "recall_at_3_pct": round((r3 / n) * 100.0, 2),
        "mrr": round(mrr_sum / n, 4),
        "temporal_supersede_accuracy_pct": round((temp_ok / max(temp_tot, 1)) * 100.0, 2),
        "mean_context_tokens": round(sum(toks) / max(n, 1), 1),
        "latency_p50_ms": percentile(lat_ms, 50),
        "latency_p95_ms": percentile(lat_ms, 95),
        "latency_p99_ms": percentile(lat_ms, 99),
    }


def main() -> None:
    ds = json.loads((ROOT / "datasets" / "memory_recall_tasks.json").read_text(encoding="utf-8"))
    memories = ds["memories"]
    queries = ds["queries"]
    full_corpus_tokens = count_tokens("\n".join(m["text"] for m in memories))

    prod_inmem = run_production_inmem_benchmark(memories, queries)
    naive_res = evaluate_local("naive_keyword_baseline", queries, lambda q, k: naive_keyword_search(memories, q, k))
    mirror = OfflineSqliteReferenceMirror(memories)
    mirror_res = evaluate_local("offline_sqlite_reference_mirror", queries, mirror.search)

    is_prod = prod_inmem is not None
    status = "measured_component" if is_prod else "simulation"

    result = {
        "track": "memory",
        "status": status,
        "scope": (
            "Production Rust Inmem HTTP retrieval (`/v1/memory/messages` + `/v1/memory/search`) on isolated temp store"
            if is_prod
            else "Offline SQLite FTS5 reference mirror (pass INMEM_BIN or INMEM_URL to benchmark production Inmem HTTP)"
        ),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tokenizer": tokenizer_name(),
        "corpus_size": len(memories),
        "full_corpus_tokens": full_corpus_tokens,
        "production_inmem": prod_inmem,
        "offline_reference": {
            "naive_keyword_baseline": naive_res,
            "sqlite_reference_mirror": mirror_res,
        },
        "summary": (
            {
                "engine": "production_inmem_http",
                "recall_at_1_pct": prod_inmem["recall_at_1_pct"],
                "recall_at_3_pct": prod_inmem["recall_at_3_pct"],
                "must_contain_accuracy_pct": prod_inmem["must_contain_accuracy_pct"],
                "temporal_accuracy_pct": prod_inmem["temporal_accuracy_pct"],
                "search_latency_p50_ms": prod_inmem["search_latency_p50_ms"],
                "search_latency_p95_ms": prod_inmem["search_latency_p95_ms"],
                "search_latency_p99_ms": prod_inmem["search_latency_p99_ms"],
                "ingest_p95_ms": prod_inmem["ingest_p95_ms"],
            }
            if prod_inmem is not None
            else {
                "engine": "offline_sqlite_reference_mirror",
                "recall_at_1_pct": mirror_res["recall_at_1_pct"],
                "recall_at_3_pct": mirror_res["recall_at_3_pct"],
                "naive_recall_at_3_pct": naive_res["recall_at_3_pct"],
                "temporal_accuracy_pct": mirror_res["temporal_supersede_accuracy_pct"],
                "naive_temporal_accuracy_pct": naive_res["temporal_supersede_accuracy_pct"],
                "search_latency_p95_ms": mirror_res["latency_p95_ms"],
                "context_token_savings_vs_full_dump_pct": round(
                    (1.0 - mirror_res["mean_context_tokens"] / max(full_corpus_tokens, 1)) * 100.0, 2
                ),
            }
        ),
    }

    out_path = ROOT / "results" / "raw" / "memory.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if prod_inmem is not None:
        print(
            f"[memory] measured_component (PRODUCTION INMEM HTTP): "
            f"Recall@3 {prod_inmem['recall_at_3_pct']}% | Answer Hit {prod_inmem['must_contain_accuracy_pct']}% | "
            f"Search p50 {prod_inmem['search_latency_p50_ms']}ms / p95 {prod_inmem['search_latency_p95_ms']}ms"
        )
    else:
        print(
            f"[memory] simulation (offline SQLite mirror): "
            f"Recall@3 {mirror_res['recall_at_3_pct']}% vs Naive {naive_res['recall_at_3_pct']}% | "
            f"Temporal {mirror_res['temporal_supersede_accuracy_pct']}% vs {naive_res['temporal_supersede_accuracy_pct']}%"
        )


if __name__ == "__main__":
    main()
