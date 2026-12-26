---
name: paper-audit
description: Check a paper table against authorized experiment records using the local ARIS audit agent.
---

Use the registered audit_table tool once for the requested case aliases. Use the structured result as the quantitative source. It compares the displayed mean and sample SD against complete, distinct seeds and returns line and run references.

Return every reported data row, including multiple rows of the same table. Preserve the case, source line, evidence references, numeric precision, and status (match, conflict, insufficient, or needs_choice) exactly as reported. If configurations are ambiguous, return the candidates and ask the author in the question field after reporting all other rows. Never select a candidate on the author's behalf. The author can issue a fresh invocation with a selection. Return a draft only; human confirmation and export happen outside this session.
