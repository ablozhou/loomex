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

#### Directory and file responsibilities

| Path | Purpose | Ownership / precedence |
| :--- | :--- | :--- |
| `loomex.toml` | Discovers project roots and sets CLI defaults. | Project configuration. |
| `meta/*.meta.*` | Defines the runnable Agent: ID, version, description, role, capability tags, flow binding, steps, context, parameters, JSON Schemas, and security declarations. | Highest-priority runtime overlay for the same Agent or Skill. |
| `flows/*.py` | Implements deterministic orchestration with `async def run(flow, inputs)`. | Engineer-owned control flow. |
| `agents/*.skill.md` | Loomex-native prompt templates, with optional YAML metadata, `##` named steps, and `$variable` placeholders. | Prompt-author-owned instructions. |
| `agents/<agent-id>/SKILL.md` | Standard or Loomex-extended sub-Agent Skill metadata and instructions. It may contain `$variable` placeholders and YAML metadata. | Sub-Agent discovery and execution source. |
| `agents/<agent-id>/loomex.toml` | Optional Loomex-only defaults for a standard sub-Agent Skill. | Lower priority than a matching meta manifest. |
| `agents/<agent-id>/{scripts,references,assets}/` | Optional executable scripts, on-demand references, and static assets. | Skill package resources; scripts are not executed automatically. |
| `system.toml` / `system.yaml` / `system.json` | Runtime models, MCP servers, RAG, limits, Depox, telemetry, and plugin configuration. | Deployment/operations configuration. |
| `agent_security.toml` | Final runtime allow/deny policy for Agent sub-calls and tools. | Security policy; it is not replaced by discovery metadata. |
| `mock_data/` | Replay replies, requests, fixtures, and example documents. | Test or demonstration data. |
| `templates/` | Copyable project, manifest, security, system, and Skill templates. | Authoring reference. |

The split is intentionally:

- **`SKILL.md`** describes a reusable capability and when to use it.
- **`.meta.toml`** decides how Loomex executes the capability and what it may declare.
- **`flow.py`** implements deterministic behavior.
- **`*.skill.md`** supplies Loomex-native named prompt templates.

#### Skill metadata and authorization

Metadata in `SKILL.md` or `*.skill.md` is descriptive. It may help discovery,
documentation, UI rendering, or a registry such as Depox, but it is never an implicit
security grant.

- `description`, `role`, `capability_tags`, and `allowed-tools` do not grant execution rights.
- Script, file, network, MCP, model, sub-Agent, and context declarations do not grant
  access unless mirrored in the effective Loomex authorization configuration.
- Matching `meta/*.meta.*` overrides Skill metadata for runtime identity and
  execution binding.
- If a runtime field is absent from meta, it may be read from `SKILL.md` or
  `*.skill.md` only as a default or discovery hint.
- Effective sub-Agent and tool authorization is determined by Loomex
  `agent_security` intersected with manifest declarations.
- A prompt or Skill file must not be able to change its own permissions, grant additional
  tools, or modify live security policy.

Skill evolution may change instructions and descriptive metadata, but it is not an
execution-policy mechanism. Execution bindings, tool declarations, sub-Agent relationships,
context requirements, JSON Schemas, and security policy remain deterministic
operator-controlled configuration. Candidate evolution files must remain outside published
`meta/` and live system policy until an authorized operator approves promotion.

In standard Skill mode, a matching `meta/<name>.meta.*` file is an overlay, not a
second Agent. It can supply execution bindings and runtime boundaries; if it is absent,
the standard Skill and optional Skill-local `loomex.toml` are used. Local
`agent_security` remains the final runtime authorization boundary.

#### Metadata ownership and prompt evolution trade-off

Loomex supports two maintenance modes:

1. **Prompt and metadata in `*.skill.md`**: suitable for a standalone, portable Skill.
   Optional YAML frontmatter may contain name, description, role, capability tags,
   license, compatibility, and resources. Prompt variables and JSON output examples
   may be included when the Skill is intentionally Loomex-compatible.
2. **Prompt in `*.skill.md`, protected metadata in `meta/*.meta.*`**: the preferred
   project mode. The meta file owns stable discovery identity, version, role,
   capability tags, bindings, context, Schema, and security declarations. This prevents
   prompt evolution or Skill self-evolution from silently changing Agent identity,
   routing, permissions, or contracts.

The split increases the number of files but preserves the triad separation:

- Prompt authors evolve `SKILL.md` or `*.skill.md`.
- Operators maintain `meta/*.meta.*`, system policy, and `agent_security.toml`.
- Engineers maintain `flows/*.py`.

`SKILL.md` remains the Agent Skills-compatible discovery format. `*.skill.md` is the
Loomex extension format: it may use `$variable` placeholders and multiple `##` steps.
An implementation may use only `*.skill.md`, only `SKILL.md`, or both when a
portability-facing description and an execution-facing template must coexist.

### Organizing Multi-Agent Collaborations

Because `paths.meta`, `paths.flows`, and `paths.agents` each accept a **list of directories** and discovery is recursive, `loomex` does not lock you into one rigid layout. Choose the pattern that fits your project size:

1. **Small Projects (Layer-First — like `examples/doc_review/`)**:
   Keep top-level `meta/`, `flows/`, and `agents/`. Use `agents/<main-agent>.skill.md` for the main Agent and `agents/<sub-agent>/SKILL.md` for child Agents. Best for 2–5 collaborating agents or teams split by role (ops owns `meta/`, devs own `flows/`, domain authors own `agents/`).
2. **Medium/Large Multi-Domain Projects (Domain-First + Shared)**:
   Group each collaborating workflow domain into its own folder while keeping `meta/`, `flows/`, and `agents/` separated inside each domain, and list all domain roots in `loomex.toml`:
   ```text
   project/
   ├── loomex.toml          # meta = ["review/meta", "billing/meta"], ...
   ├── shared/
   │   ├── flows/
   │   └── agents/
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
   Omit `loomex.toml` and place `foo.meta.toml`, `foo.py`, and `foo.skill.md` in one directory for zero-config same-stem auto-binding.

### Standard Agent Skills compatibility

Loomex can also discover standard Agent Skills under an agent root:

```text
agents/
├── main-agent.skill.md      # Main Agent Loomex prompt template
├── brief/
│   ├── SKILL.md
│   ├── loomex.toml
│   ├── scripts/
│   ├── references/
│   └── assets/
└── polish/
    └── SKILL.md
```

`SKILL.md` remains the portable Skill definition: its `name`, `description`, `metadata`,
`allowed-tools`, and Markdown instructions are adapted to the existing Loomex `Agent`
model. The optional skill-local `loomex.toml` provides Loomex-only execution fields such
as flow bindings, context, parameters, JSON Schemas, and security declarations.

Configuration precedence is:

1. A same-name `meta/<skill-name>.meta.*` file overrides the standard Skill and
   skill-local configuration.
2. The skill-local `loomex.toml` supplies Loomex defaults.
3. `SKILL.md` supplies portable identity, description, version, allowed-tool hints,
   and instructions.
4. The `meta/` directory may be absent or empty. This does not affect Skill discovery or
   prompt-only loading; matching meta is needed when an Agent requires runtime identity
   overrides, flow bindings, context, schemas, or security declarations.

`meta/` is not a directory that grants additional power. It is the authoritative runtime
overlay:

- A tool or capability mentioned by Skill metadata is not enabled unless matching meta or
  local Loomex configuration authorizes it.
- When matching meta supplies a different description, version, binding, context, or tool
  policy, the runtime uses meta for execution.
- An empty `meta/` directory still allows discovery, but an Agent may remain discoverable
  without being runnable unless the Skill or system configuration supplies valid defaults.
- When `loomex.toml` explicitly sets `meta = ["meta"]`, the directory should exist; it may
  contain no manifest files.
- Local `agent_security` and deployment authorization remain the final security boundary.
  Neither a Skill nor a meta file can elevate its own permissions or bypass deny rules.

A matching meta file is an overlay, not a second Agent. It may contain only fields that
must override the Skill, especially security and MCP/tool declarations. Loomex local
`agent_security` remains the final runtime authorization boundary. Scripts,
references, and assets remain optional Skill resources; Loomex does not execute arbitrary
Skill scripts unless a sidecar or meta binding explicitly points to a Loomex flow.

### 2.1 Agent Security and Permissions

Agent permissions are resolved in three layers:

1. **Prompt / Skill declarations**: Fields in `SKILL.md`, `*.skill.md`, or descriptive
   manifest metadata only describe capabilities. They do not grant tools, sub-agents,
   context, or network access.
2. **Agent manifest declarations**: `[security]` in `.meta.toml` declares candidate
   capabilities:

```toml
[security]
allowed_sub_agents = ["critic", "editor"]
allowed_mcp_tools = ["rag://query", "rag://fetch"]
```

3. **System security policy**: Load `security_file` from system config or configure
   inline `[security]`:

```toml
# system.toml
security_file = "agent_security.toml"

# or inline:
[security]
default_policy = "deny"

[security.global.allow]
children = ["critic"]
tools = ["rag://query"]
```

Effective permissions are calculated as:

```text
manifest declarations
    ∩ system allowlists (when present)
    - system or agent deny rules
    = effective runtime permissions
```

- `default_policy = "allow"` trusts manifest declarations and blocks matching deny entries.
- `default_policy = "deny"` requires an explicit allowlist entry.
- Global and Agent-specific deny rules always apply.
- System allowlists can reduce manifest declarations but cannot add undeclared capabilities.
- Meta declarations are candidate capabilities, not standalone authorization.
- Skill, Prompt, or model output cannot modify security policy or elevate permissions.

Examples may omit `security_file`; Loomex then uses the default
`default_policy = "allow"`, with each Agent manifest `[security]` section limiting
declared sub-Agent and tool candidates.

### 2.2 Manifest (`.meta.toml` / `.meta.yaml` / `.meta.json`)

Every runnable agent has one manifest defining its ID and composition:

```toml
[agent]
id = "review"
version = "1.0.0"
description = "Coordinate change reviews and incident investigations."

[bindings]
flow = "flows/review.py"

[bindings.steps]
choose = "agents/review.skill.md#choose"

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

### 2.3 Prompt Skills (`*.skill.md`)

Steps are defined by unindented `## <step_id>` headings outside fenced code blocks. Text before the first `##` heading acts as a shared preamble for every step in that file.

- **Business variables**: `$var_name` (lowercase/mixed), passed via `flow.ask(step, variables)`. Missing optional/undeclared variables default to `""` at runtime, and mismatches between `.skill.md`, `meta`, and `flow` are reported as `warnings` by `loomex check`.
- **System variables**: `$AGENT_ID`, `$AGENT_VERSION`, `$SESSION_ID`, `$TRACE_ID`, `$STEP_NAME`, `$RETRY_COUNT`, `$TIMESTAMP`.
- **Literal dollar sign**: `$$`.

### 2.4 Flows (`.py`)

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

Avoid hardcoding grants, users, limits, or model endpoints in application code. Load system policy from a `.toml`, `.yaml`, or `.json` file using `Loom.from_config(...)`:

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

Embed in an async web service (each `loom.run(...)` call creates an isolated `FlowContext` with zero shared global state):

```python
from fastapi import FastAPI
from loomex import Loom

app = FastAPI()
loom = Loom.from_config("examples/doc_review", "system.toml", context=my_context_provider)


@app.post("/agents/{agent_id}")
async def run_agent(agent_id: str, payload: dict, user_id: str = "alice"):
    return await loom.run(agent_id, payload, principal=user_id)
```

You can also pass custom runtime hooks to `Loom.from_config(...)`:
- `model`: custom `async def model(request) -> json_value` (overrides `[models.*]` / env vars)
- `context`: custom context provider implementing `current(principal)`, `authorized(principal, scope)`, `resolve(principal, scope, slots, as_of)`
- `tools`: `dict[str, async callable]` mapping tool URIs to handlers
- `approval`: `async def approve(payload) -> bool`
- `trace`: `def trace(event_dict)` for structured lifecycle events
- `depox`: optional registry adapter implementing `async def register(agent)` / `async def unregister(agent)`
- `plugins`: optional `PluginManager` plugins using `on_start`, `on_event`, `on_run_complete`, and `on_shutdown`

### 3.1 Plugin and OpenTelemetry Support

Plugins provide lifecycle hooks without adding third-party dependencies to the core package:

- `on_start()` and `on_shutdown()` for setup and cleanup
- `on_event(event)` for synchronous lifecycle events such as `run_start`, `enter`, `return`, and `run_error`
- `on_run_complete(summary)` for async run-result reporting

Enable OpenTelemetry with the optional package extra:

```bash
pip install "loomex[otel]"
```

```toml
[telemetry]
enabled = true
service_name = "loomex"
exporter = "otlp"
endpoint = "http://localhost:4318/v1/traces"
```

Use `exporter = "console"` for local span inspection. Loomex telemetry exports only lifecycle metadata such as agent ID, revision, session ID, trace ID, scope, and status; it does not include prompts or outputs in spans.

Custom plugins can be declared with entrypoints:

```toml
[[plugins]]
name = "audit"
enabled = true
script = "scripts/audit_plugin.py:create"

[plugins.config]
audit_file = "audit.jsonl"
```

### 3.2 Optional Depox Agent Registration

Enable Depox registration in `system.toml`; registration is lazy, deduplicated, and occurs before the first `loom.run(...)`. Closing the Loom unregisters registered agents when configured:

```toml
[depox]
enabled = true
provider = "http"
url = "http://127.0.0.1:8080"
namespace = "default"
register_path = "/api/agents"
unregister_path = "/api/agents"
register_method = "POST"
unregister_method = "DELETE"
token_env = "DEPOX_TOKEN"
unregister = true
timeout = 5
```

HTTP registration sends agent ID, description, version, revision, namespace, sub-agent declarations, tool declarations, and context requirements. For a custom Python adapter, set `provider = "script"` and `script = "scripts/depox.py:create"`, where the entrypoint returns an object with optional `register(agent)` and `unregister(agent)` methods.

### 3.3 Calling Sub-Agents, Tools, and MCP

1. **Calling another agent (`flow.call`)**:
   Declare `allowed_sub_agents = ["critic"]` in the parent manifest, and call `await flow.call("critic", {"text": "..."})` in the flow. `agent_security.toml` controls allowlist/denylist enforcement.
2. **Calling tools (`flow.tool`)**:
   Declare `allowed_mcp_tools = ["local/lookup"]` in the agent manifest, register the async handler on the execution engine, and invoke `await flow.tool("local/lookup", {"id": "123"})`:
   ```python
   async def lookup(params: dict) -> dict:
       return {"id": params["id"], "status": "active"}

   loom = Loom.from_config(
       "examples/doc_review",
       "system.toml",
       tools={"local/lookup": lookup},
   )
   ```
3. **Native MCP Servers, RAG & Embedding Providers**:
   - Configure MCP servers in `system.toml` under `[mcp.servers.<name>]` (`transport = "stdio" | "http"`) and invoke tools in flows via `await flow.tool("mcp://<server>/<tool>", params)`.
   - Configure `[embedding]` (`provider = "http" | "script"`, e.g. Ollama `/v1/embeddings` or a local ONNX `bge-m3` script) and `[retrieval]` (`provider = "sqlite_fts" | "sqlite_hybrid" | "llamaindex" | "script"`, with optional `data_dir`, `chunk_size`, `chunk_overlap`, and `chunker` for automatic semantic chunking & ingestion) in `system.toml` to auto-register `rag://query` and `rag://fetch` with `detail = "reference" | "summary" | "full"` progressive retrieval, or pass `retrieval=...` and `observers=[...]` directly to `Loom.from_config(...)`.
   - Use `loomex run --loop` to continuously read inputs (JSON, `@file`, or plain text) from `stdin`.

---

## 4. Testing Flows

### 4.1 Direct Unit Testing (No `Loom` Required)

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

loom = mock_flow(
    "examples/doc_review",
    [
        {"agent": "review", "step": "choose", "result": {"agent": "incident-review"}},
        {"agent": "incident-review", "step": "review", "result": "Check timeline."},
    ],
    grants={"review": {"children": ["incident-review"]}},
    context=LocalContext(users),
)
output = await loom.run("review", {"request": "timeout"})
loom.model.assert_complete()
```

Inspect `loom.model.requests` to assert the exact rendered prompt, candidate descriptions, and scoped context sent to the model.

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
- `loomex vars [-p DIR] [AGENT]`: Inspect available system variables (with descriptions), declared `schemas.input.properties` (type, required, description), and per-step variables used in `.skill.md` or passed by `flow.ask`.
- `loomex run [AGENT] [-p DIR]`:
  - `-s`, `--system PATH`: System config (`.json`, `.toml`, `.yaml`; defaults to `loomex.toml` `[defaults].system`)
  - `-i`, `--input JSON` / `-f`, `--input-file PATH`: Task input object (defaults to `[defaults].input_file`)
  - `--principal ID`, `--scope ID`, `--session ID`: Loom identity/context overrides
  - `--replay PATH`: Ordered model reply fixture
  - `-t`, `--trace`: Emit structured JSON trace events to `stderr`
  - `--interactive`: Prompt on `stderr`/`stdin` for `flow.approve(...)`
  - `--timeout SECONDS`: Enforce a wall-clock worker process deadline

Stable error codes emitted on `LoomexError.code` and CLI `stderr`:
`invalid_project`, `invalid_input`, `invalid_output`, `unknown_agent`, `unknown_step`, `context_required`, `permission_denied`, `budget_exceeded`, `approval_unavailable`, `model_unavailable`, `model_error`, `replay_mismatch`, `flow_error`, `timeout`.
