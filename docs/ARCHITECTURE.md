# System Architecture & Engineering Specification: Loomex

[简体中文](ARCHITECTURE_CN.md) · [Quickstart](../README.md)

**Document Version:** 1.2.0  
**Scope:** Triad File Specification, Binding Protocol, Static Linter, Polyglot Engine-Agent ABI, Tiered Sandbox Isolation, Canonical Data Contracts, Pluggable Backend SPIs, and Repository Layout  

---

## 1. High-Level System Architecture

The Python local release implements the manifest loader, static checks, task-local context and trusted flow execution engine. The diagram follows a request through the system runtime.

```mermaid
flowchart TD
    META["Agent manifest"] --> LOAD["Resolve and check"]
    MD["Prompt steps"] --> LOAD
    CODE["Flow source"] --> LOAD
    LOAD --> HOST["Loomex Execution Engine (Loom)"]
    MEM["Memory & Knowledge (Facts / Prefs)"] --> CTX["Context and grants"]
    CTX --> HOST
    HOST --> MODEL["Model adapter"]
    HOST --> CHILD["Child flow"]
    HOST --> RAG["RAG Layer (SQLite Hybrid / External)"]
    RAG --> EMB["Embeddings (HTTP / Local ONNX)"]
    HOST --> IO["MCP / Tools / Approval handler"]
    HOST --> OBS["Run Observer & Experience"]
```

---

## 2. Triad File Specification & Binding Protocol

### 2.1 Project roots and manifest resolution

A runnable agent is identified by `agent.id` in exactly one meta manifest. The manifest owns its composition. Markdown contributes headings and text. To migrate a legacy leading fenced `# bind` or `"$bind": true` block, move the references into meta and remove the block. The checker reports these legacy blocks as errors and never follows them.

The optional project file `loomex.toml` configures discovery. Each path is relative to the project file. Without it, the selected project directory serves as the root for all three kinds, so a small agent can keep all its files together.

```toml
[paths]
meta = ["meta"]
flows = ["flows", "shared/flows"]
agents = ["agents", "shared/agents"]
```

1. Index published `*.meta.toml`, `*.meta.yaml`, and `*.meta.json` under agent roots by ID. Duplicate IDs or multiple meta formats for the same stem in a directory are errors. All three formats decode to the same AgentMeta fields and defaults.
2. Resolve explicit artifact paths relative to the project root. A flow must resolve inside a configured flow root, and a prompt inside a prompt root, after canonicalization including symlinks. Missing files, wrong kinds and missing headings are errors. Repeated references to the same canonical file count once.
3. For an omitted flow or omitted prompt map, look for the manifest filename stem in the corresponding roots, including their subdirectories. Use the unique matching file, or report all ambiguous paths. Each `##` heading in the implicit prompt file is exposed under its own name. An explicit prompt map is complete; an empty map selects no prompts. Root order never breaks ties.
4. With a flow and no prompts, a pure orchestrator may use `call`, `tool`, and `approve`. With no flow, execute the sole bound prompt step, or require `bindings.entry_step` to select one of several. An agent with neither a flow nor a selected prompt fails validation.

### 2.2 Binding reusable artifacts

The following is a complete manifest for a report writer. Logical step names are local to each agent. A different manifest can reuse the same flow with another prompt for `draft`, or reuse the same prompt with another flow.

```toml
[agent]
id = "weekly-report"
version = "1.0.0"

[bindings]
flow = "flows/report.py"

[bindings.steps]
draft = "agents/report.skill.md#draft"
polish = "shared/agents/style.skill.md#edit"

[context]
required = ["work_context"]
optional = ["personal_preferences"]
```

Here `ask("polish", ...)` selects the `edit` heading in the shared file and that file's own preamble. Sub-agents are referenced by agent ID and constrained by the effective call grant. Deployment pins the resolved manifest, flow and prompt revisions for a run. A deployment needing independent adoption of shared edits pins a release per agent, for example by Git commit. The engine reads all artifacts for that release from the same snapshot.

### 2.3 Variable Scoping & Prompt AST Rules
* **Step Extraction:** Every level-2 heading (`## <step_id>`) defines an addressable prompt template block ending at the next `##` heading or EOF. Text prior to the first `##` heading serves as the shared System Persona/Header.
* **System Variables (`$UPPER_SNAKE_CASE`):** Read-only variables injected automatically by the Execution Engine before prompt rendering:
  * `$AGENT_ID`, `$AGENT_VERSION`, `$SESSION_ID`, `$TRACE_ID`, `$STEP_NAME`, `$RETRY_COUNT`, `$TIMESTAMP`.
* **Business Variables (`$lower_snake_case`):** Explicitly supplied via the `vars` map in `ask(step_name, vars)`. The checker rejects unknown system variables and statically evident missing inputs. The engine validates the actual variable map before rendering. Use `$$` for a literal dollar sign. The current parser recognizes unindented `##` steps outside fenced code blocks.

### 2.4 Context resolution and workspace transitions

At run start the system calls `context.current(principal)` for an implicit scope, checks `context.authorized(principal, scope)` and reads `context.resolve(principal, scope, slots, as_of)` once for reachable agents. Each frame sees only its declared slots. The local provider reads system-owned per-principal records. Applications can supply a provider that interprets effective dates.

| Input or result | Contract |
| --- | --- |
| `slots` | Named `context.required` and `context.optional` lists from meta, both empty by default. A slot appears at most once. |
| `task_scope`, `as_of` | A requested or current workspace and the evaluation time. Resolve using current access grants and facts effective at that time. A historical request can select a former scope only with current authorization. |
| Resolved context | Per slot, return a scope ID and revisioned items or immutable references with provenance. An absent optional slot is omitted. An unavailable required slot returns `context_required` before the flow starts. The caller may request a scope and start a new run. |

At ingestion, tag historical messages, summaries, retrieval hits and tool results with every source scope. `LocalContext` accepts records with `slot`, nonempty `scopes`, `revision` and application data. All tags must be eligible for the current principal. The reserved `personal` tag denotes that principal's own data. Untagged and mixed-ineligible records are omitted. Supply historical material through this provider and reserve flow inputs for the current task. The system checks scope authorization at dispatch and after an awaited external operation.

A new task turn starts a new run. A response to an outstanding approval is associated with its existing run. When a user leaves A, the application closes the effective A affiliation. While unemployed, `work_context` can be unavailable. After joining B, the next run in that same chat resolves B. Only separately eligible personal preferences carry over. Trace the evaluation time, agent release, parameter revision, scope IDs and context revision references so a historical decision retains its original basis.

For an eligibility flow, the birth date and evaluation date are inputs. The parameter `flow.params["min_age"]` can hold an organization-specific threshold bound at run start. A birthday changes the outcome on the next evaluation. A policy edit changes the threshold revision. If a product promises a birthday notification, its scheduler triggers a new evaluation.

To keep Loomex lightweight without embedding a database or vector store, context and knowledge assets are separated by **kind** (`fact`, `preference`, `experience`, `memory`, `reflection`) and **scope** (`session`, `task`, `agent`, `user`, `project`, `org`, `global`), with optional bi-temporal validity (`valid_from`, `valid_until`, `source`). Planned **Progressive Retrieval** allows providers to return compact `reference` or `summary` items first and resolve `evidence` or `full` content on demand, controlling Context Window and token usage.

---

## 3. Polyglot Engine-Agent ABI & Loom Mechanics

To support Python, TypeScript/JS, and Lua interchangeably without duplicating orchestration logic, Loomex defines a minimal **Engine-Agent Application Binary Interface (ABI)** between the main execution engine and user agents.

### 3.1 The Four Engine Verbs + Read-Only Meta Proxy

| Primitive | Request Semantics | Engine-Side Enforcement |
| :--- | :--- | :--- |
| `flow.ask(step, variables, schema=None, *, candidates=None)` | Render the bound step and call an async model adapter with eligible context. | Validate JSON replies against the supplied Draft 2020-12 schema. Routing constructs its own schema. |
| `flow.call(agent_id, inputs, schema=None)` | Invoke a child and return its result. | Enforce declared and deployment-granted targets, input/output schemas and call depth. |
| `flow.tool(uri, params)` | Invoke a system-registered async handler. | Require both grant and declaration and a registered handler. |
| `flow.approve(payload)` | Await a configured handler, or CLI confirmation with `--interactive`. | Require a boolean result. A missing handler raises `approval_unavailable`. |
| `flow.params` | Read the manifest parameters for the loaded release. | Return a detached copy on each access. |

A Python flow exposes `async def run(flow, inputs)`, receiving an explicit per-run `FlowContext` with zero implicit global state. Inputs are JSON objects and outputs are JSON values. A manifest may declare `schemas.input` and `schemas.output`. For semantic routing, declare `agent.description` on each candidate. The engine intersects requested IDs, `security.allowed_sub_agents` and deployment grants. It exposes eligible descriptions and validates exactly one of `{"agent":"eligible-id"}` or `{"question":"nonblank text"}`. An empty eligible set raises `permission_denied`. Only an explicit `flow.call` starts a child.

Local limits are system settings `max_calls` (100) and `max_call_depth` (12, root depth 0). Each primitive invocation consumes one shared budget unit. CLI `--timeout SECONDS` supervises the worker process, including pure computation. Embedded calls run in the system event loop. Stable error codes include `invalid_project`, `invalid_input`, `invalid_output`, `unknown_agent`, `unknown_step`, `context_required`, `permission_denied`, `budget_exceeded`, `approval_unavailable`, `model_unavailable`, `model_error`, `replay_mismatch`, `flow_error` and `timeout`.

### 3.2 Language Runner Transport Models (roadmap)
* **In-Process Coroutine Model (Lua / QuickJS — Tier 0):**
  * Embedded directly inside the Execution Engine (e.g., `gopher-lua` in Go or `lupa` in Python).
  * Standard OS libraries (`os`, `io`, `package.loadlib`) are stripped before script load.
  * Calling `ask`, `call`, `tool`, or `approve` executes a coroutine `yield` to the Engine, which performs async I/O and calls `resume` with the result—consuming kilobytes of RAM with sub-millisecond startup.
* **Out-of-Process JSON-RPC Worker Pool (Python / TypeScript — Tier 1 & Tier 2):**
  * The Execution Engine spawns isolated language runner processes (or connects to sandboxed containers) communicating via bidirectional **JSON-RPC 2.0 over `stdio` or Unix Domain Sockets**.
  * User Agent SDK binds the current execution context via `contextvars` (Python) or `AsyncLocalStorage` (Node/Bun/Deno), allowing completely zero-boilerplate top-level imports (`from loomex import ask, call, tool, approve, meta`).

---

## 4. Canonical Data Contracts

### 4.1 Agent metadata and system configuration

The complete example in section 2.2 shows the binding contract. The local loader accepts top-level `agent`, `bindings`, `params`, `schemas`, `context` and `security` mappings. It rejects unknown fields. All three manifest formats must decode to JSON-compatible data with unique keys. `agent.id` is required. `version` defaults to `"0"`; description defaults to the empty string. Reload the project to adopt a changed release. The revision hash covers the normalized manifest, selected prompt text and flow source.

The local CLI reads security policy and user context from a trusted system config file. An embedding application supplies these objects itself. See [the example system config](../examples/doc_review/mock_data/system.json). Agent input cannot supply deployment permissions.

### 4.2 Engine-Agent RPC Envelope (planned worker transport)
```json
{
  "jsonrpc": "2.0",
  "id": "rpc-7731",
  "method": "engine.call",
  "params": {
    "session_id": "sess-20261129-01",
    "trace_id": "tr-991a",
    "caller_agent_id": "content-publisher-orchestrator",
    "target_agent_id": "topic-critic",
    "call_depth": 1,
    "payload": {
      "proposal": { "title": "Deterministic Agent Loops", "outline": ["..."] }
    },
    "output_schema": { "type": "object", "required": ["passed", "score", "critique"] }
  }
}
```

### 4.3 Local diagnostics

`loomex check --project DIR` parses and compiles flows without executing their module bodies. Direct literal calls to `ask`, `call` and `tool` are checked; computed targets and aliased imports are checked at runtime. Ambiguous artifact matches list every path. CLI errors use stderr and a nonzero exit status.

```json
{"error":"invalid_project","message":"review.py:8: unknown or undeclared ask target 'asses'"}
```

---

## 5. Tiered Sandbox Isolation & Zero-Trust Governance

### 5.1 Agent Security and Permissions

Effective permissions combine candidate declarations with deployment policy:

```text
meta candidate declarations
    ∩ system allowlists (when present)
    - global and Agent-specific deny rules
    = effective runtime permissions
```

`[security]` in `meta/*.meta.*` lists sub-agents and tools that the Agent declares as
candidates; it does not grant authorization. System `[security]` or `security_file`
defines deployment policy: `default_policy = "allow"` trusts declarations and applies
deny rules, while `default_policy = "deny"` requires explicit allowlist entries.

Prompts, Skills, and model output cannot modify security policy or expand capabilities
beyond manifest declarations. Final tool, sub-Agent, context, scope, and budget
authorization remains bounded by local security and deployment policy.

Artifact roots govern discovery. Enforce write access through deployment identities, filesystem permissions or mounts, including any shell or repository tools available to an editor. Keep AI-writable prompt drafts and evolution candidates outside published roots and make the selected release read-only to the runner. Skill and prompt evolution follows a CI/CD-style gate (`Capture -> Reflect -> Abstract -> Evaluate -> Approve -> Publish`): evaluate a candidate against the consuming agent's fixtures (`mock_flow`) before an authorized publisher promotes its revision. Agents cannot self-modify `agent_security` policies or live manifests. The effective tool and sub-agent permissions are governed by `agent_security` (`default_policy` + `allow`/`deny`) intersected with manifest declarations.

The current runner executes trusted native Python with the system process's permissions. The optional deadline bounds the worker lifetime. The following isolation profiles are roadmap designs:

| Sandbox Tier | Target Runtimes | Isolation Boundary | Network & Filesystem Policy |
| :--- | :--- | :--- | :--- |
| **Tier 0 (In-Process)** | Lua, QuickJS | Memory-isolated VM; stripped OS/IO/FFI libraries. | Zero direct OS/network access; all I/O exclusively via Engine ABI. |
| **Tier 1 (OS / Wasm)** | Python, TypeScript | Stripped environment variables (`AWS_*`, `SSH_*`, API keys removed); OS process jail (`seccomp` / `sandbox-exec`) or Wasmtime. | Filesystem restricted to `allowed_read_paths` / `allowed_write_paths`; Default-Deny egress unless `allow_network = true`. |
| **Tier 2 (Hard Isolation)** | Untrusted 3rd-party Python/TS bundles | Read-only ephemeral Docker container (`--network none`) or MicroVM (Kata/Firecracker / **Airlok**). | Air-gapped container; Engine ABI & MCP requests tunneled via scoped single-use proxy tokens. |

---

## 6. Pluggable Backend SPIs & Ecosystem Integration

The local implementation accepts async model, tool and approval callbacks and a context provider. The following SPI design describes planned distributed execution and isolation providers.

```mermaid
flowchart TD
    HOST["Engine ABI"] --> EXEC["Execution provider"]
    HOST --> RUN["Language runner"]
    RUN --> ISO["Isolation provider"]
    EXEC --> LOCAL["Local async runtime"]
    EXEC --> DIST["Proposed distributed adapters"]
    ISO --> OS["OS or Wasm"]
    ISO --> VM["Container or MicroVM"]
```

### 6.1 Core SPI Signatures (Python / TypeScript / Go Reference)
```python
class ExecutionBackendSPI(Protocol):
    async def execute_ask(self, ctx: ExecContext, prompt: str, schema: dict | None) -> Any: ...
    async def dispatch_call(self, ctx: ExecContext, target_agent_id: str, payload: dict) -> Any: ...
    async def invoke_tool(self, ctx: ExecContext, tool_uri: str, params: dict) -> Any: ...
    async def suspend_approval(self, ctx: ExecContext, payload: dict) -> ApprovalDecision: ...

class LanguageRunnerSPI(Protocol):
    def supported_extensions(self) -> list[str]: ...
    async def invoke_entrypoint(self, script_path: Path, entrypoint: str, inputs: dict, abi: HostABI) -> Any: ...

class SandboxProviderSPI(Protocol):
    async def spawn_isolated(self, tier: str, policy: SecurityPolicy, command: list[str]) -> IsolatedProcess: ...

class KnowledgeProviderSPI(Protocol):
    def current(self, principal: str) -> str | None: ...
    def authorized(self, principal: str, scope: str | None) -> bool: ...
    def resolve(self, principal: str, scope: str | None, slots: set[str], as_of: str, *, detail: str = "summary") -> dict: ...
    async def expand(self, content_ref: str) -> Any: ...

class EmbeddingProviderSPI(Protocol):
    model_id: str
    async def embed(self, texts: list[str]) -> list[list[float]]: ...

class RetrievalProviderSPI(Protocol):
    """Pluggable RAG adapter for external engines (LlamaIndex, RAGFlow, Haystack, vector/BM25 stores)."""
    async def query(self, namespace: str, query_text: str, *, filters: dict | None = None,
                    top_k: int = 10, detail: str = "summary") -> list[dict]: ...
    async def fetch(self, content_ref: str) -> Any: ...

class RunObserverSPI(Protocol):
    """Event hook emitting structured run traces for external Memory/Experience/Evolution pipelines."""
    async def on_run_complete(self, summary: dict) -> None: ...

class AgentDiscoverySPI(Protocol):
    """Optional dynamic capability discovery (e.g. AGNTCY/OASF), always intersected with local agent_security."""
    async def discover(self, capability_tags: list[str]) -> dict[str, str]: ...
```

### 6.2 Proposed ecosystem integrations
* **octpex Integration:**
  * `.meta.toml` compiles directly into octpex's `ArmManifest` (registering `capability_tags`, `model_tier`, and escalation bounds).
  * `call("sub_agent", ...)` translates into an octpex `NervousEnvelope` over the Lateral/Vertical NATS Bus, automatically offloading large payloads to `sub://` Shared Data Substrate references.
  * `tool("mcp://...")` routes through octpex's **Dynamic MCP Box**, enabling Loomex workflows to benefit from self-evolving tools synthesized by `Octo-Brain`.
* **Airlok Integration:**
  * Setting `sandbox_tier = "tier2"` routes script execution and high-risk MCP tool calls through **Airlok** for hop-by-hop token attenuation, AST safety scanning, and MicroVM containment.
* **RAG & Knowledge Engines (Built-in SQLite Hybrid + LlamaIndex, RAGFlow, Graphiti):**
  * **Intermediate RAG Abstraction Layer:** `EmbeddingProviderSPI` (`http` `/v1/embeddings` or `script` such as local ONNX `bge-small-zh-v1.5` / `bge-m3`), `semantic_chunk` / `ingest_directory` (automatic Markdown/text/JSON chunking & indexing from `data_dir`), and `RetrievalProviderSPI` decouple flow code from retrieval backends. Switching between built-in zero-dependency `SQLiteRetrievalProvider` (`sqlite_fts` / `sqlite_hybrid` with FTS5 + float32 cosine vector + RRF) and external RAG engines (**LlamaIndex** via `llamaindex`, **RAGFlow**, **LangChain**, **Haystack** via `script`) requires only `system.toml` / `system.json` configuration, exposing unified `rag://query` and `rag://fetch` tools with `detail` (`reference` / `summary` / `full`) progressive retrieval.
  * `KnowledgeProviderSPI` and `RunObserverSPI` decouple Loomex from storage backends so temporal knowledge graphs (**Graphiti**), SQLite/KV stores, or an independent multimodal Knowledge Engine can manage facts, preferences, and post-run experience extraction without bloating Loomex.
* **Agent Discovery (AGNTCY / OASF):**
  * `AgentDiscoverySPI` allows dynamic lookup of specialist descriptions by capability tags, while local `agent_security` policies remain the final authorization boundary.

---

## 7. Recommended Repository Directory Structure & Roadmap

### 7.1 Implemented repository layout

| Path | Responsibility |
| --- | --- |
| `loomex/loader.py`, `loomex/schemas.py` | Manifest normalization, JSON Schema validation, artifact binding, Markdown steps and Python AST checks |
| `loomex/runtime.py` | Context provider, per-task `FlowContext`, security policy, and budgets |
| `loomex/models.py`, `loomex/testing.py` | Chat-completions adapter, multi-model fallback, ordered replay and request capture |
| `loomex/cli.py`, `loomex/errors.py` | Check (`--details`), `vars`, run, JSON diagnostics, error codes and optional worker deadline |
| `templates/`, `examples/`, `tests/` | Copyable config templates, runnable examples (`summarize`, `doc_review`) and regression tests |
| `meta/*.meta.*` | Authoritative Loomex Agent binding, security declarations, context, parameters, and JSON Schemas |
| `flows/*.py` | Deterministic Agent orchestration and `flow.ask` / `flow.call` / `flow.tool` usage |
| `agents/*.skill.md` | Loomex-native named prompt templates with optional metadata and variables |
| `agents/<agent-id>/SKILL.md` | Sub-Agent or named Agent Skill metadata and instructions |
| `agents/<agent-id>/loomex.toml` | Optional standard-Skill-to-Loomex execution defaults |
| `agents/<agent-id>/{scripts,references,assets}/` | Optional Skill resources; scripts are not executed implicitly |

Skill metadata is descriptive and does not confer capability or authorization. Tool,
sub-Agent, context, network, model, and script declarations become effective only through
matching meta manifests and the local `agent_security` policy. Matching meta configuration
is the runtime authority; missing fields may use Skill metadata only as defaults or
discovery hints. Prompts and Skill files cannot elevate their own permissions.

Skill evolution may change instructions and descriptive metadata, but it is not an
execution-policy mechanism. Published meta manifests, system security, and deployment
authorization are deterministic control planes and require explicit operator approval
before changes take effect.

The `meta/` directory may be empty or omitted. Empty or absent meta does not affect Skill
discovery or prompt-only loading, but matching meta is needed for runtime identity,
bindings, context, schemas, or security declarations. When `loomex.toml` lists `meta`,
the directory itself should exist. Meta is not an elevation mechanism and cannot bypass
local `agent_security` or deployment authorization.

### 7.2 Phased Implementation Roadmap
* **Phase 1 (Core Triad & Python MVP):** Includes the manifest resolver, Markdown step parsing, manifest validation, a local context provider, scoped model input assembly, `loomex check` linter, zero-boilerplate Python SDK (`ask`/`call`/`tool`/`approve`/`meta`), `mock_flow` test harness, and the `review` end-to-end example.
* **Phase 2 (Polyglot & Sandboxing):** Add embedded Lua Tier-0 coroutine runner, TypeScript/JS JSON-RPC runner, cron scheduler, and Tier-1 OS process sandboxing.
* **Phase 3 (Distributed Fabric & Zero-Trust Integration):** Deliver `octpex_backend`, `temporal_backend`, and `tier2_airlok` sandbox provider, plus `loomex pack` for portable bundle distribution.
