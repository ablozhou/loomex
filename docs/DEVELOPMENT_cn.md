# Loomex 开发文档

[English](DEVELOPMENT.md) · [快速开始](../README_CN.md) · [架构设计](ARCHITECTURE_CN.md)

本文档面向 `loomex` 开发者，介绍本地开发、Agent 编写、配置文件驱动的系统集成、单元测试及 CLI 使用方式。

---

## 1. 环境准备与测试

需要 **Python 3.11 或更高版本**。在仓库根目录创建并激活虚拟环境后，以可编辑模式安装并运行测试：

```sh
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -e .
python -m unittest discover -s tests -v
```

运行内置评审示例：

```sh
python -m loomex check --project examples/doc_review
python -m loomex run doc-review --project examples/doc_review --system examples/doc_review/mock_data/system.json --input-file examples/doc_review/mock_data/request.json --trace
```

---

## 2. 项目结构与三层编写规范

可选的 `loomex.toml` 位于项目根目录，用于配置三类资源的发现目录（路径相对于 `loomex.toml`）：

```toml
[paths]
root = "."                    # 总目录：所有 Agent 配置与代码的根位置
# projects = ["review"]       # 可选：按标准 meta/、flows/、agents/ 组织的子项目目录
meta = ["meta"]
flows = ["flows"]
agents = ["agents"]
```

未提供 `loomex.toml` 时，默认以项目根目录同时作为三类资源的根目录。

#### 目录和文件用途

| 路径 | 用途 | 优先级 / 所有权 |
| :--- | :--- | :--- |
| `loomex.toml` | 配置资源发现目录和 CLI 默认值。 | 项目配置。 |
| `meta/*.meta.*` | 定义可运行 Agent：ID、版本、描述、角色、能力标签、流程绑定、步骤、上下文、参数、JSON Schema 和安全声明。 | 同名 Agent 或 Skill 的最高优先级运行覆盖配置。 |
| `flows/*.py` | 使用 `async def run(flow, inputs)` 实现确定性编排。 | 工程师维护的流程代码。 |
| `agents/*.skill.md` | Loomex 原生提示词模板，可带 YAML metadata、`##`命名步骤和 `$variable`占位符。 | 提示词作者维护的指令。 |
| `agents/<agent-id>/SKILL.md` | 子 Agent或命名 Agent的标准或 Loomex扩展Skill，可带变量和 metadata。 | 子 Agent发现与执行入口。 |
| `agents/<agent-id>/loomex.toml` | 标准子 Agent Skill的可选 Loomex运行默认配置。 | 优先级低于同名 meta清单。 |
| `agents/<agent-id>/{scripts,references,assets}/` | 可选脚本、按需参考资料和静态资源。 | Skill资源；脚本不会自动执行。 |
| `system.toml` / `system.yaml` / `system.json` | 模型、MCP、RAG、限额、Depox、遥测和插件运行配置。 | 部署与运维配置。 |
| `agent_security.toml` | 子 Agent 调用和工具的最终运行时允许/拒绝策略。 | 安全策略；不能由发现元数据取代。 |
| `mock_data/` | 回放回复、请求、夹具和示例文档。 | 测试或演示数据。 |
| `templates/` | 项目、清单、安全、系统和 Skill模板。 | 作者参考。 |

职责刻意分离：

- **`SKILL.md`**：描述可复用能力及适用场景。
- **`.meta.toml`**：决定 Loomex如何执行能力以及声明哪些运行边界。
- **`flow.py`**：实现确定性行为。
- **`*.skill.md`**：提供 Loomex原生的命名提示词模板和变量。

#### Skill metadata 与授权边界

`SKILL.md`或 `*.skill.md`中的 metadata只用于发现、文档展示、界面展示或
Depox等注册中心，不是隐式安全授权。

- `description`、`role`、`capability_tags`和 `allowed-tools`不会授予实际执行权。
- 脚本、文件、网络、MCP、模型、子 Agent和上下文声明，只有在有效 Loomex授权配置中
  明确出现时才生效。
- 同名 `meta/*.meta.*`覆盖 Skill metadata，负责运行时身份和执行绑定。
- 如果 meta中没有相应运行字段，可将 `SKILL.md`或 `*.skill.md`中的值仅作为
  默认值或发现提示读取，不直接授予权限。
- 子 Agent和工具的最终授权由 Loomex `agent_security`与清单声明的交集决定。
- Prompt或 Skill文件不能自行授予额外工具、修改权限，也不能修改线上安全策略。

Skill演进可修改指令和描述性 metadata，但不能成为执行策略机制。执行绑定、工具声明、
子 Agent关系、上下文依赖、JSON Schema 和安全策略必须保持为确定性的运维配置。
演进流程生成的候选文件不得直接进入已发布的 `meta/`或线上系统策略；只有授权运维或
发布者审批晋级后才能生效。

标准 Skill模式下，同名 `meta/<name>.meta.*` 是覆盖配置，不是第二个 Agent。
它可补充流程绑定和运行边界；若不存在，则使用标准 Skill及其可选的
`loomex.toml`。本地 `agent_security`始终是最终运行授权边界。

#### Metadata 所有权与提示词演进的权衡

Loomex 支持两种维护模式：

1. **`*.skill.md` 同时维护 metadata 与提示词**：适合可独立分发、复用的 Skill。
   可选 YAML frontmatter 包含名称、描述、角色、能力标签、许可证、兼容性等。
   Prompt变量和 JSON 返回示例可保留，但应明确这是 Loomex扩展格式。
2. **提示词放 `*.skill.md`，受保护的 metadata 放 `meta/*.meta.*`**：推荐的项目模式。
   meta负责稳定的Agent身份、版本、角色、能力标签、绑定、上下文、Schema 和安全声明，
   防止提示词演进或 Skill自我进化时意外修改路由、权限或契约。

这种分工会增加文件数量，但保留了清晰的职责分离：

- 提示词作者维护 `SKILL.md`或 `*.skill.md`。
- 运维维护 `meta/*.meta.*`、系统策略和 `agent_security.toml`。
- 工程师维护 `flows/*.py`。

`SKILL.md`保持 Agent Skills兼容；`*.skill.md`是 Loomex扩展格式，
可使用 `$variable`占位符和多个 `##`步骤。项目可只使用 `*.skill.md`、
只使用 `SKILL.md`，或同时保留两者：前者用于执行模板，后者用于可移植发现。

### 多 Agent 协作的目录组织建议

由于 `paths.meta`、`paths.flows` 和 `paths.agents` 均支持**多目录列表**且递归发现，框架不强制单一目录树，可根据团队和项目规模选择：

1. **小型项目（按职责分层，即 `examples/doc_review/` 方式）**：
   顶层分 `meta/`、`flows/`、`agents/`。主 Agent使用 `agents/<main-agent>.skill.md`，子 Agent使用 `agents/<sub-agent>/SKILL.md`。适合 2～5 个紧密协作的 Agent，运维、开发、业务人员按目录天然隔离。
2. **中大型多域协作项目（按业务域聚合 + 内部三层分离）**：
   每个协作域各自维护 `meta/`、`flows/`、`agents/`，跨领域复用放 `shared/`，并在 `loomex.toml` 中把各域目录加入对应列表：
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
   这样既能在一个业务域目录下看清协作全貌，又保留了配置、流程和能力的物理分离。
3. **微型单 Agent / 插件包（同目录平铺）**：
   省略 `loomex.toml`，将 `foo.meta.toml`、`foo.py`、`foo.skill.md` 放在同一目录即可按同文件名自动绑定。

### 标准 Agent Skills 兼容

Loomex 可在 Agent 根目录下发现标准 Agent Skills：

```text
agents/
├── main-agent.skill.md      # 主 Agent Loomex提示模板
├── brief/
│   ├── SKILL.md
│   ├── loomex.toml
│   ├── scripts/
│   ├── references/
│   └── assets/
└── polish/
    └── SKILL.md
```

`SKILL.md` 保持可移植性：加载器读取其 `name`、`description`、`metadata`、
`allowed-tools` 和 Markdown 正文，并适配为现有 Loomex `Agent` 模型。Skill 目录内可选
的 `loomex.toml` 提供 flow 绑定、上下文、参数、JSON Schema 和安全声明等 Loomex 扩展。

配置优先级如下：

1. 同名 `meta/<skill-name>.meta.*` 作为覆盖层，优先级最高。
2. Skill 内部的 `loomex.toml` 提供 Loomex 默认配置。
3. `SKILL.md` 提供可移植的身份、描述、版本提示、工具提示和正文。
4. `meta/` 可以不存在或为空：不会影响标准 Skill 的发现与纯提示词加载；同名
   meta仅在需要覆盖运行身份、流程绑定、上下文、Schema 或安全声明时才需要提供。

`meta/`不是“赋予更高权限”的目录。它是运行配置的权威覆盖层：

- 如果 Skill metadata声明了一个工具或能力，同名 meta没有声明或授权它，仍不会向
  运行时授予该能力。
- 如果同名 meta声明了不同的描述、版本、绑定、上下文或工具策略，则运行时以 meta为准。
- `meta/`只为空时，Skill仍可被发现，但除非 Skill自身或系统配置已有有效执行默认值，
  Agent可能只有发现信息而不能执行。
- 在 `loomex.toml`中列出 `meta = ["meta"]`时，目录本身仍应存在；空目录中的每个
  Agent可以继续由 `SKILL.md`或 `*.skill.md`加载。
- 最终安全边界始终是本地 `agent_security`与部署授权；Skill或 meta都不能自行修改该策略、
  提升自身权限或绕过已配置的拒绝规则。

匹配的 meta 文件不是第二个 Agent，而是对应 Skill 的高优先级覆盖配置；用于安全、
MCP 工具或运行边界时，只有覆盖后值生效。Loomex 本地 `agent_security` 始终是运行时
最终授权边界。`scripts/`、`references/` 和 `assets/` 保持为标准 Skill资源；除非
`loomex.toml` 或 meta 明确绑定 Loomex flow，否则不会自动执行任意脚本。

### 2.1 Agent 安全与权限

Agent权限分为三层：

1. **Prompt / Skill声明**：`SKILL.md`、`*.skill.md`和 meta中的描述性字段只能说明能力，
   不会自行授予工具、子Agent、上下文或网络权限。
2. **Agent manifest声明**：`.meta.toml`中的 `[security]`声明候选能力：

```toml
[security]
allowed_sub_agents = ["critic", "editor"]
allowed_mcp_tools = ["rag://query", "rag://fetch"]
```

3. **系统安全策略**：在系统配置中通过 `security_file`加载外部策略，或内联 `[security]`：

```toml
# system.toml
security_file = "agent_security.toml"

# 或直接内联：
[security]
default_policy = "deny"

[security.global.allow]
children = ["critic"]
tools = ["rag://query"]
```

最终可用权限按以下顺序计算：

```text
manifest声明
    ∩ 系统允许列表（存在时）
    - 系统或Agent级拒绝列表
    = 最终运行权限
```

- `default_policy = "allow"`：默认信任manifest声明，仅阻止匹配的拒绝项。
- `default_policy = "deny"`：不在允许列表中的子Agent或工具不可调用。
- 全局与Agent级拒绝规则始终生效。
- 系统允许列表可以缩小manifest声明范围，但不能扩大不存在的声明。
- Meta声明可以缩小或请求候选能力，但不能绕过系统策略。
- Skill、Prompt或模型输出不能修改运行时安全配置，也不能提升自身权限。

示例可以不提供 `security_file`；此时使用默认 `default_policy = "allow"`，
并由各Agent manifest的 `[security]`声明限制候选子Agent和工具。

### 2.2 清单文件（`.meta.toml` / `.meta.yaml` / `.meta.json`）

每个可运行的 Agent 拥有一份清单，定义其 ID 与资源绑定：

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
request = { type = "string", minLength = 1, required = true, description = "用户请求内容。" }
```

- 省略 `bindings.flow` 或 `bindings.steps` 时，按清单同文件名主干（stem）自动匹配唯一候选。
- 纯提示词 Agent（无 `flow`）会执行其唯一绑定的步骤，或执行 `bindings.entry_step` 指定的步骤。
- `[input.vars]` 与 `[output.vars]` 会自动编译为 JSON Schema Draft 2020-12（需要完整原始 Schema 或非对象输出时，也支持 `schemas.input` 与 `schemas.output`）。

### 2.3 提示词 Skill（`*.skill.md`）

在代码围栏之外、行首无缩进的 `## <step_id>` 定义一个步骤；首个 `##` 之前的文本作为该文件所有步骤的共享前言。

- **业务变量**：`$var_name`（非全大写），通过 `flow.ask(step, variables)` 传入。未传入或未声明的变量在运行时默认替换为空字符串 `""`，`.skill.md`、`meta` 与 `flow` 之间的变量不一致会在 `loomex check` 中以 `warnings` 提示。
- **系统变量**：`$AGENT_ID`、`$AGENT_VERSION`、`$SESSION_ID`、`$TRACE_ID`、`$STEP_NAME`、`$RETRY_COUNT`、`$TIMESTAMP`。
- **美元符号转义**：`$$`。

### 2.4 流程编排（`.py`）

Python 流程文件统一暴露 `async def run(flow, inputs)`：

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

`flow`（`FlowContext`）提供以下成员：

| 成员 | 说明 |
| --- | --- |
| `await flow.ask(step, variables, schema=None, *, candidates=None)` | 渲染绑定的 Markdown 步骤并调用模型适配器。 |
| `await flow.call(agent_id, inputs, schema=None)` | 调用已授权的子 Agent 并返回其 JSON 结果。 |
| `await flow.tool(uri, params)` | 调用执行引擎注册且已获授权的异步工具。 |
| `await flow.approve(payload)` | 等待系统审批回调返回布尔决定。 |
| `flow.params` | 返回清单 `[params]` 的独立副本。 |

`loomex check` 会静态解析并校验 `async def run(flow, inputs)` 的 AST，不会执行模块顶层代码。

---

## 3. 配置文件驱动的系统集成（FastAPI / 微服务）

上层应用应通过配置文件注入权限、上下文、限额和模型配置，避免在业务代码中硬编码。使用 `Loom.from_config(...)` 可直接加载 `.toml`、`.yaml` 或 `.json` 系统配置：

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

在异步微服务中嵌入（每次 `loom.run(...)` 都会创建独立的 `FlowContext`，无任何隐式全局状态）：

```python
from fastapi import FastAPI
from loomex import Loom

app = FastAPI()
loom = Loom.from_config("examples/doc_review", "system.toml", context=my_context_provider)


@app.post("/agents/{agent_id}")
async def run_agent(agent_id: str, payload: dict, user_id: str = "alice"):
    return await loom.run(agent_id, payload, principal=user_id)
```

`Loom.from_config(...)` 还支持按需传入以下运行时扩展钩子：
- `model`：自定义异步模型函数 `async def model(request) -> json_value`（覆盖 `[models.*]` 与环境变量）
- `context`：自定义上下文 provider（实现 `current(principal)`、`authorized(principal, scope)`、`resolve(principal, scope, slots, as_of)`）
- `tools`：`dict[str, async callable]`，按 URI 注册异步工具处理函数
- `approval`：`async def approve(payload) -> bool` 人工审批回调
- `trace`：`def trace(event_dict)` 结构化运行事件回调
- `depox`：可选注册适配器，实现 `async def register(agent)` / `async def unregister(agent)`
- `plugins`：可选插件列表，支持 `on_start`、`on_event`、`on_run_complete` 和 `on_shutdown`

### 3.1 插件与 OpenTelemetry 支持

插件系统提供轻量生命周期扩展，不会把第三方依赖加入 Loomex 核心包：

- `on_start()` 和 `on_shutdown()`：启动与清理
- `on_event(event)`：同步处理 `run_start`、`enter`、`return`、`run_error` 等事件
- `on_run_complete(summary)`：异步处理运行结果

安装可选 OpenTelemetry 包：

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

本地调试可使用 `exporter = "console"`。遥测 span 不会记录 Prompt 或输出，只记录 Agent ID、revision、session ID、trace ID、scope 和状态等生命周期元数据。

自定义插件可通过入口点加载：

```toml
[[plugins]]
name = "audit"
enabled = true
script = "scripts/audit_plugin.py:create"

[plugins.config]
audit_file = "audit.jsonl"
```

### 3.2 可选 Depox Agent 注册

在 `system.toml` 中启用 Depox；注册在首次 `loom.run(...)` 前按需执行，并自动去重。关闭 Loom 时可注销已注册的 Agent：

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

HTTP 注册会发送 Agent ID、描述、版本、revision、namespace、子 Agent 声明、工具声明和上下文依赖。自定义 Python 适配器可设置 `provider = "script"` 和 `script = "scripts/depox.py:create"`，入口函数返回包含可选 `register(agent)` 和 `unregister(agent)` 方法的对象。

### 3.3 调用子 Agent、工具与 MCP

1. **调用其他 Agent（`flow.call`）**：
   在父 Agent 清单中声明 `allowed_sub_agents = ["critic"]`，流程内直接调用 `await flow.call("critic", {"text": "..."})`，受 `agent_security.toml` 黑白名单与调用深度约束。
2. **调用工具（`flow.tool`）**：
   在 Agent 清单中声明 `allowed_mcp_tools = ["local/lookup"]`，并在执行引擎注册异步处理函数，流程内调用 `await flow.tool("local/lookup", {"id": "123"})`：
   ```python
   async def lookup(params: dict) -> dict:
       return {"id": params["id"], "status": "active"}

   loom = Loom.from_config(
       "examples/doc_review",
       "system.toml",
       tools={"local/lookup": lookup},
   )
   ```
3. **原生 MCP 服务、RAG 与嵌入模型配置**：
   - 在 `system.toml` 中通过 `[mcp.servers.<name>]`（`transport = "stdio" | "http"`）配置 MCP 服务后，流程内可直接调用 `await flow.tool("mcp://<server>/<tool>", params)`。
   - 在 `system.toml` 中配置 `[embedding]`（`provider = "http" | "script"`，可接 Ollama `/v1/embeddings` 或本地 ONNX `bge-m3` 脚本）与 `[retrieval]`（`provider = "sqlite_fts" | "sqlite_hybrid" | "llamaindex" | "script"`，可配 `data_dir`、`chunk_size`、`chunk_overlap`、`chunker` 实现启动时自动读取文档并语义切片入库），即可自动注册 `rag://query` 与 `rag://fetch`（支持 `detail = "reference" | "summary" | "full"` 渐进式检索）；也可在代码里向 `Loom.from_config(...)` 直接传入 `retrieval=...` 与 `observers=[...]`。
   - 使用 `loomex run --loop` 可从标准输入持续读取多条文本、`@文件路径` 或 JSON 任务循环执行。

---

## 4. 单元测试与回放

### 4.1 直接单测流程（无需启动 `Loom`）

由于 `flow` 作为显式参数传入，单测时可直接构造轻量 Fake 对象测试分支逻辑：

```python
class FakeFlow:
    async def call(self, agent_id, inputs):
        return {"called": agent_id, "inputs": inputs}

    async def ask(self, step, variables, *, candidates=None):
        return {"agent": "incident-review"}

result = await run(FakeFlow(), {"kind": "planned", "request": "upgrade"})
```

### 4.2 端到端回放测试（`mock_flow`）

使用 `loomex.testing.mock_flow` 结合真实清单、JSON Schema、上下文隔离和授权进行集成测试：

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

可通过 `loom.model.requests` 检查实际发送给模型的提示词、候选列表和裁剪后的上下文。

---

## 5. 配置模板、格式校验与 CLI

仓库根目录 [templates/](../templates/) 下提供了默认 TOML 格式的四类配置文件模板，方便直接复制参考：
- 项目配置：[loomex.toml](../templates/loomex.toml)
- Agent 清单：[agent.meta.toml](../templates/agent.meta.toml)
- 系统运行配置：[system.toml](../templates/system.toml)
- 权限黑白名单：[agent_security.toml](../templates/agent_security.toml)
- 本地 mock 上下文夹具（仅 CLI 测试用）：[mock_context.toml](../templates/mock_context.toml)

默认推荐 TOML：支持注释、无 YAML 的缩进与隐式类型转换陷阱，且 Python 3.11+ 原生内置解析；同时 `*.meta.*`、系统运行配置与权限配置也支持 YAML 和 JSON，共用完全一致的字段与 Schema。

`loomex` 使用 Python JSON Schema Draft 2020-12（`loomex/schemas.py`）对必需字段与核心配置段进行严格校验，防止遗漏或拼写错误；同时允许用户在配置顶层自由增加自定义扩展段。权限方面可在 `system.toml` 中通过 `security_file = "agent_security.toml"`（或内联 `[security]`）配置黑白名单：`default_policy = "allow"` 时白名单留空即信任 Agent 清单声明，仅拦截 `deny`；设为 `"deny"` 则切换为严格白名单模式。

- `loomex check [-p DIR] [-s SYSTEM_PATH] [-d]`：静态检查项目配置（`loomex.toml`、`*.meta.*`）、资源绑定、提示词变量、流程 AST，以及可选的系统运行配置；加 `-d`（`--details`）可同时输出变量摘要。
- `loomex vars [-p DIR] [AGENT]`：查询可用的系统变量及其说明、`schemas.input.properties` 中声明的输入变量与注释（`description`），以及各步骤在 `.skill.md` 和 `flow.ask` 中使用/传入的变量。
- `loomex run [AGENT] [-p DIR]`：
  - `-s`, `--system PATH`：系统运行配置文件（`.json`、`.toml`、`.yaml`；未传时读取 `loomex.toml` 的 `[defaults].system`）
  - `-i`, `--input JSON` / `-f`, `--input-file PATH`：任务输入 JSON 对象（未传时读取 `[defaults].input_file`）
  - `--principal ID`、`--scope ID`、`--session ID`：运行时主体与作用域参数
  - `--replay PATH`：按顺序回放模型响应的 JSON 文件
  - `-t`, `--trace`：向 `stderr` 输出结构化追踪事件
  - `--interactive`：通过终端 `stderr`/`stdin` 响应 `flow.approve(...)`
  - `--timeout SECONDS`：限制 worker 进程的最大墙钟运行时间

`LoomexError.code` 与 CLI `stderr` 返回的稳定错误码：
`invalid_project`、`invalid_input`、`invalid_output`、`unknown_agent`、`unknown_step`、`context_required`、`permission_denied`、`budget_exceeded`、`approval_unavailable`、`model_unavailable`、`model_error`、`replay_mismatch`、`flow_error`、`timeout`。
