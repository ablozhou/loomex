<p align="center">
  <img src="docs/imgs/logo-text.png" alt="loomex" width="240">
</p>

<p align="center">
  <strong>Minimalist Multi-Agent Orchestration Framework</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg" alt="Python 3.11+">
  <a href="README_cn.md"><img src="https://img.shields.io/badge/Language-简体中文-blue.svg" alt="Chinese Readme"></a>
  <a href="docs/PRD.md"><img src="https://img.shields.io/badge/PRD-Document-brightgreen.svg" alt="PRD"></a>
  <a href="docs/ARCHITECTURE.md"><img src="https://img.shields.io/badge/Architecture-Specification-orange.svg" alt="Architecture"></a>
</p>

loomex is a minimalist multi-agent orchestration framework. Unlike heavy frameworks such as ADK, LangGraph, CrewAI, MAF, and Temporal, it uses simple native code to orchestrate complex flows—cleanly separating **prompts** in `.agent.md`, polyglot **control flow** in Python, TypeScript, JavaScript, or Lua, and **ops config** in TOML, YAML, or JSON `meta` manifests. A single-step specialist needs only a meta file and a Markdown file, and the runtime can integrate with the distributed framework **octpex** and the security isolation framework **AbloEx**.

## 1. Run the example

Use Python 3.11 or later. From the repository root, run these commands in PowerShell or a POSIX shell. The example replays recorded model replies and needs no API key.

```sh
python -m pip install -e .
python -m loomex check --project examples/review
python -m loomex run review --project examples/review --host examples/review/host.json --input-file examples/review/request.json --replay examples/review/replies.json
```

The check lists `change-review`, `incident-review` and `review`. The run returns:

```json
"Compare the Vancouver deployment time with the first timeout."
```

Add `--trace` to see the parent, model steps, selected child and context revision IDs on stderr. The task result on stdout is JSON. After installation, `loomex` and `python -m loomex` are equivalent.

## 2. Write a flow

The example routes planned changes directly to a reviewer. For other requests the model sees the authorized specialists' descriptions and can choose one or ask for clarification. The flow decides when to invoke a child.

```python
from loomex import ask, call


async def run(inputs):
    task = {"request": inputs["request"]}
    if inputs.get("kind") == "planned":
        return await call("change-review", task)
    route = await ask("choose", task, candidates=["change-review", "incident-review"])
    if "question" in route:
        return route
    return await call(route["agent"], task)
```

| Flow operation | Result |
| --- | --- |
| `ask(step, variables, schema=None)` | Render a bound Markdown step and return the model's JSON value. |
| `ask(step, variables, candidates=[...])` | Return exactly `{"agent":"id"}` or `{"question":"..."}`. |
| `call(agent_id, inputs, schema=None)` | Run the child and return its JSON result to the caller. |
| `tool(uri, params)` | Invoke an authorized async handler registered by the host. |
| `approve(payload)` | Await a boolean decision from a host handler or the interactive CLI. |

## 3. Bind an agent

This excerpt from the example connects the parent flow to its routing prompt:

```toml
[agent]
id = "review"
description = "Coordinate change reviews and incident investigations."

[bindings]
flow = "flows/review.py"

[bindings.steps]
choose = "prompts/review.agent.md#choose"

[security]
allowed_sub_agents = ["change-review", "incident-review"]
```

`loomex.toml` may name several directories for each of `paths.agents`, `paths.flows` and `paths.prompts`. Explicit artifact paths are project-relative. Use TOML, YAML or JSON for the manifest. With unique same-stem files, bindings can be omitted. Output and input validation use optional `schemas.output` and `schemas.input`. Read parameters through `meta.params`. The example supplies all three manifest formats and an alternative Chinese prompt file. [Example files](examples/review)

## 4. Connect a model and your application

To run against your model service, set `LOOMEX_MODEL_URL` to the complete chat-completions endpoint and `LOOMEX_MODEL` to its model name. Set `LOOMEX_API_KEY` if the endpoint uses bearer authentication. Run the command from section 1 with the `--replay` argument and its path removed. The adapter reads a JSON value from `choices[0].message.content`. Even plain text responses must be encoded as JSON strings. A custom async model callable can return a Python JSON-compatible value directly.

```python
from loomex import Runtime


async def handle_request(project, model, provider, grants, user_id, inputs):
    runtime = Runtime(project, model, context=provider, grants=grants)
    return await runtime.run("review", inputs, principal=user_id)
```

The host reads the principal from its authenticated session. The example’s local host file supplies grants, active workspace and versioned context items. New runs rebuild context, even with the same session ID. Pass fresh task input to `run` and provide historical messages, summaries and retrieved material through the context provider so scope tags can be checked. CLI `--principal` and `--host` are trusted local operator inputs. [Host configuration](examples/review/host.json)

## 5. Test and operate

```sh
python -m unittest discover -s tests -v
```

Use `loomex.testing.mock_flow` for an in-process replay and inspect `runtime.model.requests` for the rendered prompt, candidates and actual context. Configure `max_host_calls` and `max_call_depth` in the host file. Set CLI `--timeout 30` to terminate a worker after 30 seconds, including pure Python computation. Use `--interactive` for terminal approvals. Errors have a stable code and CLI failures return a nonzero exit status.

Version 0.1 executes trusted local Python flows. The worker deadline is a process lifetime limit. Durable resume, untrusted-code isolation, native MCP transport, TypeScript/Lua runners and distributed backends including octpex are roadmap items.
