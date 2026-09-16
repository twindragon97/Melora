# Claude Code context strategy for Melora

## Goal
Maximize correct accepted work per token, not marketing compression percentage.

## Initial stack
1. Claude Code native context controls.
2. Small `CLAUDE.md`.
3. Path/task-specific rules and skills.
4. Subagents for large isolatable investigations.
5. `ccusage` for measurement.
6. Evaluate `context-mode` as the first external context gateway.

## Alternatives to benchmark, not stack
- LeanCTX
- Headroom

Use one primary context gateway at a time. Compare against the baseline on representative Melora tasks.

## Optional later tools
- `claude-mem`: only if cross-session memory becomes a demonstrated need.
- RTK: only if shell/test/log output is measured as a dominant source of context.
- Archify: use for architecture visualization, not as a token-saving claim.
- Ralph Wiggum: use for bounded autonomous iteration; it can increase token usage.

## KPIs
- input tokens / accepted task
- output tokens / accepted task
- cost / accepted task (when API billing applies)
- turns / task
- tool calls / task
- rereads / task
- compactions / task
- test pass rate
- reviewer acceptance rate
- raw-recovery calls from compressed context

## Safety rules
- Raw output must remain available for failures, security-sensitive output, and debugging.
- Read complete relevant implementation before editing code.
- Never apply multiple lossy compression layers by default.
- Re-benchmark after significant Claude Code/plugin changes.
