# Agent boundaries

- El orquestador mantiene el estado; los especialistas devuelven resultados estructurados.
- Handoffs acíclicos por defecto. Evitar cadenas de subagentes profundas.
- Un agente no debe redescubrir información ya convertida en un artefacto canónico verificable.
- `downtify/` es read-only.
- Los agentes de código trabajan **solo en su subtree asignado**.
- El aislamiento en worktree es **obligatorio cuando se lanzan varios agentes de código en paralelo**, y opcional cuando se ejecutan en secuencia.
  Nota (2026-09-16, M0): en esta máquina la creación de worktrees está rota — Git escribe dentro del worktree un `gitdir:` con ruta POSIX inexistente en Windows — así que `isolation: worktree` se retiró de `flutter-client-engineer`, `server-engineer` y `test-verifier`, que se ejecutan en secuencia sobre el árbol principal. Si se arregla el entorno y hace falta paralelismo, hay que volver a activarlo.
- Reviewer y security auditor son read-only.
- Los outputs de subagentes deben ser compactos: resultado, evidencias, archivos, riesgos y siguiente handoff.
- No lanzar varios agentes si uno puede resolver la tarea sin perder aislamiento de contexto.
