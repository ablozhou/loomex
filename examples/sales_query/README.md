# Sales Query Example (RAG + Facts + Preferences)

[简体中文](README_CN.md) · [All Examples](../README.md)

Demonstrates retrieving **October 2026 company sales** using:

The Agent also has a named prompt template at `agents/sales_query.skill.md`; its meta file supplies RAG tools, context, and input/output contracts.
1. **Config-driven RAG Pipeline** (`mock_data/docs/*.md` -> `semantic_chunk` -> `SQLiteRetrievalProvider`, configured via `mock_data/system.json` `retrieval.provider = "sqlite_hybrid"` and `data_dir = "docs"`).
2. **Progressive Retrieval** (`rag://query` with `detail="summary"` + `filters={"company": "acme"}`, followed by `rag://fetch`).
3. **Temporal Facts & Preferences** (`company_facts` slot with `valid_from` / `valid_until`, plus `personal_preferences` slot).

```sh
python -m loomex check examples/sales_query
python -m loomex run examples/sales_query -t
```

## Enabling Fuzzy / Semantic Vector Search (ONNX)

`SQLiteRetrievalProvider` already supports FTS5 + Cosine Vector hybrid RRF search. To enable local semantic search without PyTorch:

```sh
pip install onnxruntime tokenizers numpy
python examples/sales_query/scripts/onnx_embed.py download
```

Then add `[embedding]` to your system config (`embedding.provider = "script"`, `script = "../scripts/onnx_embed.py:embed"`).
