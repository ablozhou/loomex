---
name: doc-review
description: Evaluate and revise documents with bounded review orchestration.
metadata:
  role: document-orchestrator
  capability-tags: document,review,editing,bounded-loop
---

## evaluate

Review the following document for typos, grammar, and clarity. Return `{"passed": true, "feedback": "..."}` if acceptable, or `{"passed": false, "feedback": "..."}` with specific fixes needed:

$text

## fix

Revise the document below to address the feedback. Return `{"text": "..."}`:

Feedback: $feedback

Document:
$text
