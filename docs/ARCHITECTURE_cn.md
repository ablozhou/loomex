# loomex（织网）系统架构与工程规范

[English](ARCHITECTURE.md) · [快速开始](../README_CN.md)

**文档版本**　1.2.0
**范围**　Agent 文件契约、资源绑定、静态检查、执行引擎接口、隔离级别、数据契约、可插拔后端和代码布局。

---

## 1. 总体架构

当前 Python 版本提供清单加载器、静态检查、任务级上下文和可信流程执行引擎。下图展示请求在主系统运行时的处理路径。

```mermaid
flowchart TD
    META["Agent 清单"] --> LOAD["解析绑定并检查"]
    MD["提示词片段"] --> LOAD
    CODE["流程源码"] --> LOAD
    LOAD --> HOST["Loomex 主系统（Loom）"]
    MEM["记忆与知识（事实/偏好）"] --> CTX["上下文与授权"]
    CTX --> HOST
    HOST --> MODEL["模型适配器"]
    HOST --> CHILD["子 Agent 流程"]
    HOST --> RAG["RAG 中间层（内置混合检索 / 外部引擎）"]
    RAG --> EMB["嵌入模型（HTTP / 本地 ONNX）"]
    HOST --> IO["MCP / 本地工具 / 审批回调"]
    HOST --> OBS["运行观测与经验沉淀"]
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
draft = "agents/report.skill.md#draft"
polish = "shared/agents/style.skill.md#edit"

[context]
required = ["work_context"]
optional = ["personal_preferences"]
```

这里 `ask("polish", ...)` 选择共享文件中的 `edit` 标题及该文件的前言。父流程用 ID 调用子 Agent，执行引擎检查有效授权。部署方应从同一发布快照加载 meta、flow 和提示词。多个 Agent 需要独立升级时，可以为每个 Agent 固定发布版本，例如 Git 提交。

### 2.3 变量与 Markdown 步骤
* **步骤。** 二级标题 `## <step_id>` 到下个二级标题或文件结尾构成一步。第一个步骤之前的正文作为该文件的公共前言。
* **系统变量。** 以下大写变量由执行引擎在渲染时注入，只读。
  * `$AGENT_ID`, `$AGENT_VERSION`, `$SESSION_ID`, `$TRACE_ID`, `$STEP_NAME`, `$RETRY_COUNT`, `$TIMESTAMP`.
* **业务变量。** 通过 `ask(step_name, vars)` 的 `vars` 显式传入。检查器报告未知系统变量和可静态确定的缺失值，运行时还会检查实际传参。`$$` 表示美元符号。当前解析器识别代码围栏之外、行首无缩进的 `##` 标题。

### 2.4 上下文解析与工作空间切换

运行开始时，若未显式指定作用域，主系统调用 `context.current(principal)` 取得当前范围，接着检查 `context.authorized(principal, scope)`。`context.resolve(principal, scope, slots, as_of)` 一次性读取可达 Agent 声明的槽位。每个 Agent 只接收自身声明的部分。本地实现读按用户分组的资料，应用可提供识别生效日期的 provider。

| 输入或结果 | 契约 |
| --- | --- |
| `slots` | 来自 meta 的 `context.required` 和 `context.optional`，均默认为空，同一名称只允许出现一次。 |
| `task_scope`、`as_of` | 请求指定或当前工作空间，以及评估时间。依据现有授权和有效事实解析；查询历史范围也需要当前授权。 |
| 解析结果 | 槽位包含带来源和版本的材料或不可变引用。缺失可选槽位时略过；缺少必需槽位时，在进入该 Agent 的 flow 前返回 `context_required`。调用方可澄清并重新发起任务。 |

写入上下文时，给历史消息、摘要、检索结果和工具结果标记所有来源作用域。`LocalContext` 接受带 `slot`、非空 `scopes`、`revision` 和业务数据的条目。只有用户有权使用全部来源时，该条目才可用。`personal` 表示本人的资料。缺少标签或混合了无权访问范围的材料会被剔除。历史材料走 provider，flow 输入用于当前任务。每次派发和外部调用返回后重新检查当前工作空间授权。

每个新任务回合开始一次运行，审批回复关联原运行。离开 A 时由应用结束 A 的有效任职关系。失业期间 `work_context` 可以缺失。进入 B 后，即使沿用旧会话也按 B 解析，独立有效的个人偏好仍可使用。追踪评估时间、发布修订、作用域和上下文版本，以核对历史决定。

年龄评估使用出生日期和评估日期。组织门槛可保存在运行时固定的 `flow.params["min_age"]`。生日改变下次评估的事实，修订政策改变门槛版本。若要生日当天通知，由调度方触发一次新评估。

为保持 `loomex` 轻量、不在框架内绑定图数据库或向量库，上下文与知识资产按**类型**（`fact`、`preference`、`experience`、`memory`、`reflection`）与多级**作用域**（`session`、`task`、`agent`、`user`、`project`、`org`、`global`）区分治理，并支持可选的双向时序字段（`valid_from`、`valid_until`、`source`）。规划中的**渐进式检索（Progressive Retrieval）**允许 provider 先返回紧凑的 `reference` 或 `summary` 摘要，流程或模型按需再通过引用展开 `evidence` / `full` 原文，有效控制上下文窗口和 Token 消耗。

---

## 3. 执行引擎接口与运行机制

执行引擎接口定义各语言共用的编排语义，当前实现提供 Python 版本。

### 3.1 四个引擎原语与只读参数

| 接口 | 调用语义 | 引擎校验 |
| :--- | :--- | :--- |
| `flow.ask(step, variables, schema=None, *, candidates=None)` | 渲染绑定步骤，连同有效上下文调用异步模型适配器。 | 按 Draft 2020-12 JSON Schema 验证回复；路由模式自带结果 schema。 |
| `flow.call(agent_id, inputs, schema=None)` | 执行子任务，将结果返回父流程。 | 检查声明与部署授权、输入输出 schema、调用深度。 |
| `flow.tool(uri, params)` | 执行按 URI 注册的异步处理函数。 | 需要清单声明、系统授权和已注册的 handler。 |
| `flow.approve(payload)` | 等待审批回调，或通过 CLI `--interactive` 确认。 | 必须返回布尔值。未配置回调时报 `approval_unavailable`。 |
| `flow.params` | 读取已加载发布版本的参数。 | 每次返回独立副本。 |

Python 入口为 `async def run(flow, inputs)`，由主系统为每次运行显式传入独立的 `FlowContext`，无隐式全局状态。输入必须是 JSON 对象，输出可为任意 JSON 值。可通过 `schemas.input` 和 `schemas.output` 声明契约。按描述路由时，各候选在 `agent.description` 声明专长。主系统取本次候选、`security.allowed_sub_agents` 和部署授权的交集。模型仅看到有效描述，返回值必须是 `{"agent":"合法ID"}` 或 `{"question":"非空白问题"}` 之一。交集为空报 `permission_denied`。只有执行 `flow.call` 才会启动子任务。

系统配置的 `max_calls` 默认 100，`max_call_depth` 默认 12，根深度为 0。四个原语每执行一次消耗一个共享预算单位。CLI 的 `--timeout SECONDS` 可终止执行纯计算的 worker；嵌入式执行复用主系统事件循环。稳定错误码包括 `invalid_project`、`invalid_input`、`invalid_output`、`unknown_agent`、`unknown_step`、`context_required`、`permission_denied`、`budget_exceeded`、`approval_unavailable`、`model_unavailable`、`model_error`、`replay_mismatch`、`flow_error` 和 `timeout`。

### 3.2 多语言执行器传输方案（规划）
* **进程内协程（Lua / QuickJS，Tier 0）。**
  * 将语言运行时嵌入主执行引擎，例如 Go 的 `gopher-lua` 或 Python 的 `lupa`。
  * 加载前移除 `os`、`io`、`package.loadlib` 等系统库。
  * 调用四个原语时由协程交回控制权，主系统完成异步 I/O 后恢复执行，以低内存和低启动开销为目标。
* **进程外 JSON-RPC worker（Python / TypeScript，Tier 1 和 Tier 2）。**
  * 主系统启动隔离的执行进程或连接容器，通过标准输入输出或 Unix 域套接字传输双向 JSON-RPC 2.0。
  * 用户 Agent SDK 可使用 Python `contextvars` 或 JS `AsyncLocalStorage` 关联任务上下文，保留直接导入引擎原语的编写方式。

---

## 4. 数据契约

### 4.1 Agent 清单和系统配置

第 2.2 节给出了完整的绑定示例。本地加载器支持 `agent`、`bindings`、`params`、`schemas`、`context`、`security` 六个顶级映射，未知字段报错。三种格式必须能解码为键唯一、兼容 JSON 的数据。`agent.id` 必填，`version` 默认 `"0"`，描述默认为空。重新加载项目才会采用新发布的定义。修订摘要包含规范化清单、已选提示词文本和 flow 源码。

本地 CLI 从可信系统配置文件读取安全策略和用户上下文；嵌入应用直接提供这些对象。Agent 任务输入不能赋予部署权限。参见[示例系统配置](../examples/doc_review/mock_data/system.json)。

### 4.2 主系统与用户 Agent 的 RPC 信封（规划）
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

### 4.3 本地诊断

`loomex check --project DIR` 解析并编译 flow，不执行模块顶层代码。直接以字面量调用 `ask`、`call`、`tool` 时进行静态检查；动态目标和别名在运行时校验。歧义诊断列出候选路径。CLI 将错误写入标准错误并返回非零退出码。

```json
{"error":"invalid_project","message":"review.py:8: unknown or undeclared ask target 'asses'"}
```

---

## 5. 隔离等级与部署权限

### 5.1 Agent 安全与权限

权限计算分为候选声明与部署策略两层：

```text
meta候选声明
    ∩ 系统允许列表（存在时）
    - 全局和Agent级拒绝列表
    = 最终运行权限
```

`meta/*.meta.*`中的 `[security]`声明Agent希望使用的子Agent和工具，属于候选能力，
不会授予实际权限。系统配置中的 `[security]`或 `security_file`定义部署策略：
`default_policy = "allow"`信任候选声明并应用拒绝规则，`default_policy = "deny"`
要求候选能力同时出现在允许列表中。

系统配置不能被 Prompt、Skill或模型输出修改；meta也不能绕过系统拒绝规则或扩大
manifest之外的能力。最终工具、子Agent和上下文授权使用本地安全策略和部署授权，
并受作用域、预算、审批和隔离机制约束。

资源根目录控制发现范围。写权限由部署身份、挂载和文件系统控制，并覆盖编辑器可用的 shell 或仓库工具。AI 草稿与进化候选放在已发布资源根目录之外，运行时只读已选版本。技能与提示词的演进遵循类 CI/CD 门控流程（`Capture → Reflect → Abstract → Evaluate → Approve → Publish`）：由授权发布者使用 `mock_flow` 回归评测候选版本后，再审批晋级；Agent 不能自行修改 `agent_security` 权限策略或线上正式清单。有效工具和子 Agent 权限由 `agent_security`（`default_policy` + `allow`/`deny`）与清单声明的交集控制。

当前 Python 执行器使用主系统进程权限执行可信代码。可选超时限制 worker 的生命周期。以下隔离配置属于后续设计。

| 级别 | 目标运行时 | 隔离边界 | 网络与文件系统策略 |
| :--- | :--- | :--- | :--- |
| Tier 0（进程内） | Lua、QuickJS | 独立 VM，移除 OS、IO、FFI 库。 | I/O 只经执行引擎接口。 |
| Tier 1（OS / Wasm） | Python、TypeScript | 清理凭据和环境变量，使用进程沙箱或 Wasmtime。 | 限定可读写路径，网络出站默认拒绝。 |
| Tier 2（强隔离） | 不可信第三方包 | 只读临时容器或 Kata、Firecracker、Airlok 等 MicroVM。 | 隔离网络，引擎与工具请求使用限定作用域的代理令牌。 |

---

## 6. 后端接口与生态集成

本地版支持异步模型、工具、审批回调及上下文 provider。下图及接口是面向未来分布式执行与隔离后端的设计。

```mermaid
flowchart TD
    HOST["执行引擎接口"] --> EXEC["执行后端"]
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

class KnowledgeProviderSPI(Protocol):
    def current(self, principal: str) -> str | None: ...
    def authorized(self, principal: str, scope: str | None) -> bool: ...
    def resolve(self, principal: str, scope: str | None, slots: set[str], as_of: str, *, detail: str = "summary") -> dict: ...
    async def expand(self, content_ref: str) -> Any: ...

class EmbeddingProviderSPI(Protocol):
    model_id: str
    async def embed(self, texts: list[str]) -> list[list[float]]: ...

class RetrievalProviderSPI(Protocol):
    """可插拔 RAG 适配器，对接主流 RAG 引擎（LlamaIndex、RAGFlow、Haystack 及向量/BM25 检索引擎）。"""
    async def query(self, namespace: str, query_text: str, *, filters: dict | None = None,
                    top_k: int = 10, detail: str = "summary") -> list[dict]: ...
    async def fetch(self, content_ref: str) -> Any: ...

class RunObserverSPI(Protocol):
    """运行结束事件钩子，向外部记忆/经验/进化系统异步输出结构化运行轨迹。"""
    async def on_run_complete(self, summary: dict) -> None: ...

class AgentDiscoverySPI(Protocol):
    """可选的动态能力发现接口（如 AGNTCY/OASF），候选结果仍受本地 agent_security 交集约束。"""
    async def discover(self, capability_tags: list[str]) -> dict[str, str]: ...
```

### 6.2 生态集成与映射
* **octpex 集成。**
  * 将 meta 编译为 `ArmManifest`，映射能力标签、模型等级及升级边界。
  * 用 `NervousEnvelope` 和 NATS 总线派发 `call`，大负载通过 `sub://` 引用共享。
  * `tool` 可对接 Dynamic MCP Box，并接入 Octo-Brain 提供的工具。
* **Airlok 集成。**
  * 计划将 Tier 2 脚本和高权限工具交给 Airlok，支持逐跳令牌收缩、AST 检查和 MicroVM 隔离。
* **RAG 与知识引擎（内置 SQLite 混合检索 + LlamaIndex、RAGFlow、Graphiti）。**
  * **RAG 中间抽象层**：通过 `EmbeddingProviderSPI`（支持 `http` `/v1/embeddings` 或 `script` 本地 ONNX `bge-small-zh-v1.5` / `bge-m3`）、`semantic_chunk` / `ingest_directory`（按 `data_dir` 自动读取文档、语义切片并入库）与 `RetrievalProviderSPI` 将流程代码与底层检索技术解耦。只需修改 `system.toml` / `system.json` 配置，即可在零依赖内置 `SQLiteRetrievalProvider`（`sqlite_fts` / `sqlite_hybrid`，支持 FTS5 + 向量余弦 + RRF 混合检索）与外部 RAG 框架（**LlamaIndex**、**RAGFlow**、**LangChain**、**Haystack** 等）之间切换，统一暴露 `rag://query` 与 `rag://fetch` 工具并支持 `detail`（`reference` / `summary` / `full`）渐进式检索。
  * 通过 `KnowledgeProviderSPI` 与 `RunObserverSPI` 解耦底层存储，使时序知识图谱（**Graphiti**）、SQLite/KV 或独立多模态知识引擎负责事实、偏好与运行后经验提取，而不增加 Loomex 核心复杂度。
* **能力发现（AGNTCY / OASF）。**
  * 通过 `AgentDiscoverySPI` 按能力标签动态发现专家描述，同时始终以本地 `agent_security` 策略作为最终授权边界。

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
| `meta/*.meta.*` | Loomex Agent执行绑定、安全声明、上下文、参数和 JSON Schema。 |
| `flows/*.py` | 确定性 Agent编排及 `flow.ask` / `flow.call` / `flow.tool` 调用。 |
| `agents/*.skill.md` | Loomex原生的命名提示词模板，可包含 metadata 和变量。 |
| `agents/<agent-id>/SKILL.md` | 子 Agent或命名 Agent的 Skill元数据和指令。 |
| `agents/<agent-id>/loomex.toml` | 标准 Skill到 Loomex的可选执行默认配置。 |
| `agents/<agent-id>/{scripts,references,assets}/` | 可选 Skill资源；不会隐式执行脚本。 |

Skill metadata仅用于描述，不授予能力或授权。工具、子 Agent、上下文、网络、模型和
脚本声明只有在同名 meta清单及本地 `agent_security`策略中明确配置后才生效。
匹配的 meta配置是运行时权威；缺失字段最多只能读取 Skill metadata作为默认值或发现提示。
Prompt或 Skill文件不能自行提升权限。

Skill演进可修改指令和描述性 metadata，但不能成为执行策略机制。已发布的 meta清单、
系统安全策略和部署授权是确定性控制面，只有经过授权运维审批后才能变更并生效。

`meta/`目录可以为空或不包含清单文件，但若在 `loomex.toml`中被列出，目录本身应存在。
meta是运行身份、绑定和安全覆盖层，不是更高特权入口；meta也不能绕过本地
`agent_security`或部署授权。

### 7.2 实施里程碑
* **1. Python 本地核心。** 清单和提示词解析、上下文选择与组装、静态检查、SDK、回放测试和评审示例。
* **2. 多语言与沙箱。** 计划实现 Lua Tier 0、TS/JS JSON-RPC worker、定时调度和 Tier 1 进程隔离。
* **3. 分布式与高隔离。** 计划提供 octpex、Temporal、Tier 2 Airlok 适配和 `loomex pack`。
