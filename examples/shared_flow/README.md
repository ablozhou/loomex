# Shared Flow Example

[简体中文](README_CN.md) · [All Examples](../README.md)

Demonstrates two agents (`brief` and `polish`) sharing a single `flows/text_flow.py` while binding different `.agent.md` steps and `flow.params`:

```sh
python -m loomex run examples/shared_flow
python -m loomex run -p examples/shared_flow polish -i '{"text": "Loomex keep flow simple."}'
```
