# Agent Skill template

Copy this directory to `agents/<skill-name>/` for a sub-Agent Skill.
For a root/main Agent, use `agents/<agent-name>.skill.md` instead.

- `SKILL.md` is the portable Agent Skills definition.
- `example.skill.md` is the Loomex prompt extension with metadata and `$variable`
  placeholders.
- `name` must match the directory name.
- `loomex.toml` is optional Loomex execution configuration.
- A matching `meta/<skill-name>.meta.toml` can override Loomex bindings, security,
  context, parameters, and JSON Schemas.
- Skill metadata is not authorization. Effective permissions come from matching
  Loomex meta and local `agent_security`.
- `scripts/`, `references/`, and `assets/` are optional resource directories.
- Loomex local `agent_security` remains the final runtime authorization boundary.
