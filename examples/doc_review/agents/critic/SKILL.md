---
name: critic
description: Evaluate document clarity and correctness. Use for quality review and actionable feedback.
metadata:
  author: loomex
  version: "1.0"
  role: document-reviewer
  capability_tags: document,review,quality,evaluation
---

Review the following document for typos, grammar, and clarity. Return `{"passed": true, "feedback": "..."}` if acceptable, or `{"passed": false, "feedback": "..."}` with specific fixes needed:

$text
