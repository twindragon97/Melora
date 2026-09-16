# Model Policy

Melora aplica routing obligatorio por responsabilidad.

## Opus 5 — pensar, investigar, diseñar, auditar
- `melora-orchestrator`
- `product-discovery`
- `downtify-auditor`
- `system-architect`
- `integration-researcher`
- `code-reviewer`
- `security-auditor`

## Sonnet 5 — escribir o modificar código/tests
- `flutter-client-engineer`
- `server-engineer`
- `test-verifier`

## Regla obligatoria
1. Si un agente escribe/modifica producción, scripts, migraciones, IaC o tests -> `claude-sonnet-5`.
2. Si principalmente planifica, investiga, especifica, revisa o audita -> `claude-opus-5`.
3. Si mezcla ambos roles, dividirlo en planner Opus + implementer Sonnet.
4. No definir `CLAUDE_CODE_SUBAGENT_MODEL`, porque rompería el routing explícito.
5. En la sesión principal, usar `opusplan` cuando esté disponible: Opus en Plan Mode y Sonnet fuera de Plan Mode.
