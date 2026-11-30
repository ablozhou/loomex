# Summarize Example

[简体中文](README_cn.md) · [All Examples](../README.md)

A minimal **prompt-only** agent (no Python flow file, no loop). It validates input/output contracts via `[input.vars]` and `[output.vars]` and executes a single Markdown step.

```sh
# Check project & variables
python -m loomex check -p examples/summarize -d

# Run using [defaults] in loomex.toml
python -m loomex run -p examples/summarize
```
