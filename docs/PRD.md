# Product Requirements Document (PRD): Loomex

[简体中文](PRD_CN.md) · [Quickstart](../README.md)

**Project Name:** Loomex (织网)
**Tagline:** Minimalist Multi-Agent Orchestration — Simple Native Code for Complex Flows, Decoupled from Prompt Skills (`.skill.md`) & Ops Config (`.meta.toml`/`.yaml`/`.json`)  
**Document Version:** 1.3.0  
**License:** Apache License 2.0  
**Status:** Python local runtime 0.1.0 available. Polyglot execution and distributed adapters are roadmap items.

---

## 1. Product Vision & Strategic Overview

### 1.1 Vision Statement
**Loomex** is a minimalist, polyglot **Multi-Agent Orchestration Framework**. Rather than trying to encode deterministic control flow inside Markdown or adopting the heavy abstractions of frameworks like ADK, MAF, CrewAI, Temporal, or LangGraph, Loomex cleanly separates **ops configuration**, **prompts**, and **orchestration**—letting developers express complex workflows with simple, ordinary code.

Loomex uses a **Triad Separation** for every agent unit:
1. **Ops & Contract Layer (`.meta.toml` / `.meta.yaml` / `.meta.json`):** Multi-format manifests owning agent identity, bindings, context slots, parameters, and permissions.
2. **Prompt Layer (`.skill.md`):** Human-readable Skill Markdown with optional YAML metadata and addressable LLM reasoning steps (`## step_name`).
3. **Orchestration Layer (`.py` today; `.ts` / `.lua` planned):** Multi-language, zero-boilerplate native functions expressing complex control flow via four minimal primitives (`ask`, `call`, `tool`, `approve`).

### 1.2 Scope Boundaries (What Loomex IS vs. IS NOT)
* **What Loomex IS:** A developer-facing authoring specification, static cross-file linter (`loomex check`), polyglot local runtime, and pluggable frontend for distributed execution engines.
* **What Loomex IS NOT:** Loomex is **not** a distributed cluster message bus (delegated to distributed fabrics like **octpex**), **not** an LLM inference server, and **not** a hypervisor sandbox (delegated to zero-trust runtimes like **Airlok** for high-risk workloads).

---

## 2. Problem Statement & Core Pain Points

| Pain Point | Limitation in Existing Approaches | Loomex Solution |
| :--- | :--- | :--- |
| **1. Non-Deterministic Flow** | Prompt-only specifications leave loops, retries, and sub-agent routing to LLM probability, causing unpredictable execution. | **Native Script Control Flow:** Loops, retry ceilings, conditional branching, and concurrency are written in native Python, TypeScript, or Lua. |
| **2. Prompt-Code Coupling** | Code-first SDKs embed long instructions directly inside source code; domain experts cannot tune prompts without risking code regressions. | **Triad Separation:** Prompt engineers edit pure `*.skill.md`; ops teams tune `.meta.toml`; developers maintain `.py`/`.ts`/`.lua` independently. |
| **3. Fragile YAML DSLs** | YAML-based workflow tools suffer from indentation traps, implicit type coercion, and lack of IDE autocomplete or static type checking. | **TOML Default + Native Tooling:** Type-safe TOML contracts paired with native `mypy`, `ruff`, `tsc`, and `pytest` verification. |
| **4. Heavy test setup** | Testing decisions against a live model is slow and variable. | `mock_flow` replays model results through the real bindings and captures outgoing model requests. |
| **5. Script privileges** | Native scripts inherit the system process's access. | The local runner accepts trusted scripts. The roadmap adds isolated workers for third-party code. |

---

## 3. Core Concepts & Minimalist Orchestration

Instead of forcing developers to learn state graphs, workflow DSLs, or nested wrapper classes (e.g., `SequentialAgent`, `ParallelAgent`, `LoopAgent`), Loomex organizes multi-agent workflows with independent files and plain language constructs:

### 3.1 The Triad Agent Unit
Each named, runnable agent has one meta manifest. Small projects can keep same-stem files together. Larger projects can list multiple agent, flow, and prompt directories in the optional project file `loomex.toml`. The manifest binds one flow and its logical prompt steps. Several agents can share a flow or a prompt, and one flow can use steps from several Markdown files. A pure orchestrator needs only meta and flow. A prompt-only worker uses meta and one selected prompt step.

Discovery directories describe where artifacts live. Deployment controls who can write them and which requested capabilities a run receives. An AI prompt editor can write candidates to a draft directory. A release selects the tested revision for each consuming agent, so one agent can adopt a shared prompt before another.

### 3.2 Deterministic Workflow Patterns
Rather than forcing developers to assemble nested framework wrapper classes (e.g., `SequentialAgent`, `ParallelAgent`, `LoopAgent`), Loomex expresses all canonical multi-agent patterns directly through native script control flow + the Host ABI:

| Workflow Pattern | How Loomex Expresses It | Built-in Framework Safeguard |
| :--- | :--- | :--- |
| Sequential pipeline | Chain ordinary `await` calls. | Static checks for literal targets and runtime JSON Schema validation. |
| Parallel branches | Use Python `asyncio.gather`. | Branches share the run budget and retain their task-local agent frame. |
| Bounded loop | Express business limits in `for` or `while`. | Limit engine calls and call depth. The CLI can terminate a worker on timeout. |
| Conditional routing | Use native conditions, or explicitly request model selection with `ask(..., candidates=[...])`. | Only eligible IDs or a clarification question pass validation. A valid choice can still be semantically wrong. |
| Sub-agent delegation | `await call(agent_id, inputs)` returns to the calling flow. | Intersect declared and granted targets at dispatch. |
| Scheduled execution (planned) | Declarative cron with Forbid, Allow or Replace policies. | Scheduler adapter owns overlapping runs. |
| Human approval | `await approve(payload)` returns a boolean. | Local handler or CLI confirmation in a live process. Durable approval belongs to a future backend. |

### 3.3 Tools & Protocol Integration (MCP)
External capabilities use `await tool(uri, params)`. The execution engine registers async handlers by URI and enforces `allowed_mcp_tools` plus deployment grants. Native MCP transport is supported.

### 3.4 Context, Parameters & Variable Scoping
* **System Variables (`$UPPER_SNAKE_CASE`):** Read-only runtime metadata auto-injected into Markdown prompts (`$AGENT_ID`, `$SESSION_ID`, `$STEP_NAME`, `$RETRY_COUNT`, `$TIMESTAMP`).
* **Business variables (`$lower_snake_case`).** Pass the variable object explicitly, for example `ask("draft", {"topic": topic})`.
* **Strategy parameters (`flow.params`).** Each run reads a fixed configuration revision. An authorized threshold change takes effect in subsequent runs.
* **Scoped context.** An agent declares the kind of context it needs, such as `work_context`. The system resolves its current scope for the authenticated user and task at run start. Applications provide the employment history, workspace selection and access policy. A job change requires no edit to the agent files.
* **Effective facts & knowledge assets.** Applications distinguish a personal preference, an organization-specific convention, and a fact that changes with time (`valid_from`, `valid_until`). A preference for concise reports can follow the user. Company A's report template belongs to A. Eligibility based on age uses a birth date, an evaluation date, and the effective threshold. External knowledge and RAG providers can return `reference` or `summary` views first (progressive retrieval) before expanding full evidence.

### 3.5 Static Linting & Evaluation (`loomex check` & `mock_flow`)
* **Static checks.** Validate manifest identities, artifact paths, literal step names, variables and declared targets. Dynamic Python decisions are validated during execution.
* **Testing.** Use `mock_flow` to replay responses through the same loader, system policy and context assembly as a live model.

---

## 4. Framework-Level Execution Lifecycle

A run loads a project snapshot, selects the agent by ID and resolves context for the principal and task. All four primitives pass through the execution engine. A direct call skips model routing. A routed call uses only the descriptions of eligible candidates; `{"question":"..."}` returns to the caller without invoking a specialist. The runtime validates the final result against the agent's output contract when one is declared.

```mermaid
flowchart TD
    A["Prepare run"] --> B{"Required context available?"}
    B -->|No| C["Return context_required"]
    B -->|Yes| D["Execute flow"]
    D --> E{"Known target?"}
    E -->|Yes| F["Call specialist"]
    E -->|No| G["Ask routing step"]
    G -->|Selected| F
    G -->|Ambiguous| H["Return question"]
    F --> I["Continue caller"]
```

---

## 5. Ecosystem Positioning & Differentiation

Loomex stays intentionally minimalist at the **Authoring & Orchestration Layer**—avoiding the weight of monolithic agent frameworks while remaining composable with distributed execution fabrics like **octpex**:

| Ecosystem Framework | Typical Overhead | Loomex Approach |
| --- | --- | --- |
| Google ADK / CrewAI / MAF | Heavy framework-specific wrapper classes, role objects, and runtime abstractions. | Plain async functions + 4 primitives (`ask`, `call`, `tool`, `approve`) with zero wrapper classes. |
| LangGraph | Explicit graph/node/edge/reducer boilerplate for branching and loops. | Native `if`/`for`/`asyncio.gather` control flow—simple code for complex flows. |
| Temporal | Heavy cluster infrastructure and replay constraints for local workflows. | Lightweight local runner; durable backends remain an optional future adapter. |
| LlamaIndex / RAGFlow / Graphiti | Dedicated RAG pipelines and temporal knowledge graphs. | Built-in zero-dependency SQLite FTS5 + vector hybrid RAG (`sqlite_fts` / `sqlite_hybrid` with semantic chunking & `data_dir` ingestion) for local use, plus config-driven `RetrievalProviderSPI` & `EmbeddingProviderSPI` to plug in external RAG engines (LlamaIndex, RAGFlow, Haystack) or `KnowledgeProviderSPI` for temporal knowledge graphs (Graphiti). |
| AGNTCY / OASF | Distributed agent capability discovery. | Optional `AgentDiscoverySPI` for dynamic routing, still bounded by local `agent_security`. |
| octpex | General-purpose distributed multi-agent fabric. | Planned distributed backend for cross-node dispatch, NATS messaging, and shared payloads. |
| Airlok | Zero-trust isolation runtime. | Planned sandbox provider for untrusted third-party scripts. |

---

## 6. Core Functional Requirements

* **FR-1 Manifest-owned bindings.** Discover manifests under configured agent roots. Resolve explicit bindings or unique same-stem defaults. Report ambiguity with all candidate paths. Markdown supplies prompt text and addressable steps. The architecture defines the shared TOML/YAML/JSON binding model.
* **FR-2 Cross-file validation.** Resolve literal `ask()` names through the agent's step map and check each target heading. Validate known variables and literal tool and agent references. The execution engine checks computed names, actual inputs and effective grants at dispatch.
* **FR-3 Polyglot Engine-Agent ABI:** Provide identical `ask`, `call`, `tool`, `approve`, and `meta` semantics across Python, TypeScript/JS, and embedded Lua runtimes.
* **FR-4 Execution limits.** Local engine call and depth limits plus an optional CLI wall-clock deadline. OS/Wasm and MicroVM isolation, egress controls and cron policies are future milestones.
* **FR-5 Scoped execution context.** Resolve required and optional context slots before model calls. Scope changes apply on the next run, including a new turn in an existing conversation. Rebuild model inputs from authorized messages, summaries, retrieved documents, and tool results. Preserve the effective revisions used for past decisions.
* **FR-6 Controlled prompt evolution.** A deployment can restrict an editor to drafts and promote a tested prompt revision per agent. Writing a draft alone cannot change a live binding, workflow, or grant.
* **FR-7 Specialist selection.** Publish descriptions in meta. Direct calls return a JSON value. An explicit model routing step returns exactly one eligible agent ID or one clarification question.

### 6.1 Acceptance scenarios

| Scenario | Expected result |
| --- | --- |
| Two agent manifests select the same review flow and bind `assess` to different prompts. One prompt also serves a third agent. | Each agent runs its own selected combination. Promoting a tested revision for one leaves the other agents on their selected releases. |
| A second flow root introduces a duplicate implicit match. | Both `loomex check` and run preparation report the candidate paths. An explicit binding resolves the choice. |
| A member is 23 when evaluated, then reaches 25 under the same minimum age of 25. | Evaluating on the 25th birthday passes with the same rule and agent release. If the organization instead lowers the threshold to 21, a new run uses the new rule revision. Both earlier decisions and their dates remain explainable. |
| A report writer leaves A and later joins B, in the same conversation. | With no active organization, a required work slot prompts for scope or ends the run. On joining B, the next report may use B's material and applicable personal preferences. A's old messages, template, summaries, retrieval hits and tool results stay out of the model input. |
| A request is planned, post-deployment, or ambiguous. | The direct branch skips the router. The model route invokes one eligible specialist or returns a clarification question without calling a child. |

---

## 7. Reference Application Examples (`examples/`)

The included `examples/summarize/` and `examples/doc_review/` demonstrate a single-step prompt-only agent and a bounded evaluate-and-correct loop. The following application scenarios are planned examples:

* **Example 1 — `examples/content_pipeline/` (Cron + Dual Bounded Loops + HITL + Parallel Fan-Out):**  
  Demonstrates a scheduled orchestrator coordinating 6 Triad agents (`trend-researcher` $\rightarrow$ bounded `topic-planner` $\leftrightarrow$ `topic-critic` loop $\rightarrow$ bounded `article-writer` [with RAG/Web MCP] $\leftrightarrow$ `article-critic` loop $\rightarrow$ HITL `approve()` fallback $\rightarrow$ parallel `social-adapter` publishing across LinkedIn, Reddit, GitHub, Substack, Medium, and Facebook). Non-technical editors modify platform formatting in `social_adapter.agent.md` while operators tune retry limits and active platforms in `.meta.toml`.
* **Example 2 — `examples/aiops_sec_auditor/` (Cron + Self-Healing Retry + High-Risk Approval):**  
  Demonstrates periodic log ingestion via MCP, structured anomaly classification, a 3-attempt local patch synthesis loop with a sub-agent, and mandatory HITL suspension before applying production changes.
* **Example 3 — `examples/lua_edge_filter/` (Tier-0 In-Process Sandbox Plugin):**  
  Demonstrates a multi-tenant user-uploaded `.lua` agent executing inside a sub-millisecond memory sandbox with zero filesystem/network access, interacting strictly via `ask()` and `tool()`.

---

## 8. Non-Goals & Release Milestones

### 8.1 Non-Goals (v1.0)
* Inventing a custom Turing-complete scripting language inside Markdown (Loomex intentionally delegates control flow to Python, TypeScript, and Lua).
* Providing a drag-and-drop visual flow editor (v1.0 focuses on Git-native text artifacts, CLI tooling, and IDE interoperability).

### 8.2 Release Milestones
* **Milestone 1 — Spec, Linter & Python Local Runner:** manifest resolver with configurable roots, scoped run context with a local provider, `loomex check`, zero-boilerplate Python SDK, `mock_flow` test utilities, and the review example.
* **Milestone 2 — Polyglot Runners & Tiered Sandboxes:** TypeScript/JS worker runner, embedded Lua Tier-0 coroutine sandbox, cron scheduler, and Tier-1 OS process isolation.
* **Milestone 3 — Distributed & Zero-Trust Backends:** Official backend adapters for **octpex**, **Temporal**, and **Airlok** (Tier-2 MicroVM sandboxing), plus `loomex pack` bundle packaging.
