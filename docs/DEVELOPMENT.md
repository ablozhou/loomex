# Loomex Developer Guide

[简体中文](DEVELOPMENT_CN.md) · [Quickstart](../README.md) · [Architecture](ARCHITECTURE.md)

This guide covers local development, authoring agents, config-driven system integration, unit testing, and CLI usage for `loomex`.

---

## 1. Setup & Verification

Requires **Python 3.11+**. Create and activate a virtual environment, then install in editable mode from the repository root:

```sh
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
python -m unittest discover -s tests -v
```

Run the included review example:

```sh
python -m loomex check --project examples/doc_review
python -m loomex run doc-review --project examples/doc_review --system examples/doc_review/mock_data/system.json --input-file examples/doc_review/mock_data/request.json --trace
```

---

## 2. Project Layout & Triad Authoring

An optional `loomex.toml` at the project root configures discovery directories (relative to `loomex.toml`):

```toml
[paths]
root = "."                    # Base directory for all agent artifacts
# projects = ["review"]       # Optional: sub-projects with standard meta/, flows/, agents/
meta = ["meta"]
flows = ["flows"]
agents = ["agents"]
```

If `loomex.toml` is omitted, the project root itself is used for all three kinds.

### Organizing Multi-Agent Collaborations

Because `paths.meta`, `paths.flows`, and `paths.agents` each accept a **list of directories** and discovery is recursive, `loomex` does not lock you into one rigid layout. Choose the pattern that fits your project size:

1. **Small Projects (Layer-First — like `examples/doc_review/`)**:
   Keep top-level `meta/`, `flows/`, and `agents/` (with `agents/skills/` for reusable skills). Best for 2–5 collaborating agents or teams split by role (ops owns `meta/`, devs own `flows/`, domain authors own `agents/`).
2. **Medium/Large Multi-Domain Projects (Domain-First + Shared)**:
   Group each collaborating workflow domain into its own folder while keeping `meta/`, `flows/`, and `agents/` separated inside each domain, and list all domain roots in `loomex.toml`:
   ```text
   project/
   ├── loomex.toml          # meta = ["review/meta", "billing/meta"], ...
   ├── shared/
   │   ├── flows/
   │   └── agents/skills/
   ├── review/
   │   ├── meta/
   │   ├── flows/
   │   └── agents/
   └── billing/
       ├── meta/
       ├── flows/
       └── agents/
   ```
3. **Single-Agent / Micro Plugin (Flat)**:
   Omit `loomex.toml` and place `foo.meta.toml`, `foo.py`, and `foo.agent.md` in one directory for zero-config same-stem auto-binding.

### 2.1 Manifest (`.meta.toml` / `.meta.yaml` / `.meta.json`)

Every runnable agent has one manifest defining its ID and composition:

```toml
[agent]
id = "review"
version = "1.0.0"
description = "Coordinate change reviews and incident investigations."

[bindings]
flow = "flows/review.py"

[bindings.steps]
choose = "agents/review.agent.md#choose"

[context]
required = ["work_context"]
optional = ["personal_preferences"]

[security]
allowed_sub_agents = ["change-review", "incident-review"]
allowed_mcp_tools = ["local/echo"]

[params]
max_retries = 3

[input.vars]
request = { type = "string", minLength = 1, required = true, description = "User request text." }
```

- When `bindings.flow` or `bindings.steps` is omitted, `loomex` looks for a unique file with the same filename stem as the manifest.
- A prompt-only agent (no `flow`) runs its sole bound step, or the step named in `bindings.entry_step`.
- `[input.vars]` and `[output.vars]` compile to JSON Schema Draft 2020-12 (`schemas.input` and `schemas.output` are also supported for full raw JSON Schemas, including non-object outputs).

### 2.2 Prompts (`.agent.md`)

Steps are defined by unindented `## <step_id>` headings outside fenced code blocks. Text before the first `##` heading acts as a shared preamble for every step in that file.

- **Business variables**: `$var_name` (lowercase/mixed), passed via `flow.ask(step, variables)`. Missing optional/undeclared variables default to `""` at runtime, and mismatches between `.agent.md`, `meta`, and `flow` are reported as `warnings` by `loomex check`.
- **System variables**: `$AGENT_ID`, `$AGENT_VERSION`, `$SESSION_ID`, `$TRACE_ID`, `$STEP_NAME`, `$RETRY_COUNT`, `$TIMESTAMP`.
- **Literal dollar sign**: `$$`.

### 2.3 Flows (`.py`)

Every Python flow exposes `async def run(flow, inputs)`:

```python
async def run(flow, inputs):
    task = {"request": inputs["request"]}
    if inputs.get("kind") == "planned":
        return await flow.call("change-review", task)

    route = await flow.ask("choose", task, candidates=["change-review", "incident-review"])
    if "question" in route:
        return route
    return await flow.call(route["agent"], task)
```

Available `flow` (`FlowContext`) members:

| Member | Description |
| --- | --- |
| `await flow.ask(step, variables, schema=None, *, candidates=None)` | Render a bound Markdown step and call the model adapter. |
| `await flow.call(agent_id, inputs, schema=None)` | Invoke an authorized child agent and return its JSON output. |
| `await flow.tool(uri, params)` | Invoke an authorized async tool registered on the execution engine. |
| `await flow.approve(payload)` | Await a boolean decision from the system approval handler. |
| `flow.params` | Return a detached copy of the manifest `[params]`. |

`loomex check` parses and statically validates `async def run(flow, inputs)` AST without executing module top-level code.

---

## 3. Config-Driven System Integration (FastAPI / Microservices)

Avoid hardcoding grants, users, limits, or model endpoints in application code. Load system policy from a `.toml`, `.yaml`, or `.json` file using `Runtime.from_config(...)`:

```toml
# system.toml
max_calls = 100
max_call_depth = 12
security_file = "agent_security.toml"
active_models = ["fast"]

[models.fast]
url = "https://api.example.com/v1/chat/completions"
model = "gpt-4o-mini"
api_key_env = "LOOMEX_API_KEY"
```

Embed in an async web service (each `runtime.run(...)` call creates an isolated `FlowContext` with zero shared global state):

```python
from fastapi import FastAPI
from loomex import Runtime

app = FastAPI()
runtime = Runtime.from_config("examples/doc_review", "system.toml", context=my_context_provider)


@app.post("/agents/{agent_id}")
async def run_agent(agent_id: str, payload: dict, user_id: str = "alice"):
    return await runtime.run(agent_id, payload, principal=user_id)
```

You can also pass custom runtime hooks to `Runtime.from_config(...)`:
- `model`: custom `async def model(request) -> json_value` (overrides `[models.*]` / env vars)
- `context`: custom context provider implementing `current(principal)`, `authorized(principal, scope)`, `resolve(principal, scope, slots, as_of)`
- `tools`: `dict[str, async callable]` mapping tool URIs to handlers
- `approval`: `async def approve(payload) -> bool`
- `trace`: `def trace(event_dict)` for structured lifecycle events

### 3.1 Calling Sub-Agents, Tools, and MCP

1. **Calling another agent (`flow.call`)**:
   Declare `allowed_sub_agents = ["critic"]` in the parent manifest, and call `await flow.call("critic", {"text": "..."})` in the flow. `agent_security.toml` controls allowlist/denylist enforcement.
2. **Calling tools (`flow.tool`)**:
   Declare `allowed_mcp_tools = ["local/lookup"]` in the agent manifest, register the async handler on the execution engine, and invoke `await flow.tool("local/lookup", {"id": "123"})`:
   ```python
   async def lookup(params: dict) -> dict:
       return {"id": params["id"], "status": "active"}

   runtime = Runtime.from_config(
       "examples/doc_review",
       "system.toml",
       tools={"local/lookup": lookup},
   )
   ```
3. **Native MCP Servers, RAG & Embedding Providers**:
   - Configure MCP servers in `system.toml` under `[mcp.servers.<name>]` (`transport = "stdio" | "http"`) and invoke tools in flows via `await flow.tool("mcp://<server>/<tool>", params)`.
   - Configure `[embedding]` (`provider = "http" | "script"`, e.g. Ollama `/v1/embeddings` or a local ONNX `bge-m3` script) and `[retrieval]` (`provider = "sqlite_fts" | "sqlite_hybrid" | "llamaindex" | "script"`, with optional `data_dir`, `chunk_size`, `chunk_overlap`, and `chunker` for automatic semantic chunking & ingestion) in `system.toml` to auto-register `rag://query` and `rag://fetch` with `detail = "reference" | "summary" | "full"` progressive retrieval, or pass `retrieval=...` and `observers=[...]` directly to `Runtime.from_config(...)`.
   - Use `loomex run --loop` to continuously read inputs (JSON, `@file`, or plain text) from `stdin`.

---

## 4. Testing Flows

### 4.1 Direct Unit Testing (No `Runtime` Required)

Because `run(flow, inputs)` receives `flow` explicitly, you can test flow branching directly with a lightweight fake:

```python
class FakeFlow:
    async def call(self, agent_id, inputs):
        return {"called": agent_id, "inputs": inputs}

    async def ask(self, step, variables, *, candidates=None):
        return {"agent": "incident-review"}

result = await run(FakeFlow(), {"kind": "planned", "request": "upgrade"})
```

### 4.2 End-to-End Replay Testing (`mock_flow`)

Use `loomex.testing.mock_flow` to test real manifest bindings, JSON Schemas, context scoping, and grants:

```python
from loomex import LocalContext
from loomex.testing import mock_flow

rt = mock_flow(
    "examples/doc_review",
    [
        {"agent": "review", "step": "choose", "result": {"agent": "incident-review"}},
        {"agent": "incident-review", "step": "review", "result": "Check timeline."},
    ],
    grants={"review": {"children": ["incident-review"]}},
    context=LocalContext(users),
)
output = await rt.run("review", {"request": "timeout"})
rt.model.assert_complete()
```

Inspect `rt.model.requests` to assert the exact rendered prompt, candidate descriptions, and scoped context sent to the model.

---

## 5. Configuration Templates, Validation & CLI

Reference templates (in TOML by default) are provided in [templates/](../templates/):
- Project config: [loomex.toml](../templates/loomex.toml)
- Agent manifest: [agent.meta.toml](../templates/agent.meta.toml)
- System config: [system.toml](../templates/system.toml)
- Agent security policy (allowlist/denylist): [agent_security.toml](../templates/agent_security.toml)
- Mock local context fixture (CLI testing only): [mock_context.toml](../templates/mock_context.toml)

TOML is recommended as the default format because it supports comments, avoids YAML's indentation/implicit-typing pitfalls, and is built into Python 3.11+. `*.meta.*`, system configs, and security policies also support YAML and JSON using the exact same fields and schemas.

`loomex` validates required and core configuration sections against JSON Schema Draft 2020-12 (`loomex/schemas.py`) to catch missing fields or typos early, while allowing custom top-level user extension sections. For permissions, set `security_file = "agent_security.toml"` (or inline `[security]`) in `system.toml`: `default_policy = "allow"` trusts agent manifests by default and only blocks `deny` entries, while `default_policy = "deny"` enforces strict allowlists.

- `loomex check [-p DIR] [-s SYSTEM_PATH] [-d]`: Validate project configs (`loomex.toml`, `*.meta.*`), bindings, prompt variables, flow AST, and optional system config. Add `-d` (`--details`) to include per-agent variable summaries.
- `loomex vars [-p DIR] [AGENT]`: Inspect available system variables (with descriptions), declared `schemas.input.properties` (type, required, description), and per-step variables used in `.agent.md` or passed by `flow.ask`.
- `loomex run [AGENT] [-p DIR]`:
  - `-s`, `--system PATH`: System config (`.json`, `.toml`, `.yaml`; defaults to `loomex.toml` `[defaults].system`)
  - `-i`, `--input JSON` / `-f`, `--input-file PATH`: Task input object (defaults to `[defaults].input_file`)
  - `--principal ID`, `--scope ID`, `--session ID`: Runtime identity/context overrides
  - `--replay PATH`: Ordered model reply fixture
  - `-t`, `--trace`: Emit structured JSON trace events to `stderr`
  - `--interactive`: Prompt on `stderr`/`stdin` for `flow.approve(...)`
  - `--timeout SECONDS`: Enforce a wall-clock worker process deadline

Stable error codes emitted on `LoomexError.code` and CLI `stderr`:
`invalid_project`, `invalid_input`, `invalid_output`, `unknown_agent`, `unknown_step`, `context_required`, `permission_denied`, `budget_exceeded`, `approval_unavailable`, `model_unavailable`, `model_error`, `replay_mismatch`, `flow_error`, `timeout`.
