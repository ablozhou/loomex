# Document Review Example

[简体中文](README_CN.md) · [All Examples](../README.md)

Demonstrates a **bounded** evaluate-and-correct loop:

The `doc-review` main Agent uses `agents/doc_review.skill.md`; `critic` and `editor` use `agents/critic/SKILL.md` and `agents/editor/SKILL.md`. Their Loomex meta files remain the authoritative execution, binding, and security overlays.

1. `doc-review` ([flows/doc_review.py](flows/doc_review.py)) reads `max_rounds = 3` from `flow.params`.
2. Each round calls `critic` (`evaluate` step). If `passed` is `true`, the loop exits early.
3. Otherwise it calls `editor` (`fix` step) and continues up to `max_rounds`.

```sh
# Check project & variables
python -m loomex check -p examples/doc_review -d
python -m loomex vars -p examples/doc_review critic

# Run using [defaults] in loomex.toml (agent, system, input_file)
python -m loomex run -p examples/doc_review -t
```
