# 文本摘要示例（Summarize）

[English](README.md) · [示例总览](../README_CN.md)

一个最简**纯提示词**单步 Agent（无需 Python 流程文件，也无需循环），通过 `[input.vars]` 和 `[output.vars]` 约束输入输出，直接执行单个 Markdown 步骤。

示例还提供根级 `agents/summarize.skill.md`提示模板；同名 Loomex meta继续作为执行覆盖配置。

```sh
# 静态检查与变量查询
python -m loomex check -p examples/summarize -d

# 使用 loomex.toml 中的 [defaults] 直接运行
python -m loomex run -p examples/summarize
```
