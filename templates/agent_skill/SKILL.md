---
name: example-skill
description: Describe what this skill does and when an agent should use it.
metadata:
  author: loomex
  version: "1.0"
  role: general-assistant
  capability_tags: general,task
allowed-tools: Read
---

`allowed-tools` is descriptive metadata for discovery and review. It grants no
execution permission; effective tools are controlled by matching Loomex meta and
`agent_security`.

Follow this Skill's instructions. The optional `loomex.toml` beside this file defines
Loomex flow bindings, context, security declarations, and input/output contracts.
