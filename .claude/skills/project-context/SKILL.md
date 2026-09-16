---
name: project-context
description: Load Melora product/architecture context only when a task requires it.
---
# Melora project context

Use progressive disclosure.

1. Read the relevant file under `docs/specifications/` for product behavior.
2. Read the relevant architecture document only if the task crosses subsystem boundaries.
3. Read ADRs only when their decision area is relevant.
4. Do not bulk-load the entire `docs/` tree.
5. Return concise context summaries to other agents rather than copying full documents.
