# Loomex Examples

[简体中文](README_CN.md) · [Quickstart](../README.md) · [Developer Guide](../docs/DEVELOPMENT.md)

This directory contains runnable example projects for `loomex`.

| Example | What It Demonstrates | Quick Run |
| --- | --- | --- |
| [summarize](summarize/) | Minimal single-step prompt-only agent (no Python flow, no loop) with `[input.vars]` and `[output.vars]` contracts. | `python -m loomex run examples/summarize` |
| [doc_review](doc_review/) | Bounded evaluate-and-correct loop (`critic` ↔ `editor`, capped by `flow.params.max_rounds`). | `python -m loomex run examples/doc_review` |
| [shared_flow](shared_flow/) | Two agents (`brief` & `polish`) sharing one `flows/text_flow.py` with different prompts and `flow.params`. | `python -m loomex run examples/shared_flow` |
| [sales_query](sales_query/) | RAG progressive retrieval (`rag://query`, `rag://fetch`), temporal `company_facts`, and `personal_preferences`. | `python -m loomex run examples/sales_query` |
