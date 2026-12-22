async def run(flow, inputs):
    hits = await flow.tool("rag://query", {
        "namespace": "sales",
        "query": inputs["question"],
        "filters": {"company": "acme"},
        "top_k": 3,
        "detail": "summary",
    })
    if not hits:
        return {"answer": "No matching sales report found.", "source_id": "", "sources": []}
    full_doc = await flow.tool("rag://fetch", {"ref": hits[0]["id"]})
    return await flow.ask("answer", {
        "question": inputs["question"],
        "report": full_doc["text"],
    })
