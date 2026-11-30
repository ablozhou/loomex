from loomex import ask, call


async def run(inputs):
    task = {"request": inputs["request"]}
    if inputs.get("kind") == "planned":
        return await call("change-review", task)
    route = await ask("choose", task, candidates=["change-review", "incident-review"])
    if "question" in route:
        return route
    return await call(route["agent"], task)
