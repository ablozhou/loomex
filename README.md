<p align="center">
  <img src="docs/imgs/logo-text.png" alt="loomex" width="240">
</p>

<p align="center">
  <strong>Full-Featured Minimalist Multi-Agent Framework</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg" alt="Python 3.11+">
  <a href="README_CN.md"><img src="https://img.shields.io/badge/Language-简体中文-blue.svg" alt="Chinese Readme"></a>
  <a href="docs/PRD.md"><img src="https://img.shields.io/badge/PRD-Document-brightgreen.svg" alt="PRD"></a>
  <a href="docs/ARCHITECTURE.md"><img src="https://img.shields.io/badge/Architecture-Specification-orange.svg" alt="Architecture"></a>
  <a href="docs/DEVELOPMENT.md"><img src="https://img.shields.io/badge/Developer-Guide-purple.svg" alt="Developer Guide"></a>
</p>

loomex is a minimalist multi-agent orchestration framework. Unlike heavy frameworks such as ADK, LangGraph, CrewAI, MAF, and Temporal, it uses simple native code to orchestrate complex flows with a clean separation of roles: **engineers** write control flow in Python, TypeScript, JavaScript, or Lua; **ops** configure resources and permissions in TOML, YAML, or JSON (`meta`); and **prompt ops** maintain skill prompts in `*.skill.md`.

### Core innovations

- **Native control-flow orchestration:** Sequential execution, parallel tasks,
  bounded loops, conditionals, retries, and sub-Agent calls are expressed directly in
  Python, TypeScript, JavaScript, or Lua. This is more natural and maintainable than
  framework-specific Agent types or graph wrappers for complex orchestration.
- **Loomex Skill extension:** Standard Skill discovery metadata can be combined with
  `*.skill.md` prompt templates, YAML metadata, `$variable` placeholders, named steps,
  JSON output contracts, and Agent-specific execution bindings.
- **Separated security and governance:** Prompts, Skill metadata, execution manifests,
  system policy, and deployment authorization remain independent. This supports
  enterprise team separation and avoids allowing prompt or Skill evolution to grant
  undeclared tools or permissions.

Skill files may evolve as part of an Agent lifecycle, but they cannot safely own
execution bindings or permissions. `meta/*.meta.*`, `agent_security`, and system
deployment policy must remain deterministic operator-controlled configuration.

Loomex also discovers Loomex prompt templates in `agents/<agent-name>.skill.md` and
standard or extended sub-Agent Skills in `agents/<agent-id>/SKILL.md`. A matching
`.meta.toml` supplies Loomex-specific execution binding, security, context, and JSON
Schema configuration. Loomex-native named prompt templates use `*.skill.md`; this
extended format may contain YAML metadata and `$variable` placeholders.

Metadata in `SKILL.md` or `*.skill.md` is for discovery and human review only. It does
not grant tools, sub-agents, context, network access, or execution permissions.
Authorization takes effect only when explicitly configured by matching `meta/*.meta.*`
or local `agent_security` policy.

### Directory separation

| Path | Responsibility |
| :--- | :--- |
| `meta/` | Runtime identity, flow binding, context, JSON Schemas, and security declarations. It overrides descriptive Skill metadata and is the authoritative execution configuration. |
| `agents/` | Prompt templates and reusable Agent Skills. `*.skill.md` supports Loomex variables and named steps; sub-Agent `SKILL.md` files support standard or Loomex-extended metadata. |
| `flows/` | Deterministic orchestration written in native code. |
| `mock_data/` | Recorded replies, requests, context fixtures, and example documents. |
| `system.toml`, `system.yaml`, or `system.json` | Deployment configuration for models, MCP, RAG, limits, Depox, telemetry, and plugins. |

The separation is intentional:

- Meta belongs to operators and owns what is allowed to execute.
- Agent Skill files belong to prompt authors and own instructions and discovery metadata.
- Flow files belong to engineers and own deterministic control flow.
- Skill metadata is descriptive and never grants tools or permissions by itself.
- Effective sub-Agent and tool authorization comes from matching meta plus local
  `agent_security` and deployment policy.

#### Security summary

Meta `[security]` declares candidate sub-Agent and tool capabilities. The system
`security` policy or `security_file` is the deployment-level boundary. Effective
permissions are:

```text
manifest declarations ∩ system allowlists - system/Agent deny rules
```

Examples may omit `security_file`; Loomex then uses `default_policy = "allow"` and
manifest declarations are still restricted by deny rules.

A single-step specialist needs only a meta file and a Markdown file, and the runtime can integrate with the distributed framework **octpex** and the security isolation framework **Airlok**.

## 1. Run the example

Use Python 3.11 or later. From the repository root, create and activate a virtual environment, then install and run (the example replays recorded model replies and needs no API key):

```sh
# 1. Create and activate an isolated Python virtual environment
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

# 2. Install loomex and its dependencies in editable mode
python -m pip install -e .

# 3. Statically validate manifests, prompt variables, and flow code
python -m loomex check examples/doc_review

# 4. Run the example (default agent, system, and input_file are configured in examples/doc_review/loomex.toml)
python -m loomex run examples/doc_review
```

The check lists `critic`, `doc-review` and `editor`. The run evaluates a sentence, fixes grammar with `editor`, re-checks it, and returns `passed: true` in 2 rounds.

Add `--trace` to see the parent, model steps, selected child and context revision IDs on stderr. The task result on stdout is JSON. After installation, `loomex` and `python -m loomex` are equivalent.

## 2. Write a flow

The example runs a bounded evaluate-and-correct loop (`critic` ↔ `editor`) capped by `flow.params["max_rounds"]`:

```python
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
```

| Flow operation | Result |
| --- | --- |
| `flow.ask(step, variables, schema=None)` | Render a bound Markdown step and return the model's JSON value. |
| `flow.ask(step, variables, candidates=[...])` | Return exactly `{"agent":"id"}` or `{"question":"..."}`. |
| `flow.call(agent_id, inputs, schema=None)` | Run the child and return its JSON result to the caller. |
| `flow.tool(uri, params)` | Invoke an authorized async handler registered by the execution engine. |
| `flow.approve(payload)` | Await a boolean decision from the system approval handler or the interactive CLI. |

## 3. Bind an agent

This excerpt from the example connects the coordinator flow to its sub-agents and `max_rounds` parameter:

```toml
[agent]
id = "doc-review"
description = "Iteratively evaluate and correct a document within a bounded retry limit."

[bindings]
flow = "flows/doc_review.py"

[security]
allowed_sub_agents = ["critic", "editor"]

[params]
max_rounds = 3
```

`loomex.toml` may name several directories for each of `paths.meta`, `paths.flows` and `paths.agents` (supporting `agents/<agent-id>/SKILL.md` for reusable skills). Explicit artifact paths are project-relative. Use TOML, YAML or JSON for the manifest. With unique same-stem files, bindings can be omitted. Output and input validation use `[input.vars]` / `[output.vars]` or `schemas.output` / `schemas.input`. Read parameters through `flow.params`. [Example files](examples) · [Config templates](templates)

## 4. Connect a model and your application

To run against your model service, set `model_mode = "live"` (the default) and configure `active_models` and `[models.*]` in your system TOML/YAML/JSON file (or set `LOOMEX_MODEL_URL` and `LOOMEX_MODEL`), and set `LOOMEX_API_KEY` if bearer auth is used. To run offline with mock replies, set `model_mode = "mock"` and `replay_file = "replies.json"` (as in [mock_data/system.json](examples/doc_review/mock_data/system.json)). The adapter reads a JSON value from `choices[0].message.content`. Even plain text responses must be encoded as JSON strings. A custom async model callable can return a Python JSON-compatible value directly.

```python
from loomex import Loom


async def handle_request(project, system_config_path, user_id, inputs):
    loom = Loom.from_config(project, system_config_path)
    return await loom.run("doc-review", inputs, principal=user_id)
```

The system reads the principal from its authenticated session. New runs rebuild context, even with the same session ID. Pass fresh task input to `run` and provide historical messages, summaries and retrieved material through the context provider so scope tags can be checked. CLI `--principal` and `--system` are trusted local operator inputs. [Mock system configuration](examples/doc_review/mock_data/system.json)

For RAG, configure `[embedding]` (`http` `/v1/embeddings` or `script` such as local ONNX) and `[retrieval]` (`sqlite_fts`, `sqlite_hybrid` with `data_dir` automatic semantic chunking, or external `llamaindex` / `script` adapters) in your system config to auto-register `rag://query` and `rag://fetch` progressive retrieval tools. [Sales query RAG example](examples/sales_query/README.md)

## 5. Test and operate

```sh
python -m unittest discover -s tests -v
```

Use `loomex.testing.mock_flow` for an in-process replay and inspect `loom.model.requests` for the rendered prompt, candidates and actual context. Configure `max_calls` and `max_call_depth` in the system config file. Set CLI `--timeout 30` to terminate a worker after 30 seconds, including pure Python computation. Use `--interactive` for terminal approvals. Errors have a stable code and CLI failures return a nonzero exit status.

Version 0.1 executes trusted local Python flows. The worker deadline is a process lifetime limit. Durable resume, untrusted-code isolation, native MCP transport, TypeScript/Lua runners and distributed backends including octpex are roadmap items.
