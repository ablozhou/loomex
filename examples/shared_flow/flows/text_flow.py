async def run(flow, inputs):
    result = await flow.ask("process", {"text": inputs["text"]})
    return {"mode": flow.params.get("mode"), "result": result}
