# loomex（织网）系统架构与工程规范

[English](ARCHITECTURE.md) · [快速开始](../README_cn.md)

**文档版本**　1.2.0
**范围**　Agent 文件契约、资源绑定、静态检查、宿主接口、隔离级别、数据契约、可插拔后端和代码布局。

---

## 1. 总体架构

当前 Python 版本提供清单加载器、静态检查、任务级宿主上下文和可信流程执行器。下图展示请求在本地运行时的处理路径。

```mermaid
flowchart TD
    META["Agent 清单"] --> LOAD["解析绑定并检查"]
    MD["提示词步骤"] --> LOAD
    CODE["流程源码"] --> LOAD
    LOAD --> HOST["Python 本地宿主"]
    CTX["上下文与授权"] --> HOST
    HOST --> MODEL["模型适配器"]
    HOST --> CHILD["子 Agent 流程"]
    HOST --> IO["工具或审批回调"]
```

---

## 2. 文件规范与绑定协议

### 2.1 项目目录与清单发现

每个可运行 Agent 在一份 meta 中声明 `agent.id`，由这份清单决定绑定关系。Markdown 提供标题和正文。迁移旧版时，将开头围栏中的 `# bind` 或 `"$bind": true` 引用移入 meta，再删去旧绑定块；检查器遇到旧块会报错。

可选的 `loomex.toml` 指定根目录。路径相对于该文件解析。未提供时，三类资源都从选中的项目目录发现，小项目可将三件套放在同一目录。

```toml
[paths]
meta = ["meta"]
flows = ["flows", "shared/flows"]
agents = ["agents", "shared/agents"]
```

1. 在 Agent 根目录查找已发布的 `*.meta.toml`、`*.meta.yaml` 和 `*.meta.json`，按 ID 建索引。同 ID 或同一目录下同名多格式会报错。三种格式共用字段和默认值。
2. 显式文件按项目根目录解析。解析符号链接后，flow 必须在 flow 根目录内，提示词必须在 prompt 根目录内。文件缺失、类型不符或标题不存在会报错，指向同一规范路径的引用只计一次。
3. 省略绑定时，在对应根目录及子目录中查找与 meta 同名的候选。恰有一个时使用，多个时列出路径。隐式提示词文件将所有 `##` 标题暴露为逻辑步骤。显式 `bindings.steps` 是完整映射，空映射表示无提示词。目录顺序不参与消歧。
4. 只有 flow 的 Agent 可调用 `call`、`tool`、`approve`。只有提示词时，执行唯一绑定的步骤；多个步骤用 `bindings.entry_step` 指定。两者皆无则校验失败。

### 2.2 可复用资源绑定

下例是一份周报 Agent 的完整清单。逻辑步骤名在本 Agent 内有效。其他清单可复用同一 flow 并为 `draft` 选择不同的提示词，或者让同一提示词服务于不同流程。

```toml
[agent]
id = "weekly-report"
version = "1.0.0"

[bindings]
flow = "flows/report.py"

[bindings.steps]
draft = "agents/report.agent.md#draft"
polish = "shared/agents/style.agent.md#edit"

[context]
required = ["work_context"]
optional = ["personal_preferences"]
```

这里 `ask("polish", ...)` 选择共享文件中的 `edit` 标题及该文件的前言。父流程用 ID 调用子 Agent，宿主检查有效授权。部署方应从同一发布快照加载 meta、flow 和提示词。多个 Agent 需要独立升级时，可以为每个 Agent 固定发布版本，例如 Git 提交。

### 2.3 变量与 Markdown 步骤
* **步骤。** 二级标题 `## <step_id>` 到下个二级标题或文件结尾构成一步。第一个步骤之前的正文作为该文件的公共前言。
* **系统变量。** 以下大写变量由宿主在渲染时注入，只读。
  * `$AGENT_ID`, `$AGENT_VERSION`, `$SESSION_ID`, `$TRACE_ID`, `$STEP_NAME`, `$RETRY_COUNT`, `$TIMESTAMP`.
* **业务变量。** 通过 `ask(step_name, vars)` 的 `vars` 显式传入。检查器报告未知系统变量和可静态确定的缺失值，运行时还会检查实际传参。`$$` 表示美元符号。当前解析器识别代码围栏之外、行首无缩进的 `##` 标题。

### 2.4 上下文解析与工作空间切换

运行开始时，若未显式指定作用域，宿主调用 `context.current(principal)` 取得当前范围，接着检查 `context.authorized(principal, scope)`。`context.resolve(principal, scope, slots, as_of)` 一次性读取可达 Agent 声明的槽位。每个 Agent 只接收自身声明的部分。本地实现读按用户分组的资料，应用可提供识别生效日期的 provider。

| 输入或结果 | 契约 |
| --- | --- |
| `slots` | 来自 meta 的 `context.required` 和 `context.optional`，均默认为空，同一名称只允许出现一次。 |
| `task_scope`、`as_of` | 请求指定或当前工作空间，以及评估时间。依据现有授权和有效事实解析；查询历史范围也需要当前授权。 |
| 解析结果 | 槽位包含带来源和版本的材料或不可变引用。缺失可选槽位时略过；缺少必需槽位时，在进入该 Agent 的 flow 前返回 `context_required`。调用方可澄清并重新发起任务。 |

写入上下文时，给历史消息、摘要、检索结果和工具结果标记所有来源作用域。`LocalContext` 接受带 `slot`、非空 `scopes`、`revision` 和业务数据的条目。只有用户有权使用全部来源时，该条目才可用。`personal` 表示本人的资料。缺少标签或混合了无权访问范围的材料会被剔除。历史材料走 provider，flow 输入用于当前任务。每次派发和外部调用返回后重新检查当前工作空间授权。

每个新任务回合开始一次运行，审批回复关联原运行。离开 A 时由应用结束 A 的有效任职关系。失业期间 `work_context` 可以缺失。进入 B 后，即使沿用旧会话也按 B 解析，独立有效的个人偏好仍可使用。追踪评估时间、发布修订、作用域和上下文版本，以核对历史决定。

年龄评估使用出生日期和评估日期。组织门槛可保存在运行时固定的 `flow.params["min_age"]`。生日改变下次评估的事实，修订政策改变门槛版本。若要生日当天通知，由调度方触发一次新评估。

---

## 3. 宿主接口与执行机制

宿主接口定义各语言共用的编排语义，当前实现提供 Python 版本。

### 3.1 四个宿主调用与只读参数

| 接口 | 调用语义 | 宿主校验 |
| :--- | :--- | :--- |
| `flow.ask(step, variables, schema=None, *, candidates=None)` | 渲染绑定步骤，连同有效上下文调用异步模型适配器。 | 按 Draft 2020-12 JSON Schema 验证回复；路由模式自带结果 schema。 |
| `flow.call(agent_id, inputs, schema=None)` | 执行子任务，将结果返回父流程。 | 检查声明与部署授权、输入输出 schema、调用深度。 |
| `flow.tool(uri, params)` | 执行按 URI 注册的异步处理函数。 | 需要清单声明、宿主授权和已注册的 handler。 |
| `flow.approve(payload)` | 等待审批回调，或通过 CLI `--interactive` 确认。 | 必须返回布尔值。未配置回调时报 `approval_unavailable`。 |
| `flow.params` | 读取已加载发布版本的参数。 | 每次返回独立副本。 |

Python 入口为 `async def run(flow, inputs)`，由宿主为每次运行显式传入独立的 `FlowContext`，无隐式全局状态。输入必须是 JSON 对象，输出可为任意 JSON 值。可通过 `schemas.input` 和 `schemas.output` 声明契约。按描述路由时，各候选在 `agent.description` 声明专长。宿主取本次候选、`security.allowed_sub_agents` 和部署授权的交集。模型仅看到有效描述，返回值必须是 `{"agent":"合法ID"}` 或 `{"question":"非空白问题"}` 之一。交集为空报 `permission_denied`。只有执行 `flow.call` 才会启动子任务。

宿主的 `max_host_calls` 默认 100，`max_call_depth` 默认 12，根深度为 0。四个动词每执行一次消耗一个共享预算单位。CLI 的 `--timeout SECONDS` 可终止执行纯计算的 worker；嵌入式执行使用宿主事件循环。稳定错误码包括 `invalid_project`、`invalid_input`、`invalid_output`、`unknown_agent`、`unknown_step`、`context_required`、`permission_denied`、`budget_exceeded`、`approval_unavailable`、`model_unavailable`、`model_error`、`replay_mismatch`、`flow_error` 和 `timeout`。

### 3.2 多语言执行器传输方案（规划）
* **进程内协程（Lua / QuickJS，Tier 0）。**
  * 将运行时嵌入宿主，例如 Go 的 `gopher-lua` 或 Python 的 `lupa`。
  * 加载前移除 `os`、`io`、`package.loadlib` 等系统库。
  * 调用四个动词时由协程交回控制权，宿主完成异步 I/O 后恢复执行，以低内存和低启动开销为目标。
* **进程外 JSON-RPC worker（Python / TypeScript，Tier 1 和 Tier 2）。**
  * 宿主启动隔离的执行进程或连接容器，通过标准输入输出或 Unix 域套接字传输双向 JSON-RPC 2.0。
  * SDK 可使用 Python `contextvars` 或 JS `AsyncLocalStorage` 关联任务上下文，保留直接导入宿主动词的编写方式。

---

## 4. 数据契约

### 4.1 Agent 清单和宿主配置

第 2.2 节给出了完整的绑定示例。本地加载器支持 `agent`、`bindings`、`params`、`schemas`、`context`、`security` 六个顶级映射，未知字段报错。三种格式必须能解码为键唯一、兼容 JSON 的数据。`agent.id` 必填，`version` 默认 `"0"`，描述默认为空。重新加载项目才会采用新发布的定义。修订摘要包含规范化清单、已选提示词文本和 flow 源码。

本地 CLI 从可信系统配置文件读取安全策略和用户上下文；嵌入应用直接提供这些对象。Agent 任务输入不能赋予部署权限。参见[示例系统配置](../examples/doc_review/mock_data/system.json)。

### 4.2 宿主与 worker 的 RPC 信封（规划）
```json
{
  "jsonrpc": "2.0",
  "id": "rpc-7731",
  "method": "host.call",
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

### 4.3 本地诊断

`loomex check --project DIR` 解析并编译 flow，不执行模块顶层代码。直接以字面量调用 `ask`、`call`、`tool` 时进行静态检查；动态目标和别名在运行时校验。歧义诊断列出候选路径。CLI 将错误写入标准错误并返回非零退出码。

```json
{"error":"invalid_project","message":"review.py:8: unknown or undeclared ask target 'asses'"}
```

---

## 5. 隔离等级与部署权限

资源根目录控制发现范围。写权限由部署身份、挂载和文件系统控制，并覆盖编辑器可用的 shell 或仓库工具。AI 草稿放在已发布资源根目录之外，运行时只读已选版本。由授权发布者按消费 Agent 的用例评测和晋级。有效工具和子 Agent 权限均取清单声明与部署授权的交集。

当前 Python 执行器使用宿主进程权限执行可信代码。可选超时限制 worker 的生命周期。以下隔离配置属于后续设计。

| 级别 | 目标运行时 | 隔离边界 | 网络与文件系统策略 |
| :--- | :--- | :--- | :--- |
| Tier 0（进程内） | Lua、QuickJS | 独立 VM，移除 OS、IO、FFI 库。 | I/O 只经宿主接口。 |
| Tier 1（OS / Wasm） | Python、TypeScript | 清理凭据和环境变量，使用进程沙箱或 Wasmtime。 | 限定可读写路径，网络出站默认拒绝。 |
| Tier 2（强隔离） | 不可信第三方包 | 只读临时容器或 Kata、Firecracker、AbloEx 等 MicroVM。 | 隔离网络，宿主与工具请求使用限定作用域的代理令牌。 |

---

## 6. 后端接口与生态集成

本地版支持异步模型、工具、审批回调及上下文 provider。下图及接口是面向未来分布式执行与隔离后端的设计。

```mermaid
flowchart TD
    HOST["宿主接口"] --> EXEC["执行后端"]
    HOST --> RUN["语言执行器"]
    RUN --> ISO["隔离提供方"]
    EXEC --> LOCAL["本地异步运行时"]
    EXEC --> DIST["拟议分布式适配器"]
    ISO --> OS["OS 或 Wasm"]
    ISO --> VM["容器或 MicroVM"]
```

### 6.1 核心 SPI 签名（Python / TypeScript / Go 参考）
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
```

### 6.2 octpex 与 AbloEx 的拟议映射
* **octpex 集成。**
  * 将 meta 编译为 `ArmManifest`，映射能力标签、模型等级及升级边界。
  * 用 `NervousEnvelope` 和 NATS 总线派发 `call`，大负载通过 `sub://` 引用共享。
  * `tool` 可对接 Dynamic MCP Box，并接入 Octo-Brain 提供的工具。
* **AbloEx 集成。**
  * 计划将 Tier 2 脚本和高权限工具交给 AbloEx，支持逐跳令牌收缩、AST 检查和 MicroVM 隔离。

---

## 7. 代码布局与路线图

### 7.1 已实现的代码布局

| 路径 | 职责 |
| --- | --- |
| `loomex/loader.py`、`loomex/schemas.py` | 清单规范化、JSON Schema 校验、资源绑定、Markdown 步骤和 Python AST 检查。 |
| `loomex/runtime.py` | 上下文 provider、任务级 `FlowContext`、黑白名单权限和预算。 |
| `loomex/models.py`、`loomex/testing.py` | 模型适配、多模型回退、顺序回放和实际请求记录。 |
| `loomex/cli.py`、`loomex/errors.py` | `check`（含 `--details`）、`vars`、`run`、JSON 诊断、错误码和可选的 worker 超时。 |
| `templates/`、`examples/`、`tests/` | 可直接复制的配置模板、可运行示例（`summarize`、`doc_review`）及回归测试。 |

### 7.2 实施里程碑
* **1. Python 本地核心。** 清单和提示词解析、上下文选择与组装、静态检查、SDK、回放测试和评审示例。
* **2. 多语言与沙箱。** 计划实现 Lua Tier 0、TS/JS JSON-RPC worker、定时调度和 Tier 1 进程隔离。
* **3. 分布式与高隔离。** 计划提供 octpex、Temporal、Tier 2 AbloEx 适配和 `loomex pack`。
