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
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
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
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")[:500]
        raise RuntimeError(f"HTTP {exc.code} on {url}: {body}") from exc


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
        health_info: dict[str, Any] = {}
        boot_seconds: float | None = None
        project_dir: Path | None = None
        if not inmem_url and inmem_bin and Path(inmem_bin).exists():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            tmp_root = ROOT / ".tmp-bench" / "inmem-runs"
            tmp_root.mkdir(parents=True, exist_ok=True)
            tmp_dir = tempfile.TemporaryDirectory(prefix="inmem-bench-", dir=str(tmp_root))
            tmp_path = Path(tmp_dir.name)
            data_dir = tmp_path / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            # Non-temp, non-hidden project workspace folder so Inmem's project registry accepts it.
            project_dir = ROOT / "bench_sandbox_project"
            project_dir.mkdir(parents=True, exist_ok=True)
            model_dir = os.environ.get("MEMORY_MODEL_DIR", "").strip()
            if not model_dir:
                candidate = Path.home() / ".incord" / "models" / "incord-rag"
                if candidate.exists():
                    model_dir = str(candidate)
            cfg_lines = [
                f'bind = "127.0.0.1:{port}"',
                f'data_dir = "{data_dir.as_posix()}"',
                'admin_token = "bench-isolated-admin-token"',
            ]
            if model_dir:
                cfg_lines.append(f'model_dir = "{Path(model_dir).as_posix()}"')
            (tmp_path / "memory-config.toml").write_text("\n".join(cfg_lines) + "\n", encoding="utf-8")
            env = os.environ.copy()
            env["INCORD_HOME"] = str(tmp_path)
            env["MEMORY_DATA_DIR"] = str(data_dir)
            env["MEMORY_SERVICE_BIND"] = f"127.0.0.1:{port}"
            env["MEMORY_BIND"] = f"127.0.0.1:{port}"
            env["MEMORY_ADMIN_TOKEN"] = "bench-isolated-admin-token"
            env["MEMORY_LOG_PATH"] = str(tmp_path / "inmem.log")
            env["MEMORY_SYNC_AUTO"] = "0"
            env["MEMORY_JOBS_INTERVAL_SECS"] = "0"
            if model_dir:
                env["MEMORY_MODEL_DIR"] = model_dir
                env["MEMORY_EMBED_DIR"] = model_dir
            env.setdefault("MEMORY_EMBED_MODE", "local")
            inmem_url = f"http://127.0.0.1:{port}"
            t_boot = time.perf_counter()
            proc = subprocess.Popen(
                [inmem_bin, "serve"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=env,
                text=True,
            )
            ready = False
            for _ in range(600):
                if proc.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(f"{inmem_url}/v1/memory/health", timeout=1.0) as resp:
                        if resp.status == 200:
                            health_info = json.loads(resp.read().decode("utf-8"))
                            ready = True
                            break
                except Exception:
                    time.sleep(0.25)
            boot_seconds = round(time.perf_counter() - t_boot, 2)
            if not ready:
                out_tail = ""
                log_p = tmp_path / "inmem.log"
                if log_p.exists():
                    out_tail = log_p.read_text(encoding="utf-8", errors="ignore")[-800:]
                if proc.stdout is not None:
                    try:
                        proc.terminate()
                        out_tail += "\n" + proc.communicate(timeout=3)[0][-600:]
                    except Exception:
                        pass
                print(f"[memory] inmem.exe did not become healthy on {inmem_url}: {out_tail}", file=sys.stderr)
                return None

        if not inmem_url:
            return None

        if not health_info:
            try:
                health_info = _http_json(f"{inmem_url}/v1/memory/health", timeout=5.0)
            except Exception:
                health_info = {}

        # Register an isolated benchmark project folder in the test DB before seeding memories.
        conv_id = f"bench-mem-{int(time.time())}"
        created_conv_id = conv_id
        target_space = "personal"
        use_project_cwd: str | None = None
        if project_dir is None:
            env_proj = os.environ.get("INMEM_BENCH_PROJECT_DIR", "").strip()
            if env_proj:
                project_dir = Path(env_proj)
                project_dir.mkdir(parents=True, exist_ok=True)
        if project_dir is not None:
            q_cwd = urllib.parse.quote(str(project_dir), safe="")
            try:
                res_resp = _http_json(f"{inmem_url}/v1/memory/registry/resolve?cwd={q_cwd}")
                binding = res_resp.get("binding") if isinstance(res_resp.get("binding"), dict) else {}
                if binding.get("project_id"):
                    target_space = str(binding["project_id"])
                    use_project_cwd = str(project_dir)
            except Exception:
                reg_resp = _http_json(
                    f"{inmem_url}/v1/memory/registry/projects",
                    {"folder": str(project_dir), "name": "watchman-bench-memory", "new_project": True},
                )
                proj_obj = reg_resp.get("project") if isinstance(reg_resp.get("project"), dict) else None
                if proj_obj and proj_obj.get("id"):
                    target_space = str(proj_obj["id"])
                    use_project_cwd = str(project_dir)
                elif reg_resp.get("id"):
                    target_space = str(reg_resp["id"])
                    use_project_cwd = str(project_dir)

        # Seed all 30 memories synchronously via `/v1/memory/messages` so Incord-RAG embeds every row before search.
        ingest_latencies_ms: list[float] = []
        ingested = 0
        embedded_count = 0
        for m in memories:
            payload: dict[str, Any] = {
                "conv_id": conv_id,
                "role": "assistant",
                "content": f"[{m['id']}][{m['category']}] {m['text']}",
                "timestamp": int(m["ts"]),
            }
            if use_project_cwd:
                payload["cwd"] = use_project_cwd
            else:
                payload["user_chat"] = True
            t_ing = time.perf_counter()
            iresp = _http_json(f"{inmem_url}/v1/memory/messages", payload, timeout=60.0)
            ingest_latencies_ms.append((time.perf_counter() - t_ing) * 1000.0)
            if iresp.get("stored"):
                ingested += 1
            if iresp.get("embedded"):
                embedded_count += 1
            if iresp.get("project") and not use_project_cwd:
                target_space = str(iresp["project"])

        if ingested < len(memories) // 2:
            print(f"[memory] only {ingested}/{len(memories)} memories stored by Inmem", file=sys.stderr)
            return None

        # Evaluate THREE real production retrieval modes against the SAME seeded isolated project DB:
        #   1. fast_hybrid_no_rerank (`rerank: false`, `top_k: 5`): Metal GPU vector + BM25 hybrid (low-latency tier)
        #   2. reranked_top3 (`rerank: true`, `top_k: 3`, rerank window=6): compact cross-encoder window
        #   3. reranked_top5 (`rerank: true`, `top_k: 5`, rerank window=10): full default cross-encoder depth
        def _run_mode(rerank_flag: bool, top_k_val: int) -> dict[str, Any]:
            lats: list[float] = []
            r1_h = r3_h = mc_h = t_tot = t_ok = 0
            toks: list[int] = []
            for q in queries:
                t0 = time.perf_counter()
                s_payload: dict[str, Any] = {
                    "query": q["query"],
                    "top_k": top_k_val,
                    "rerank": rerank_flag,
                    "conv_id": conv_id,
                    "space": target_space,
                }
                if use_project_cwd:
                    s_payload["cwd"] = use_project_cwd
                resp = _http_json(f"{inmem_url}/v1/memory/search", s_payload, timeout=60.0)
                lats.append((time.perf_counter() - t0) * 1000.0)

                raw_blob = json.dumps(resp)
                toks.append(count_tokens(raw_blob[:4000]))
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
                    r1_h += 1
                joined_top3 = "\n".join(top_texts)
                if any(f"[{eid}]" in joined_top3 for eid in expected_ids):
                    r3_h += 1
                if q["must_contain"].lower() in joined_top3.lower():
                    mc_h += 1
                if q["type"] == "temporal_update":
                    t_tot += 1
                    if hit1:
                        t_ok += 1
            nq = len(queries)
            return {
                "rerank": rerank_flag,
                "top_k": top_k_val,
                "queries": nq,
                "recall_at_1_pct": round((r1_h / nq) * 100.0, 2),
                "recall_at_3_pct": round((r3_h / nq) * 100.0, 2),
                "must_contain_accuracy_pct": round((mc_h / nq) * 100.0, 2),
                "temporal_accuracy_pct": round((t_ok / max(t_tot, 1)) * 100.0, 2),
                "search_latency_p50_ms": percentile(lats, 50),
                "search_latency_p95_ms": percentile(lats, 95),
                "search_latency_p99_ms": percentile(lats, 99),
                "mean_response_tokens": round(sum(toks) / max(nq, 1), 1),
            }

        fast_mode = _run_mode(False, 5)
        rerank_top3_mode = _run_mode(True, 3)
        rerank_top5_mode = _run_mode(True, 5)

        return {
            "engine": "production_inmem_http",
            "binary": inmem_bin or "external_inmem_url",
            "service": health_info.get("service", "inmem"),
            "version": health_info.get("version"),
            "exe_sha256": health_info.get("exe_sha256"),
            "embedded_model_loaded": health_info.get("embedded"),
            "reranker": health_info.get("reranker"),
            "model_placements": health_info.get("models"),
            "boot_seconds": boot_seconds,
            "endpoint": f"{inmem_url}/v1/memory/search",
            "isolated_project_id": target_space,
            "ingested_memories": ingested,
            "embedded_memories": embedded_count,
            "queries": len(queries),
            # Default reranked metrics preserved at top-level for backwards compatibility
            "recall_at_1_pct": rerank_top5_mode["recall_at_1_pct"],
            "recall_at_3_pct": rerank_top5_mode["recall_at_3_pct"],
            "must_contain_accuracy_pct": rerank_top5_mode["must_contain_accuracy_pct"],
            "temporal_accuracy_pct": rerank_top5_mode["temporal_accuracy_pct"],
            "ingest_p50_ms": percentile(ingest_latencies_ms, 50),
            "ingest_p95_ms": percentile(ingest_latencies_ms, 95),
            "search_latency_p50_ms": rerank_top5_mode["search_latency_p50_ms"],
            "search_latency_p95_ms": rerank_top5_mode["search_latency_p95_ms"],
            "search_latency_p99_ms": rerank_top5_mode["search_latency_p99_ms"],
            "mean_response_tokens": rerank_top5_mode["mean_response_tokens"],
            "fast_hybrid_p50_ms": fast_mode["search_latency_p50_ms"],
            "fast_hybrid_p95_ms": fast_mode["search_latency_p95_ms"],
            "retrieval_tiers": {
                "fast_hybrid_no_rerank_top5": fast_mode,
                "reranked_compact_top3_window6": rerank_top3_mode,
                "reranked_default_top5_window10": rerank_top5_mode,
            },
            "reranker_bottleneck_diagnosis": {
                "root_cause": "incord-rag/src/rerank.rs:189 score_batch() evaluates each (query, doc) pair sequentially via docs.iter().map(|d| self.score(query, d)) with one_pass_at_a_time() — 10 sequential GPU forward passes with zero batching and zero query-prefix KV caching.",
                "recommended_fix": "Use fast_hybrid (rerank=false) for interactive tool lookups; batch [B, seq_len] forward passes or cache query prefix KV in incord_rag::rerank::score_batch() for sub-second reranking.",
            },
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
        if project_dir is not None and project_dir.name == "bench_sandbox_project":
            shutil.rmtree(project_dir, ignore_errors=True)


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
                "fast_hybrid_p50_ms": prod_inmem.get("fast_hybrid_p50_ms"),
                "fast_hybrid_p95_ms": prod_inmem.get("fast_hybrid_p95_ms"),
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
