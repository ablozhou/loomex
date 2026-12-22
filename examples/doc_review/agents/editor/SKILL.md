---
name: editor
description: Revise document text based on reviewer feedback. Use for targeted document correction.
metadata:
  author: loomex
  version: "1.0"
  role: document-editor
  capability_tags: document,editing,revision
---

Revise the document below to address the feedback. Return `{"text": "..."}`:

Feedback: $feedback

Document:
$text
