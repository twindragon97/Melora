# Model Policy

Melora aplica routing obligatorio por responsabilidad.

## Opus 5.5 — pensar, investigar, diseñar, auditar
- `melora-orchestrator`
- `product-discovery`
- `downtify-auditor`
- `system-architect`
- `integration-researcher`
- `code-reviewer`
- `security-auditor`

## Sonnet 5.5 — escribir o modificar código/tests
- `flutter-client-engineer`
- `server-engineer`
- `test-verifier`

## Regla obligatoria
1. Si un agente escribe/modifica producción, scripts, migraciones, IaC o tests -> `claude-sonnet-5-5`.
2. Si principalmente planifica, investiga, especifica, revisa o audita -> `claude-opus-5-5`.
3. Si mezcla ambos roles, dividirlo en planner Opus + implementer Sonnet.
4. No definir `CLAUDE_CODE_SUBAGENT_MODEL`, porque rompería el routing explícito.
5. **La sesión principal es el orquestador y se queda en Opus 5.5** (decisión del
   owner, 2026-10-10). No se lanza `melora-orchestrator` como subagente: serían
   dos capas de Opus, y la de dentro perdería el estado entre llamadas mientras
   la de fuera lo tiene. El rol de `agent-boundaries.md` -- *el orquestador
   mantiene el estado, los especialistas devuelven resultados estructurados* --
   lo cumple la sesión principal.

   Sustituye la versión anterior de esta regla («usar `opusplan` cuando esté
   disponible»), que quedaba sin resolver y en la práctica dejó que todo el
   trabajo, escritura de código incluida, se hiciera en Opus.

6. **Escribir código se delega por defecto.** Si la tarea es «implementa esto
   contra una especificación ya escrita», va a `server-engineer`,
   `flutter-client-engineer` o `test-verifier`. Que la sesión principal lo
   escriba ella misma es la excepción y necesita un motivo, no al revés.

   Motivo válido: una investigación o depuración que depende de una cadena
   larga de hechos ya medidos en la conversación. Los fallos de M11 y M12 --
   S5, `video_search`, el `id: null`, el desplegable, el artista del álbum --
   estaban todos en la costura entre dos capas y se encontraron sin perder ese
   hilo; un agente que arranca en frío lo re-deriva y lo pierde. Eso es
   coherente con `agent-boundaries.md`: *no lanzar varios agentes si uno puede
   resolver la tarea sin perder aislamiento de contexto*.

   Motivo **no** válido: que escribirlo yo sea más rápido en el momento. El
   contexto que el agente necesita suele estar ya escrito en el plan del
   milestone, y entonces el handoff es barato.

7. Mientras los worktrees sigan rotos en esta máquina
   (`agent-boundaries.md`), los agentes de código van **en secuencia**. Pueden
   solaparse con agentes de investigación o auditoría, que trabajan en otro
   subtree o son read-only.

   **Excepción acotada (2026-10-11): cliente y servidor sí pueden solaparse.**
   `flutter-client-engineer` y `server-engineer` tienen prohibido tocar el
   subtree del otro **en su propia definición**, no sólo en el encargo, así que
   no pueden colisionar en un fichero. Y el único recurso compartido real de
   esta máquina es la base de pruebas `melora_ci`, que usa la batería del
   servidor y no `flutter test`.

   Dos matices que hacen que la excepción sea estrecha de verdad:

   - **No se extiende a dos agentes del mismo lado.** Dos sobre
     `MeloraServer/` se pisan los ficheros *y* se pisan `melora_ci`, que es el
     caso que la regla original protege.
   - **No se extiende a `test-verifier`**, que puede escribir en cualquiera de
     los dos lados y usa `melora_ci`.

   Lo hice primero y lo escribí después, que es el orden equivocado; queda
   dicho para que el próximo caso tenga la regla antes y no al revés.

## Paso a la generación 5.5 (2026-10-14)

Decisión del owner: la sesión principal pasa de Opus 5 a **Opus 5.5**, y con ella
los agentes. El reparto por responsabilidad **no cambia** — sigue siendo pensar
en Opus y escribir código en Sonnet—; lo único que cambia es la generación:

- `claude-opus-5` -> `claude-opus-5-5`
- `claude-sonnet-5` -> `claude-sonnet-5-5`

**Por qué se siguen escribiendo identificadores completos y no los alias**
`opus`/`sonnet`: el alias **no resuelve igual en todas las plataformas** (en la
API de Anthropic `sonnet` apunta a Sonnet 5.5, pero en Bedrock y en Foundry
puede apuntar a 4.5). Un alias convertiría el routing explícito de este fichero
en algo que depende de dónde se ejecute, que es justo lo que la regla 4 evita al
prohibir `CLAUDE_CODE_SUBAGENT_MODEL`.

Sitios que hay que tocar a la vez si esto vuelve a cambiar, porque el dato vive
repetido en seis: `.claude/agents/*.md` (diez ficheros), este fichero,
`docs/architecture/agent-system.md`, `CLAUDE.md`, `AGENTS.md` y `README.md`.
