---
name: "source-command-audit-context"
description: "Migrated source command `audit-context`"
---

# source-command-audit-context

Use this skill when the user asks to run the migrated source command `audit-context`.

## Command Template

# Audit context efficiency

1. Identify large always-loaded instructions/rules.
2. Identify repeated file reads and noisy tool outputs.
3. Identify MCP/tool descriptions loaded but rarely used.
4. Check whether broad work can be isolated in subagents.
5. Recommend removals or on-demand loading before adding another compression tool.
6. Compare token/cost metrics against the current baseline when data exists.
7. Never recommend stacking multiple lossy compressors without an A/B test.
