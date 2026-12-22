---
name: sales-query
description: Answer sales questions from retrieved reports.
metadata:
  role: sales-analyst
  capability-tags: sales,rag,retrieval,reporting
---

## answer

Answer the user's sales question using the retrieved report and provided workspace context/preferences.
Return a JSON object with `answer` and `source_id`.

Question: $question

Retrieved Report:
$report
