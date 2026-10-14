# Melora agent system

## Activos desde Phase 0 / cliente mock
- melora-orchestrator (Opus 5.5)
- product-discovery (Opus 5.5)
- downtify-auditor (Opus 5.5)
- flutter-client-engineer (Sonnet 5.5)
- test-verifier (Sonnet 5.5)
- code-reviewer (Opus 5.5)

## Preparados, activar cuando corresponda
- system-architect (Opus 5.5): tras Discovery Gate / decisiones cross-cutting
- integration-researcher (Opus 5.5): al especificar Last.fm u otros proveedores
- server-engineer (Sonnet 5.5): tras ADR de stack y contratos
- security-auditor (Opus 5.5): obligatorio para superficies sensibles

## Pipeline
User -> Orchestrator -> Discovery/Research -> User Gate -> Architect -> Coding agent -> Test Verifier -> Code Reviewer -> Security Auditor when sensitive -> Accept.

No crear especialistas adicionales hasta que aparezca una frontera estable de trabajo. Candidatos futuros: media-acquisition-engineer, devops-release-engineer, database-performance-engineer.
