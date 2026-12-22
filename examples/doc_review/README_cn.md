# 文档评价与改错示例（Doc Review）

[English](README.md) · [示例总览](../README_CN.md)

演示**有界循环**的文档评价与自动改错流程：

主 Agent `doc-review` 使用 `agents/doc_review.skill.md`；`critic` 和 `editor` 分别使用 `agents/critic/SKILL.md` 和 `agents/editor/SKILL.md`。对应 Loomex meta继续作为执行、绑定和安全覆盖配置。

1. `doc-review`（[flows/doc_review.py](flows/doc_review.py)）从 `flow.params` 读取最大轮数 `max_rounds = 3`。
2. 每轮调用 `critic` 评价文本；如果 `passed == true`，立即提前结束并返回结果。
3. 未通过则调用 `editor` 根据反馈修改文本，最多执行 `max_rounds` 轮后安全退出。

```sh
# 静态检查与变量查询
python -m loomex check -p examples/doc_review -d
python -m loomex vars -p examples/doc_review critic

# 使用 loomex.toml 中的 [defaults] 直接运行（自动读取 agent、system、input_file）
python -m loomex run -p examples/doc_review -t
```
