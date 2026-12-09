---
name: paper-audit
description: Check a paper table against authorized experiment records using the local ARIS audit agent.
---

Use the registered audit_table tool once for the requested case aliases. Use the structured result as the quantitative source. It compares the displayed mean and sample SD against complete, distinct seeds and returns line and run references.

Return match, conflict, insufficient, or needs_choice exactly as reported. Report the paper row and evidence rows; preserve the distinction between a numerical discrepancy and missing evidence. If two configurations fit, ask the author which configuration they intended and end this invocation. The author can issue a fresh invocation with a selection. Never select a candidate on the author's behalf. Return a draft only; human confirmation and export happen outside this session.
