---
name: "source-command-review"
description: "Migrated source command `review`"
---

# source-command-review

Use this skill when the user asks to run the migrated source command `review`.

## Command Template

# Review current changes

1. Inspect `git diff` and affected specifications.
2. Check correctness and requirement coverage.
3. Look for regressions and edge cases.
4. Check tests and missing tests.
5. Check security implications.
6. Check unnecessary complexity and architectural drift.
7. Return findings ordered by severity; say explicitly if no blocking issues are found.
