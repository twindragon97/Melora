# Agent boundaries

- El orquestador mantiene el estado; los especialistas devuelven resultados estructurados.
- Handoffs acíclicos por defecto. Evitar cadenas de subagentes profundas.
- Un agente no debe redescubrir información ya convertida en un artefacto canónico verificable.
- `downtify/` es read-only.
- Los agentes de código trabajan en worktree y solo en su subtree asignado.
- Reviewer y security auditor son read-only.
- Los outputs de subagentes deben ser compactos: resultado, evidencias, archivos, riesgos y siguiente handoff.
- No lanzar varios agentes si uno puede resolver la tarea sin perder aislamiento de contexto.
