<p align="center">
  <img src="docs/imgs/logo-text.png" alt="loomex" width="240">
</p>

<p align="center">
  <strong>极简多 Agent 编排框架</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-Apache_2.0-blue.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB.svg" alt="Python 3.11+">
  <a href="README.md"><img src="https://img.shields.io/badge/Language-English-blue.svg" alt="English Readme"></a>
  <a href="docs/PRD_cn.md"><img src="https://img.shields.io/badge/PRD-产品需求-brightgreen.svg" alt="PRD"></a>
  <a href="docs/ARCHITECTURE_cn.md"><img src="https://img.shields.io/badge/Architecture-架构设计-orange.svg" alt="Architecture"></a>
</p>

loomex 是一个极简的多 Agent 编排框架。不同于 ADK、LangGraph、CrewAI、MAF、Temporal 等重型框架，它只需简单的原生代码即可编排复杂流程，并将**功能提示词** `.agent.md`、支持 Python / TypeScript / JavaScript / Lua 的多语言**流程编排**与支持 TOML / YAML / JSON 的**运维配置** `meta` 彻底分离。只需一个模型步骤的专家，写一份 meta 和一份 Markdown 即可；未来还可与分布式框架 **octpex** 及安全隔离框架 **AbloEx** 结合扩展。

## 1. 运行示例

需要 Python 3.11 或更高版本。在仓库根目录运行下面三条命令，PowerShell 和 POSIX shell 均可。示例回放预设模型回复，无需 API Key。

```sh
python -m pip install -e .
python -m loomex check --project examples/review
python -m loomex run review --project examples/review --host examples/review/host.json --input-file examples/review/request.json --replay examples/review/replies.json
```

检查命令列出 `change-review`、`incident-review` 和 `review`。运行命令返回以下 JSON 字符串，建议将温哥华部署时间与首次超时的时间对齐检查。

```json
"Compare the Vancouver deployment time with the first timeout."
```

加 `--trace` 可以在标准错误中看到父 Agent、模型步骤、实际调用的子 Agent 及上下文版本。标准输出只包含 JSON 任务结果。安装后也可用 `loomex` 代替 `python -m loomex`。

## 2. 编写流程

下面是示例的完整编排代码。已经确定是上线前评审时，直接委派给变更专家。其他情况让模型按有权调用的专家描述进行选择；如果模型返回澄清问题，父流程把问题交回用户。

```python
from loomex import ask, call


async def run(inputs):
    task = {"request": inputs["request"]}
    if inputs.get("kind") == "planned":
        return await call("change-review", task)
    route = await ask("choose", task, candidates=["change-review", "incident-review"])
    if "question" in route:
        return route
    return await call(route["agent"], task)
```

| 调用 | 返回结果 |
| --- | --- |
| `ask(step, variables, schema=None)` | 渲染绑定的 Markdown 步骤，并取得模型返回的 JSON 值。 |
| `ask(step, variables, candidates=[...])` | 返回 `{"agent":"id"}` 或 `{"question":"..."}`，两者只取其一。 |
| `call(agent_id, inputs, schema=None)` | 执行子 Agent，并将其 JSON 结果返回给调用者。 |
| `tool(uri, params)` | 调用宿主注册且已获授权的异步工具。 |
| `approve(payload)` | 等待宿主回调或终端用户返回布尔决定。 |

## 3. 绑定 Agent

下面这段示例清单把协调者的流程与负责路由的提示词关联起来。

```toml
[agent]
id = "review"
description = "Coordinate change reviews and incident investigations."

[bindings]
flow = "flows/review.py"

[bindings.steps]
choose = "prompts/review.agent.md#choose"

[security]
allowed_sub_agents = ["change-review", "incident-review"]
```

可选项目配置 `loomex.toml` 支持为 `paths.agents`、`paths.flows`、`paths.prompts` 分别指定多个目录。显式绑定路径相对于项目根目录。meta 支持 TOML、YAML 和 JSON，同名候选唯一时可省略绑定。输入输出可分别用 `schemas.input`、`schemas.output` 校验；流程用 `meta.params` 读取参数。示例包含三种清单格式，也提供可替换绑定的中文提示词。参见[示例目录](examples/review)。

## 4. 接入真实模型和已有应用

将 `LOOMEX_MODEL_URL` 设置为完整的 chat-completions 接口地址，`LOOMEX_MODEL` 设置为模型名称。需要 Bearer 认证时设置 `LOOMEX_API_KEY`。执行第 1 节的运行命令时，去掉 `--replay` 及其文件路径。适配器从 `choices[0].message.content` 读取 JSON 值，纯文本也要编码为 JSON 字符串。也可注入自己的异步模型函数，直接返回兼容 JSON 的 Python 值。

```python
from loomex import Runtime


async def handle_request(project, model, provider, grants, user_id, inputs):
    runtime = Runtime(project, model, context=provider, grants=grants)
    return await runtime.run("review", inputs, principal=user_id)
```

宿主从已认证会话取得用户身份。示例的宿主配置提供授权、当前工作空间和带修订标识的上下文材料。即使会话 ID 相同，每个新任务也重新组装上下文。当前请求通过 `run` 的输入传递，历史消息、摘要和检索结果通过 context provider 提供，才能按来源范围筛选。CLI 的 `--principal` 和 `--host` 由受信任的本地操作者指定。参见[宿主配置](examples/review/host.json)。

## 5. 测试与运行限制

```sh
python -m unittest discover -s tests -v
```

用 `loomex.testing.mock_flow` 在进程内回放回复，可从 `runtime.model.requests` 查看实际发送给模型的提示词、候选和上下文。在宿主配置中设置 `max_host_calls` 和 `max_call_depth`。CLI 参数 `--timeout 30` 表示 30 秒后终止 worker，对纯 Python 计算也有效。`--interactive` 启用终端审批。CLI 失败时返回非零退出码，诊断包含稳定的错误码。

0.1 版面向本地可信 Python 流程，worker 超时用于限制进程运行时间。跨重启恢复、第三方代码隔离、原生 MCP 传输、TypeScript/Lua 执行器，以及 octpex 等分布式后端属于后续路线图。
