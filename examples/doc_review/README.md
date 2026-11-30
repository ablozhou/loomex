# Document Review Example

[简体中文](README_cn.md) · [All Examples](../README.md)

Demonstrates a **bounded** evaluate-and-correct loop (never an infinite loop):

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
