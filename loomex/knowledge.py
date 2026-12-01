"""Knowledge, RAG, Embedding, Discovery, and RunObserver SPIs with SQLite FTS5/Vector and LlamaIndex adapters."""

import asyncio
from array import array
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import inspect
import json
import math
import os
from pathlib import Path
import re
import sqlite3
from typing import Any, Protocol
from urllib.error import URLError
from urllib.request import Request, urlopen

from .errors import LoomexError


class KnowledgeProviderSPI(Protocol):
    """Scoped knowledge and memory provider with progressive retrieval."""

    def current(self, principal: str) -> str | None: ...
    def authorized(self, principal: str, scope: str | None) -> bool: ...
    def resolve(self, principal: str, scope: str | None, slots: set[str], as_of: str,
                *, detail: str = "full") -> dict: ...
    def expand(self, content_ref: str) -> Any: ...


class EmbeddingProviderSPI(Protocol):
    """Pluggable text embedding provider (HTTP /v1/embeddings or local script such as ONNX bge-m3)."""

    model_id: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...


class RetrievalProviderSPI(Protocol):
    """Pluggable RAG adapter for external engines (LlamaIndex, RAGFlow, Haystack, SQLite FTS5/Hybrid)."""

    async def query(self, namespace: str, query_text: str, *, filters: dict | None = None,
                    top_k: int = 10, detail: str = "summary") -> list[dict]: ...
    async def fetch(self, content_ref: str) -> Any: ...


class RunObserverSPI(Protocol):
    """Event hook emitting structured run trajectories for external Experience/Evolution systems."""

    async def on_run_complete(self, summary: dict) -> None: ...


class AgentDiscoverySPI(Protocol):
    """Optional dynamic capability discovery (e.g., AGNTCY / OASF)."""

    async def discover(self, capability_tags: list[str]) -> dict[str, str]: ...


def load_entrypoint(spec, base_dir=None):
    """Load `path/to/module.py:attr` dynamically from a configured script path."""
    if ":" not in spec:
        raise LoomexError("invalid_input", f"Expected script.py:symbol in {spec!r}")
    file_part, attr = spec.rsplit(":", 1)
    path = Path(file_part)
    if not path.is_absolute() and base_dir is not None:
        rel = Path(base_dir) / path
        if rel.exists():
            path = rel
    if not path.is_file():
        raise LoomexError("invalid_input", f"Missing script file: {path}")
    mod_spec = importlib.util.spec_from_file_location("loomex_user_plugin", path)
    module = importlib.util.module_from_spec(mod_spec)
    mod_spec.loader.exec_module(module)
    if not hasattr(module, attr):
        raise LoomexError("invalid_input", f"Missing symbol {attr!r} in {path}")
    return getattr(module, attr)


class HTTPEmbeddingProvider:
    """Embedding provider for OpenAI/Ollama/vLLM/TEI `/v1/embeddings` endpoints."""

    def __init__(self, url=None, model=None, api_key=None):
        self.url = url or os.getenv("LOOMEX_EMBED_URL")
        self.model_id = model or os.getenv("LOOMEX_EMBED_MODEL") or "default"
        self.api_key = api_key or os.getenv("LOOMEX_EMBED_API_KEY")

    def _embed_sync(self, texts):
        if not self.url or not self.model_id:
            raise LoomexError("model_unavailable", "Set embedding url and model or LOOMEX_EMBED_URL")
        payload = {"model": self.model_id, "input": texts}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        try:
            req = Request(self.url, json.dumps(payload).encode("utf-8"), headers)
            with urlopen(req, timeout=60) as reply:
                data = json.load(reply)["data"]
            return [item["embedding"] for item in sorted(data, key=lambda x: x.get("index", 0))]
        except (URLError, OSError, ValueError, KeyError, TypeError) as exc:
            raise LoomexError("model_error", f"Embedding request failed: {type(exc).__name__}") from exc

    async def embed(self, texts):
        return await asyncio.to_thread(self._embed_sync, list(texts))


class ScriptEmbeddingProvider:
    """Embedding provider backed by a user Python script (`path.py:embed_fn`)."""

    def __init__(self, script_spec, model_id="custom", base_dir=None):
        self.model_id = model_id
        self._fn = load_entrypoint(script_spec, base_dir=base_dir)

    async def embed(self, texts):
        if inspect.iscoroutinefunction(self._fn):
            return await self._fn(list(texts))
        return await asyncio.to_thread(self._fn, list(texts))


def _project_hit(doc_id, namespace, score, summary, text, metadata, detail):
    if detail == "reference":
        return {"id": doc_id, "namespace": namespace, "score": score}
    if detail == "summary":
        return {"id": doc_id, "namespace": namespace, "summary": summary, "score": score, "metadata": metadata}
    return {"id": doc_id, "namespace": namespace, "summary": summary, "text": text, "score": score, "metadata": metadata}


def _cosine(a, b):
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class SQLiteRetrievalProvider:
    """Zero-dependency local RAG retriever using SQLite FTS5 and optional vector hybrid RRF."""

    def __init__(self, db_path=":memory:", embedding=None):
        self.embedding = embedding
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS docs ("
            "id TEXT PRIMARY KEY, namespace TEXT NOT NULL, summary TEXT NOT NULL, "
            "text TEXT NOT NULL, metadata TEXT NOT NULL)"
        )
        self._conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(id UNINDEXED, namespace UNINDEXED, content)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS doc_vectors ("
            "id TEXT PRIMARY KEY, model_id TEXT NOT NULL, vector BLOB NOT NULL)"
        )
        self._conn.commit()

    def index(self, doc_id, namespace, text, *, summary=None, metadata=None, vector=None, model_id=None):
        summary_text = summary if summary is not None else text[:200]
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        self._conn.execute(
            "INSERT OR REPLACE INTO docs (id, namespace, summary, text, metadata) VALUES (?, ?, ?, ?, ?)",
            (doc_id, namespace, summary_text, text, meta_json),
        )
        self._conn.execute("DELETE FROM docs_fts WHERE id = ?", (doc_id,))
        self._conn.execute(
            "INSERT INTO docs_fts (id, namespace, content) VALUES (?, ?, ?)",
            (doc_id, namespace, f"{summary_text}\n{text}"),
        )
        if vector is not None:
            mid = model_id or (self.embedding.model_id if self.embedding else "default")
            blob = array("f", vector).tobytes()
            self._conn.execute(
                "INSERT OR REPLACE INTO doc_vectors (id, model_id, vector) VALUES (?, ?, ?)",
                (doc_id, mid, blob),
            )
        self._conn.commit()

    async def aindex(self, doc_id, namespace, text, *, summary=None, metadata=None):
        vec = (await self.embedding.embed([text]))[0] if self.embedding is not None else None
        self.index(doc_id, namespace, text, summary=summary, metadata=metadata, vector=vec)

    def _fts_sync(self, namespace, query_text, filters, limit):
        tokens = [t.strip() for t in query_text.replace('"', " ").split() if t.strip()]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in tokens)
        rows = self._conn.execute(
            "SELECT d.id, d.namespace, d.summary, d.text, d.metadata, bm25(docs_fts) AS rank "
            "FROM docs_fts JOIN docs d ON d.id = docs_fts.id "
            "WHERE docs_fts MATCH ? AND d.namespace = ? ORDER BY rank LIMIT ?",
            (fts_query, namespace, limit * 4),
        ).fetchall()
        results = []
        for doc_id, ns, summary, text, meta_json, rank in rows:
            meta = json.loads(meta_json)
            if filters and any(meta.get(k) != v for k, v in filters.items()):
                continue
            results.append((doc_id, ns, round(-float(rank), 6), summary, text, meta))
            if len(results) >= limit:
                break
        return results

    def _vector_sync(self, namespace, qvec, model_id, filters, limit):
        rows = self._conn.execute(
            "SELECT d.id, d.namespace, d.summary, d.text, d.metadata, v.vector "
            "FROM doc_vectors v JOIN docs d ON d.id = v.id "
            "WHERE d.namespace = ? AND v.model_id = ?",
            (namespace, model_id),
        ).fetchall()
        scored = []
        for doc_id, ns, summary, text, meta_json, blob in rows:
            meta = json.loads(meta_json)
            if filters and any(meta.get(k) != v for k, v in filters.items()):
                continue
            vec = array("f")
            vec.frombytes(blob)
            scored.append((doc_id, ns, round(_cosine(qvec, vec), 6), summary, text, meta))
        scored.sort(key=lambda item: item[2], reverse=True)
        return scored[:limit]

    async def query(self, namespace, query_text, *, filters=None, top_k=10, detail="summary", mode="auto"):
        use_vec = self.embedding is not None and mode in {"auto", "vector", "hybrid"}
        fts_hits = await asyncio.to_thread(self._fts_sync, namespace, query_text, filters, top_k * 2) if mode != "vector" else []
        vec_hits = []
        if use_vec:
            qvec = (await self.embedding.embed([query_text]))[0]
            vec_hits = await asyncio.to_thread(
                self._vector_sync, namespace, qvec, self.embedding.model_id, filters, top_k * 2
            )
        if not vec_hits:
            return [_project_hit(i, ns, s, sm, tx, m, detail) for i, ns, s, sm, tx, m in fts_hits[:top_k]]
        if not fts_hits:
            return [_project_hit(i, ns, s, sm, tx, m, detail) for i, ns, s, sm, tx, m in vec_hits[:top_k]]
        scores = {}
        docs = {}
        for ranked in (fts_hits, vec_hits):
            for rank_idx, entry in enumerate(ranked):
                doc_id = entry[0]
                docs[doc_id] = entry
                scores[doc_id] = scores.get(doc_id, 0.0) + 1.0 / (60 + rank_idx + 1)
        merged = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:top_k]
        return [_project_hit(docs[i][0], docs[i][1], round(sc, 6), docs[i][3], docs[i][4], docs[i][5], detail) for i, sc in merged]

    async def fetch(self, content_ref):
        row = self._conn.execute(
            "SELECT id, namespace, summary, text, metadata FROM docs WHERE id = ?",
            (content_ref,),
        ).fetchone()
        if not row:
            return None
        doc_id, ns, summary, text, meta_json = row
        return {"id": doc_id, "namespace": ns, "summary": summary, "text": text, "metadata": json.loads(meta_json)}

    def close(self):
        self._conn.close()


class LlamaIndexRetrievalProvider:
    """Thin RetrievalProviderSPI adapter for any LlamaIndex retriever (sync or async)."""

    def __init__(self, retriever, *, default_namespace="default"):
        self.retriever = retriever
        self.default_namespace = default_namespace
        self._cache = {}

    async def query(self, namespace, query_text, *, filters=None, top_k=10, detail="summary"):
        if hasattr(self.retriever, "aretrieve"):
            nodes = await self.retriever.aretrieve(query_text)
        else:
            nodes = await asyncio.to_thread(self.retriever.retrieve, query_text)
        hits = []
        for item in nodes:
            node = getattr(item, "node", item)
            node_id = getattr(node, "node_id", None) or getattr(node, "id_", "")
            meta = dict(getattr(node, "metadata", None) or {})
            if filters and any(meta.get(k) != v for k, v in filters.items()):
                continue
            text = node.get_content() if hasattr(node, "get_content") else str(getattr(node, "text", ""))
            summary = meta.get("summary") or text[:200]
            score = getattr(item, "score", None)
            self._cache[node_id] = {"id": node_id, "namespace": namespace or self.default_namespace,
                                    "summary": summary, "text": text, "metadata": meta}
            hits.append(_project_hit(node_id, namespace or self.default_namespace, score, summary, text, meta, detail))
            if len(hits) >= top_k:
                break
        return hits

    async def fetch(self, content_ref):
        return self._cache.get(content_ref)


def _split_sentences(text: str, max_chars: int) -> list[str]:
    parts = [p.strip() for p in re.split(r"(?<=[。！？.!?])\s+|\n+", text) if p.strip()]
    units = []
    for part in parts:
        if len(part) <= max_chars:
            units.append(part)
        else:
            for start in range(0, len(part), max_chars):
                units.append(part[start:start + max_chars].strip())
    return [u for u in units if u]


def semantic_chunk(text: str, *, max_chars: int = 400, overlap: int = 60) -> list[str]:
    """Split text along Markdown headings, paragraphs, and sentences with bounded overlap."""
    raw = text.strip()
    if not raw:
        return []
    sections = [s.strip() for s in re.split(r"\n(?=#{1,6}\s)", raw) if s.strip()]
    units: list[str] = []
    for sec in sections:
        paras = [p.strip() for p in re.split(r"\n\s*\n", sec) if p.strip()]
        for para in paras:
            if len(para) <= max_chars:
                units.append(para)
            else:
                units.extend(_split_sentences(para, max_chars))

    chunks: list[str] = []
    buf = ""
    for unit in units:
        sep = "\n\n" if buf else ""
        if len(buf) + len(sep) + len(unit) <= max_chars:
            buf = f"{buf}{sep}{unit}"
            continue
        if buf:
            chunks.append(buf)
            tail = buf[-overlap:].strip() if overlap > 0 and len(buf) > overlap else ""
            if tail and len(tail) + 1 + len(unit) <= max_chars:
                buf = f"{tail}\n{unit}"
            else:
                buf = unit
        else:
            chunks.append(unit)
            buf = ""
    if buf:
        chunks.append(buf)
    return chunks


def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text
    meta: dict[str, Any] = {}
    for line in lines[1:end_idx]:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k:
            meta[k] = v
    return meta, "\n".join(lines[end_idx + 1:]).strip()


def _load_doc_file(path: Path) -> tuple[str, dict[str, Any], str | None]:
    if path.suffix.lower() == ".json":
        payload = json.loads(path.read_text(encoding="utf-8"))
        text = str(payload.get("text", "")).strip()
        meta = dict(payload.get("metadata") or {})
        for k, v in payload.items():
            if k not in {"text", "summary", "metadata"} and k not in meta:
                meta[k] = v
        return text, meta, payload.get("summary")
    raw = path.read_text(encoding="utf-8")
    meta, body = _parse_frontmatter(raw)
    sidecar = path.with_suffix(".meta.json")
    if sidecar.exists():
        meta.update(json.loads(sidecar.read_text(encoding="utf-8")))
    summary = meta.pop("summary", None)
    return body, meta, summary


def _run_sync(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def ingest_directory(
    retrieval: Any,
    data_dir: str | Path,
    *,
    namespace: str = "default",
    chunk_size: int = 400,
    chunk_overlap: int = 60,
    chunker: Any = None,
    base_dir: Path | None = None,
) -> int:
    """Read documents from data_dir, chunk them semantically, embed if enabled, and index them."""
    root = Path(data_dir)
    if not root.is_absolute() and base_dir is not None:
        root = base_dir / root
    if not root.is_dir():
        raise LoomexError(f"RAG data_dir not found: {root}")

    files = sorted(
        p for p in root.rglob("*")
        if p.is_file() and p.suffix.lower() in {".md", ".txt", ".json"} and not p.name.endswith(".meta.json")
    )
    if not files:
        return 0

    records: list[tuple[str, str, str, dict[str, Any]]] = []
    for path in files:
        text, meta, doc_summary = _load_doc_file(path)
        if not text:
            continue
        if chunker is None:
            chunks = semantic_chunk(text, max_chars=chunk_size, overlap=chunk_overlap)
        elif hasattr(chunker, "chunk"):
            chunks = chunker.chunk(text, max_chars=chunk_size, overlap=chunk_overlap)
        else:
            chunks = chunker(text, max_chars=chunk_size, overlap=chunk_overlap)
        rel = path.relative_to(root).as_posix()
        stem = rel.rsplit(".", 1)[0]
        total = len(chunks)
        for idx, chunk in enumerate(chunks):
            chunk_meta = {**meta, "source": rel, "chunk_index": idx, "chunk_total": total}
            summary = doc_summary or chunk.splitlines()[0].lstrip("# ").strip()[:160]
            records.append((f"{stem}#c{idx}", summary, chunk, chunk_meta))

    if not records:
        return 0

    embedding = getattr(retrieval, "embedding", None)
    vectors = _run_sync(embedding.embed([r[2] for r in records])) if embedding is not None else [None] * len(records)
    for (doc_id, summary, chunk, chunk_meta), vec in zip(records, vectors):
        retrieval.index(doc_id, namespace, chunk, summary=summary, metadata=chunk_meta, vector=vec)
    return len(records)
