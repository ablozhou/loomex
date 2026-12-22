<p align="center">
  <img src="docs/imgs/logo-text.png" alt="loomex" width="240">
</p>

<p align="center">
  <strong>全功能极简多 Agent 框架</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg" alt="Python 3.11+">
  <a href="README.md"><img src="https://img.shields.io/badge/Language-English-blue.svg" alt="English Readme"></a>
  <a href="docs/PRD_CN.md"><img src="https://img.shields.io/badge/PRD-产品需求-brightgreen.svg" alt="PRD"></a>
  <a href="docs/ARCHITECTURE_CN.md"><img src="https://img.shields.io/badge/Architecture-架构设计-orange.svg" alt="Architecture"></a>
  <a href="docs/DEVELOPMENT_CN.md"><img src="https://img.shields.io/badge/Developer-开发文档-purple.svg" alt="Developer Guide"></a>
</p>

loomex 是一个极简的多 Agent 编排框架。不同于 ADK、LangGraph、CrewAI、MAF、Temporal 等重型框架，它用简单的原生代码即可编排复杂流程，并实现清晰的职责分离：**工程师**用 Python / TypeScript / JavaScript / Lua 编写流程编排，**运维**通过 TOML / YAML / JSON（`meta`）配置资源与权限，**提示词运营**用 `*.skill.md`维护技能提示词。

### 核心创新

- **原生控制流编排：**顺序执行、并行任务、有界循环、条件分支、重试与子 Agent调用
  可直接用 Python、TypeScript、JavaScript 或 Lua表达。相较框架内置的 SequentialAgent、
  ParallelAgent、LoopAgent等专用类型，脚本语言更适合实现复杂编排和业务状态逻辑。
- **可扩展的 Skill体系：**标准 Skill发现 metadata可以与 `*.skill.md`提示模板、
  YAML metadata、`$变量`占位符、命名步骤、JSON输出契约和 Agent执行绑定组合使用。
- **分权安全与企业治理：**提示词、Skill、运行清单、系统策略和部署授权相互分离，
  支持企业环境中的多人分权维护，且不会让提示词或 Skill演进自动获得未声明权限。

Skill可以作为 Agent生命周期的一部分被维护和演进，但不能自主管理执行绑定或权限。
`meta/*.meta.*`、`agent_security`和系统部署策略必须保持为确定性的运维配置。

Loomex 也可发现根级 `agents/<agent-name>.skill.md`提示模板以及
`agents/<agent-id>/SKILL.md`中的子 Agent Skill。同名
`.meta.toml`负责 Loomex特有的执行绑定、安全、上下文和 JSON Schema 配置；
`*.skill.md`用于 Loomex原生的可变量提示词模板，可包含 YAML metadata 和 `$变量`占位符。

`SKILL.md`或 `*.skill.md`中的 metadata只用于发现和人工查看，不授予工具、
子 Agent、上下文、网络或执行权限。只有同名 `meta/*.meta.*`或本地
`agent_security`中明确配置的权限才生效，防止 Agent通过提示词内容越权。

### 目录分权

| 路径 | 职责 |
| :--- | :--- |
| `meta/` | 运行身份、流程绑定、上下文、JSON Schema 和安全声明。覆盖 Skill中的描述性 metadata，是执行配置的权威来源。 |
| `agents/` | 提示词模板和可复用 Agent Skill。`*.skill.md`支持 Loomex变量和命名步骤；子 Agent的 `SKILL.md`可使用标准或 Loomex扩展格式。 |
| `flows/` | 用原生代码实现确定性编排。 |
| `mock_data/` | 回放回复、请求、上下文夹具和示例文档。 |
| `system.toml`、`system.yaml` 或 `system.json` | 部署配置，包括模型、MCP、RAG、限额、Depox、遥测和插件。 |

目录分权是刻意设计的：

- `meta/`由运维维护，决定 Agent允许执行的身份、绑定和范围。
- Agent Skill文件由提示词作者维护，负责指令和发现 metadata。
- `flows/`由工程师维护，负责确定性控制流。
- Skill metadata只用于描述，不会自行授予工具或权限。
- 子 Agent和工具的最终授权来自同名 meta、本地 `agent_security`和部署策略。

#### 安全简述

meta中的 `[security]`声明候选子Agent和工具能力；系统 `security`或
`security_file`是部署级边界。最终权限为：

```text
manifest声明 ∩ 系统允许列表 - 系统/Agent拒绝规则
```

示例可以不配置 `security_file`；此时使用 `default_policy = "allow"`，
但manifest声明仍受拒绝规则约束。

对于仅需单步模型调用的专家 Agent，只需一份 meta 配置和一份 Markdown 即可运行；未来还可与分布式框架 **octpex** 及安全隔离框架 **Airlok** 结合扩展。

## 1. 运行示例

需要 Python 3.11 或更高版本。在仓库根目录先创建并激活虚拟环境，再安装运行（示例回放预设模型回复，无需 API Key）：

```sh
# 1. 创建并激活隔离的 Python 虚拟环境
python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1

# 2. 以可编辑模式安装 loomex 及其依赖
python -m pip install -e .

# 3. 静态检查示例项目的配置、提示词变量和流程代码
python -m loomex check examples/doc_review

# 4. 运行示例（默认的 agent、system、input_file 已配置在 examples/doc_review/loomex.toml 中）
python -m loomex run examples/doc_review
```

检查命令列出 `critic`、`doc-review` 和 `editor`。运行命令会先由 `critic` 发现语法问题、交由 `editor` 改写，再复审通过，2 轮后返回 `passed: true`。

加 `--trace` 可以在标准错误中看到父 Agent、模型步骤、实际调用的子 Agent 及上下文版本。标准输出只包含 JSON 任务结果。安装后也可用 `loomex` 代替 `python -m loomex`。

## 2. 编写流程

下面是示例的完整编排代码：在 `flow.params["max_rounds"]` 指定的有界轮数内，循环调用 `critic` 评价和 `editor` 改错，一旦通过即提前返回。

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

| 调用 | 返回结果 |
| --- | --- |
| `flow.ask(step, variables, schema=None)` | 渲染绑定的 Markdown 步骤，并取得模型返回的 JSON 值。 |
| `flow.ask(step, variables, candidates=[...])` | 返回 `{"agent":"id"}` 或 `{"question":"..."}`，两者只取其一。 |
| `flow.call(agent_id, inputs, schema=None)` | 执行子 Agent，并将其 JSON 结果返回给调用者。 |
| `flow.tool(uri, params)` | 调用执行引擎注册且已获授权的异步工具。 |
| `flow.approve(payload)` | 等待系统审批回调或终端用户返回布尔决定。 |

## 3. 绑定 Agent

下面这段示例清单把协调者的流程、子 Agent 权限与 `max_rounds` 参数关联起来。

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

可选项目配置 `loomex.toml` 支持为 `paths.meta`、`paths.flows`、`paths.agents` 分别指定多个目录（可用 `agents/<agent-id>/SKILL.md` 存放具体 skill）。显式绑定路径相对于项目根目录。meta 支持 TOML、YAML 和 JSON，同名候选唯一时可省略绑定。输入输出可用 `[input.vars]` / `[output.vars]` 或 `schemas.input` / `schemas.output` 校验；流程用 `flow.params` 读取参数。参见[示例目录](examples) · [配置模板](templates)。

## 4. 接入真实模型和已有应用

使用真实大模型时，在系统配置中将 `model_mode` 设为 `"live"`（默认值）并配置 `active_models` 与 `[models.*]`（或设置环境变量 `LOOMEX_MODEL_URL`、`LOOMEX_MODEL`），需要 Bearer 认证时设置 `LOOMEX_API_KEY`。需要离线回放时，将 `model_mode` 设为 `"mock"` 并指定 `replay_file`（如 [mock_data/system.json](examples/doc_review/mock_data/system.json)）。适配器从 `choices[0].message.content` 读取 JSON 值，纯文本也要编码为 JSON 字符串。也可注入自己的异步模型函数，直接返回兼容 JSON 的 Python 值。

```python
from loomex import Loom


async def handle_request(project, system_config_path, user_id, inputs):
    loom = Loom.from_config(project, system_config_path)
    return await loom.run("doc-review", inputs, principal=user_id)
```

主系统从已认证会话取得用户身份。即使会话 ID 相同，每个新任务也重新组装上下文。当前请求通过 `run` 的输入传递，历史消息、摘要和检索结果通过 context provider 提供，才能按来源范围筛选。CLI 的 `--principal` 和 `--system` 由受信任的本地操作者指定。参见[Mock 系统配置](examples/doc_review/mock_data/system.json)。

如需启用 RAG，只需在系统配置中设置 `[embedding]`（`http` `/v1/embeddings` 或 `script` 本地 ONNX 模型）与 `[retrieval]`（内置零依赖 `sqlite_fts` / `sqlite_hybrid` 配合 `data_dir` 自动语义切片入库，或接入 `llamaindex` / `script` 外部 RAG 框架），即可自动注册 `rag://query` 与 `rag://fetch` 渐进式检索工具。参见[销售额检索 RAG 示例](examples/sales_query/README_CN.md)。

## 5. 测试与运行限制

```sh
python -m unittest discover -s tests -v
```

用 `loomex.testing.mock_flow` 在进程内回放回复，可从 `loom.model.requests` 查看实际发送给模型的提示词、候选和上下文。在系统配置中设置 `max_calls` 和 `max_call_depth`。CLI 参数 `--timeout 30` 表示 30 秒后终止 worker，对纯 Python 计算也有效。`--interactive` 启用终端审批。CLI 失败时返回非零退出码，诊断包含稳定的错误码。

0.1 版面向本地可信 Python 流程，worker 超时用于限制进程运行时间。跨重启恢复、第三方代码隔离、原生 MCP 传输、TypeScript/Lua 执行器，以及 octpex 等分布式后端属于后续路线图。
