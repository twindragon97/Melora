---
description: Token and context efficiency rules
---
# Context efficiency

- Search/navigate before reading whole files.
- Avoid rereading unchanged files when a cached/known representation is sufficient.
- Prefer targeted line ranges for investigation; read full relevant code before editing it.
- Do not paste large logs into the main context when a focused extraction is sufficient.
- Delegate broad repository research to an isolated subagent and return a concise evidence-backed summary.
- Do not preload unrelated skills or MCP tools.
- Measure end-to-end tokens/cost per accepted task; ignore marketing compression percentages as the primary KPI.
- Never stack multiple lossy context compressors by default.
