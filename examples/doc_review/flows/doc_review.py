async def run(flow, inputs):
    current = inputs["text"]
    max_rounds = flow.params.get("max_rounds", 3)
    history = []
    for round_no in range(1, max_rounds + 1):
        review = await flow.call("critic", {"text": current})
        history.append({"round": round_no, **review})
        if review["passed"]:
            return {"passed": True, "rounds": round_no, "text": current, "history": history}
        edited = await flow.call("editor", {"text": current, "feedback": review["feedback"]})
        current = edited["text"]
    return {"passed": False, "rounds": max_rounds, "text": current, "history": history}
