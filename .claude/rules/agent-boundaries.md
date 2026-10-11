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

## Presupuesto de turnos: una pieza por encargo (2026-10-10, M13)

Los agentes tienen un presupuesto de turnos pequeño, y **leer consume turnos**.
Medido el primer día de M13, los tres se quedaron sin turnos antes de entregar
informe:

| agente | turnos | lo que le pedí | lo que entregó |
|---|---|---|---|
| `server-engineer` | 40 | store + servicio + ajustes + 3 clases de prueba | código sin probar, sin informe |
| `test-verifier` | 25 | compose + prueba de concurrencia + integración | sólo compose |
| `code-reviewer` | 18 | 4 ficheros contra 4 documentos | nada |

La causa no fue la dificultad: fue que cada encargo empezaba con «lee estos
cuatro documentos y estos cuatro ficheros», y eso se come la mitad del
presupuesto antes de que el agente piense.

Reglas que salen de ahí:

1. **Una pieza por encargo.** No «el store y el servicio y sus pruebas»: el
   store, y en otro encargo el servicio.

   **Y la prueba de integración es una pieza aparte** (añadido tras seis
   encargos agotando turnos). Implementar más escribir su prueba de integración
   no cabe en un encargo, y el motivo no es la lectura: medido, un agente gasta
   ~44 llamadas en 40 turnos, o sea que no desperdicia ninguno. Es que sembrar
   una base de datos —artista, pista, mapeo, usuarios, ejecutar, depurar el
   fallo de columna, reejecutar— cuesta por sí solo más de media docena de
   turnos.

   Reparto que funciona: `server-engineer` implementa **y escribe las pruebas
   unitarias**; `test-verifier` escribe las de integración después, con el
   código ya puesto. El segundo arranca sabiendo exactamente qué falla, que es
   información que el primero no tenía.
2. **Decir el orden de prioridad** dentro del encargo, para que si se queda
   corto lo que caiga sea lo menos importante. Funcionó: el verificador, con el
   orden dicho, al menos cerró el arreglo de compose.
3. **Darle los hechos ya verificados en el propio encargo**, en vez de dejar
   que los re-derive leyendo. Un dato medido que yo ya tengo cuesta tres líneas
   de prompt y le ahorra cinco turnos.
4. **Pedir el informe como primera obligación, no como última.** Un agente que
   se queda sin turnos sin informe no deja nada aprovechable aunque haya hecho
   trabajo bueno.
5. Al reanudar uno que se quedó corto, pedirle **sólo que entregue lo que
   tiene**, no que siga. Una revisión parcial con hallazgos reales vale; una
   que parece completa y no lo es, no.

6. **Nunca dejar una mutación puesta en código de producción** (2026-10-11).
   Un agente agotó los turnos con su mutación 2 sin revertir, y yo encontré esa
   línea leyendo el diff y la diagnostiqué como un defecto del mapeo que
   contradecía su propio comentario. Puse el valor correcto por el motivo
   equivocado, y además afirmé que la batería estaba roja y que el agente no la
   había ejecutado. Las dos cosas eran falsas: la había dejado verde y luego
   mutó.

   Así que todo encargo que incluya mutaciones lleva dos frases: **revierte
   antes de informar**, y si te quedas sin turnos, **dilo en la primera línea**.
   Y al revisar el trabajo de un agente, comprobar `git diff` de `lib`/`src`
   antes de interpretar una línea rara como defecto: puede ser su andamio.

7. **Exigir la mutación como condición de entrega, no como sugerencia.** El
   encargo que dijo literalmente «tu prueba no vale si no la has visto ponerse
   roja, pega la salida» volvió con la salida roja pegada y la mutación
   revertida y comprobada. Los que la pedían sin esa condición volvieron con
   mutaciones a medias o sin hacer.
