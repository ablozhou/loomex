# Shared Flow Example

[简体中文](README_CN.md) · [All Examples](../README.md)

Demonstrates two agents (`brief` and `polish`) sharing a single `flows/text_flow.py` while binding different `*.skill.md` steps and `flow.params`:

Standard discovery packages are available at `agents/brief/SKILL.md` and `agents/polish/SKILL.md`; matching meta files provide Loomex execution bindings.

```sh
python -m loomex run examples/shared_flow
python -m loomex run -p examples/shared_flow polish -i '{"text": "Loomex keep flow simple."}'
```
