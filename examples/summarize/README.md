# Summarize Example

[简体中文](README_CN.md) · [All Examples](../README.md)

A minimal **prompt-only** agent (no Python flow file, no loop). It validates input/output contracts via `[input.vars]` and `[output.vars]` and executes a single Markdown step.

It also provides `agents/summarize.skill.md` as a Loomex prompt template with YAML metadata and variables. Matching Loomex meta remains the execution overlay.

```sh
# Check project & variables
python -m loomex check -p examples/summarize -d

# Run using [defaults] in loomex.toml
python -m loomex run -p examples/summarize
```
