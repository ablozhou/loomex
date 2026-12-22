# 共享流程示例（Shared Flow）

[English](README.md) · [示例总览](../README_CN.md)

演示两个 Agent（`brief` 与 `polish`）共用同一份 `flows/text_flow.py`，分别绑定不同的 `*.skill.md` 步骤和 `flow.params`：

标准发现包位于 `agents/brief/SKILL.md` 和 `agents/polish/SKILL.md`；同名 meta 提供 Loomex 执行绑定。

```sh
python -m loomex run examples/shared_flow
python -m loomex run -p examples/shared_flow polish -i '{"text": "Loomex keep flow simple."}'
```
