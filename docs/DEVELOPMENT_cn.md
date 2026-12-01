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

### 多 Agent 协作的目录组织建议

由于 `paths.meta`、`paths.flows` 和 `paths.agents` 均支持**多目录列表**且递归发现，框架不强制单一目录树，可根据团队和项目规模选择：

1. **小型项目（按职责分层，即 `examples/doc_review/` 方式）**：
   顶层分 `meta/`、`flows/`、`agents/`（`agents/skills/` 放具体 skill）。适合 2～5 个紧密协作的 Agent，运维、开发、业务人员按目录天然隔离。
2. **中大型多域协作项目（按业务域聚合 + 内部三层分离）**：
   每个协作域各自维护 `meta/`、`flows/`、`agents/`，跨领域复用放 `shared/`，并在 `loomex.toml` 中把各域目录加入对应列表：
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
   这样既能在一个业务域目录下看清协作全貌，又保留了配置、流程和能力的物理分离。
3. **微型单 Agent / 插件包（同目录平铺）**：
   省略 `loomex.toml`，将 `foo.meta.toml`、`foo.py`、`foo.agent.md` 放在同一目录即可按同文件名自动绑定。

### 2.1 清单文件（`.meta.toml` / `.meta.yaml` / `.meta.json`）

每个可运行的 Agent 拥有一份清单，定义其 ID 与资源绑定：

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
request = { type = "string", minLength = 1, required = true, description = "用户请求内容。" }
```

- 省略 `bindings.flow` 或 `bindings.steps` 时，按清单同文件名主干（stem）自动匹配唯一候选。
- 纯提示词 Agent（无 `flow`）会执行其唯一绑定的步骤，或执行 `bindings.entry_step` 指定的步骤。
- `[input.vars]` 与 `[output.vars]` 会自动编译为 JSON Schema Draft 2020-12（需要完整原始 Schema 或非对象输出时，也支持 `schemas.input` 与 `schemas.output`）。

### 2.2 提示词文件（`.agent.md`）

在代码围栏之外、行首无缩进的 `## <step_id>` 定义一个步骤；首个 `##` 之前的文本作为该文件所有步骤的共享前言。

- **业务变量**：`$var_name`（非全大写），通过 `flow.ask(step, variables)` 传入。未传入或未声明的变量在运行时默认替换为空字符串 `""`，`.agent.md`、`meta` 与 `flow` 之间的变量不一致会在 `loomex check` 中以 `warnings` 提示。
- **系统变量**：`$AGENT_ID`、`$AGENT_VERSION`、`$SESSION_ID`、`$TRACE_ID`、`$STEP_NAME`、`$RETRY_COUNT`、`$TIMESTAMP`。
- **美元符号转义**：`$$`。

### 2.3 流程编排（`.py`）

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

上层应用应通过配置文件注入权限、上下文、限额和模型配置，避免在业务代码中硬编码。使用 `Runtime.from_config(...)` 可直接加载 `.toml`、`.yaml` 或 `.json` 系统配置：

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

在异步微服务中嵌入（每次 `runtime.run(...)` 都会创建独立的 `FlowContext`，无任何隐式全局状态）：

```python
from fastapi import FastAPI
from loomex import Runtime

app = FastAPI()
runtime = Runtime.from_config("examples/doc_review", "system.toml", context=my_context_provider)


@app.post("/agents/{agent_id}")
async def run_agent(agent_id: str, payload: dict, user_id: str = "alice"):
    return await runtime.run(agent_id, payload, principal=user_id)
```

`Runtime.from_config(...)` 还支持按需传入以下运行时扩展钩子：
- `model`：自定义异步模型函数 `async def model(request) -> json_value`（覆盖 `[models.*]` 与环境变量）
- `context`：自定义上下文 provider（实现 `current(principal)`、`authorized(principal, scope)`、`resolve(principal, scope, slots, as_of)`）
- `tools`：`dict[str, async callable]`，按 URI 注册异步工具处理函数
- `approval`：`async def approve(payload) -> bool` 人工审批回调
- `trace`：`def trace(event_dict)` 结构化运行事件回调

### 3.1 调用子 Agent、工具与 MCP

1. **调用其他 Agent（`flow.call`）**：
   在父 Agent 清单中声明 `allowed_sub_agents = ["critic"]`，流程内直接调用 `await flow.call("critic", {"text": "..."})`，受 `agent_security.toml` 黑白名单与调用深度约束。
2. **调用工具（`flow.tool`）**：
   在 Agent 清单中声明 `allowed_mcp_tools = ["local/lookup"]`，并在执行引擎注册异步处理函数，流程内调用 `await flow.tool("local/lookup", {"id": "123"})`：
   ```python
   async def lookup(params: dict) -> dict:
       return {"id": params["id"], "status": "active"}

   runtime = Runtime.from_config(
       "examples/doc_review",
       "system.toml",
       tools={"local/lookup": lookup},
   )
   ```
3. **原生 MCP 服务、RAG 与嵌入模型配置**：
   - 在 `system.toml` 中通过 `[mcp.servers.<name>]`（`transport = "stdio" | "http"`）配置 MCP 服务后，流程内可直接调用 `await flow.tool("mcp://<server>/<tool>", params)`。
   - 在 `system.toml` 中配置 `[embedding]`（`provider = "http" | "script"`，可接 Ollama `/v1/embeddings` 或本地 ONNX `bge-m3` 脚本）与 `[retrieval]`（`provider = "sqlite_fts" | "sqlite_hybrid" | "llamaindex" | "script"`，可配 `data_dir`、`chunk_size`、`chunk_overlap`、`chunker` 实现启动时自动读取文档并语义切片入库），即可自动注册 `rag://query` 与 `rag://fetch`（支持 `detail = "reference" | "summary" | "full"` 渐进式检索）；也可在代码里向 `Runtime.from_config(...)` 直接传入 `retrieval=...` 与 `observers=[...]`。
   - 使用 `loomex run --loop` 可从标准输入持续读取多条文本、`@文件路径` 或 JSON 任务循环执行。

---

## 4. 单元测试与回放

### 4.1 直接单测流程（无需启动 `Runtime`）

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

可通过 `rt.model.requests` 检查实际发送给模型的提示词、候选列表和裁剪后的上下文。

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
- `loomex vars [-p DIR] [AGENT]`：查询可用的系统变量及其说明、`schemas.input.properties` 中声明的输入变量与注释（`description`），以及各步骤在 `.agent.md` 和 `flow.ask` 中使用/传入的变量。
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
