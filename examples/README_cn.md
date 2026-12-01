# Loomex 示例集

[English](README.md) · [快速开始](../README_CN.md) · [开发文档](../docs/DEVELOPMENT_CN.md)

本目录包含可运行的 `loomex` 示例项目。

| 示例 | 演示内容 | 快速运行 |
| --- | --- | --- |
| [summarize](summarize/) | 最简纯提示词单步 Agent（无需 Python 流程、无循环），带 `[input.vars]` 与 `[output.vars]` 契约校验。 | `python -m loomex run examples/summarize` |
| [doc_review](doc_review/) | 有界循环的文档评价与改错（`critic` ↔ `editor`，由 `flow.params.max_rounds` 控制最大轮数）。 | `python -m loomex run examples/doc_review` |
| [shared_flow](shared_flow/) | 两个 Agent（`brief` 与 `polish`）共用同一份 `flows/text_flow.py`，各自绑定不同步骤和参数。 | `python -m loomex run examples/shared_flow` |
| [sales_query](sales_query/) | 演示 RAG 渐进式检索（`rag://query`、`rag://fetch`）、时序事实（`company_facts`）与用户偏好（`personal_preferences`）。 | `python -m loomex run examples/sales_query` |
