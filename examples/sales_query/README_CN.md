# 销售额检索示例（Sales Query：RAG + 事实 + 偏好）

[English](README.md) · [示例总览](../README_CN.md)

演示“检索 2026 年 10 月本公司销售额”的完整流程，结合了配置驱动 RAG 与三类数据：

该 Agent 同时提供命名提示模板 `agents/sales_query.skill.md`；对应 meta提供 RAG工具、上下文和输入输出契约。
1. **配置驱动 RAG 管道**：将模拟文档放在 `mock_data/docs/*.md`，在 `mock_data/system.json` 中配置 `retrieval.provider = "sqlite_hybrid"` 与 `data_dir = "docs"`，启动时自动读取文档、语义切片（`semantic_chunk`）并写入索引。
2. **渐进式检索**：先通过 `rag://query`（`detail="summary"` + `filters={"company": "acme"}`）按公司过滤检索摘要，再通过 `rag://fetch` 按 ID 取回完整财报切片。
3. **时序事实与用户偏好**：`company_facts` 自动过滤过期规则，`personal_preferences` 自动注入当前用户的回答偏好。

```sh
python -m loomex check examples/sales_query
python -m loomex run examples/sales_query -t
```

## 开启本地 ONNX 向量模糊检索

框架内置的 `SQLiteRetrievalProvider` 已支持 **FTS5 倒排 + 向量余弦相似度 + RRF 混合检索**。如需在不安装 PyTorch 的情况下启用语义模糊检索（如用“十月营收”匹配“October revenue”）：

```sh
pip install onnxruntime tokenizers numpy
python examples/sales_query/scripts/onnx_embed.py download
```

然后在系统配置中加上 `[embedding]`（`provider = "script"`、`script = "../scripts/onnx_embed.py:embed"`）即可自动启用向量混合检索。
