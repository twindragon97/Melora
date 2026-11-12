### M24c-7 · Prioridad de un job: «Download next» y «Remove priority» (2026-11-12)

Especificación: `docs/specifications/m24c-downloads.md` §7 (precisiones §7.2-§7.8 y D-355, `ed903694`). El admin
sube un job en cola de la ficha de una cuenta; la reclamación ya lo elegía por la reserva de admin (0037). Solo se
escribe `acquisition_job.admin_priority` (1 o NULL). Migración `0068_job_admin_priority_grant`: `melora` queda en 0068.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S8a | `31980676` | 0068: `GRANT UPDATE (admin_priority)` a `melora_app`, con `REVOKE` al bajar |
| S8b | `3ea74a2c` | auditoría `downloads.job.prioritised` / `downloads.job.priority_removed`, recurso `acquisition_job` |
| S8c | `82111a6d` | `JobPriority.set/clear`: 404 sin solicitante vivo (pausado cuenta, D-345 Q5), 409 si ya empezó, repetir sin auditar |
| S8d | `51e2cb2a` | `PUT` / `DELETE /api/v1/admin/downloads/jobs/{job_id}/priority`, ficha marcada en el hub |
| S8e | `e7312959` | `download_next_available` en la ficha, con la misma fórmula que la reserva de la reclamación |

**Integración:**
- I9a `0dafc74f`: 8 pruebas de la ruta (permisos, 404/409, idempotencia, auditoría, sin tocar versiones del oyente).
- I9b `a3b0e8fe`: la reclamación elige el priorizado; 7 casos fórmula contra reclamación.
- I9c `01c75aca`: caso de freno recuperándose (cap 1, reserva 0) y fuera el parámetro muerto.
- `72675939`: la prueba de forma del cuerpo de la ficha incluye la clave nueva (la batería completa la cazó).

**Cliente:**

| Pieza | Commit | Qué es |
|---|---|---|
| C7a | `58537b31` | repositorio: resultado sellado (aplicado, 404, 409, 403, 503, fallo) y `downloadNextAvailable` |
| C7b | `eef691ca` | fila: «Next», píldora «Download next»/«Remove priority», motivo y aviso de concurrencia |
| C7c | `a42f3793` | controlador de prioridad y cableado |
| C7d | `f294c567` | resalte y anuncio cuando cambia la prioridad de una fila |
| R16a/b | `ae020693`, `0b49f976` | prioridad confirmada hasta la relectura; UI de prioridad solo en filas en cola; toque de 48 px |
| R17a/b | `d761eef7`, `ee510ef4` | la confirmación dura hasta el resultado; sin desbordes a 360/412 px |
| R18 | `84871ffc` | el evento de progreso conservaba mal el flag (encontrado en el banco, ver abajo) |

**Mutaciones vistas en rojo y revertidas**, una por pieza y dicha en cada commit. Entre ellas:
- comparar `== 1` en vez de `is not None` (S8c, que además destapó el defecto);
- reserva sin `cap - 1` (I9b);
- flag esperado a `true` con el freno recuperándose (I9c);
- flag a `false` en el manejador de progreso (R18).

**Revisión y auditoría:**
- Servidor y cliente: revisión y auditoría PASS, con hallazgos arreglados en R16 y R17. Las re-revisiones y
  re-auditorías de R16, R17, I9a/I9b, I9c y R18 dieron PASS.
- No bloqueantes en `docs/improvements.md` §48o.1-16. §48p es un fallo intermitente ajeno (purga de scrobbles).

**Baterías:**
- Cliente: **4653 verdes** sobre el árbol final.
- Servidor, unitarias + arquitectura: 7563 verdes, 3 omitidas.
- Integración completa: 2732 verdes, 1 omitida y 2 rojas (1 h 58 min). Las dos rojas:
  - la prueba de forma del cuerpo, arreglada en `72675939`;
  - `test_scrobble_purge` (700 borradas con lote 500). Pasa 3 de 3 aislada y no toca M24c-7; anotada en §48p.
- Tras la batería, los ficheros tocados se pasaron solos: `test_admin_queue_account.py` 10 verdes y
  `test_job_priority_claim.py` 9 verdes.

**Rebuild:** imágenes previas como `melora-api:pre-m24c7` y `melora-worker:pre-m24c7`. `melora` en
`0068_job_admin_priority_grant`, `api` sana, `/healthz` 200, worker con esquema verificado y la ruta nueva responde 401
sin sesión.

**Recorrido §7.7 en el banco.** Base `melora_ci`, puerto 8001, emulador como scratch-admin y APK recompilado (otra vez
sobre `84871ffc` para R18). Concurrencia 2, reserva 0,5 y cola en pausa global salvo donde se dice.

| Criterio | Visto en pantalla | Medido en base / API |
|---|---|---|
| 1 | «Download next» en la 4.ª fila (Rime): sube arriba con «Next», resalte y «Remove priority» | `admin_priority = 1`; auditoría `prioritised`. Al reanudar, la priorizada (Fear of the Dark) arranca primero: 12:41:54.843, frente a 12:41:54.847 de la siguiente |
| 2 | «Remove priority» la devuelve a su sitio, entre Fear y Let Me | `admin_priority` NULL; auditoría `priority_removed` |
| 3 | Fear of the Dark, compartida, muestra «Next» en la ficha de scratch-oyente y en la de scratch-admin | Un solo job con dos solicitantes |
| 4 | En Downloads propio de scratch-admin, Fear sale «Queued #1» sin «Next» | `/me/downloads` del oyente sigue en la versión 5 y sin ninguna clave de prioridad |
| 5 | La fila pasa a DOWNLOADING con «It already started downloading.» persistente | `PUT` → 409; ninguna auditoría nueva; `admin_priority` sigue NULL |
| 6 | Con concurrencia 1 (cambiada por API con la ficha abierta) aparecen en vivo «Waits until more than one download at a time» en la priorizada y «Download next» desactivado con «Needs more than one download at a time». Tocar uno desactivado no hace nada. Al volver a 2 desaparece en vivo | Nada cambia en la base tras el toque desactivado |

Notas del recorrido:
- **Criterio 5:** la carrera se forzó haciendo una transacción que pasa el job a `downloading` y retiene la fila 3 s
  antes de comitar; el toque llegó dentro de ese intervalo. Después devolví el job a `queued` a mano. Por eso el error
  siguió en una fila en cola, y eso dio §48o.15.
- **Defecto encontrado en el banco (R18):** tras reanudar, con descargas avanzando, todas las filas en cola mostraban
  «Needs more than one download at a time» con concurrencia 2 y sin freno. El manejador del evento de progreso
  reconstruía la cola sin el flag. Arreglado en R18 y vuelto a comprobar con un APK nuevo: con *The Jack* al 100 % por
  progreso, *Smoke On The Water* en cola siguió con «Download next» habilitado.
- **Hallazgo 1 de la re-revisión de R18 (el flag puede quedarse viejo):** el cambio de concurrencia sí refresca la
  ficha en vivo, medido en el criterio 6. Lo no medido es la recuperación del freno por tiempo sin ningún evento:
  §48o.17.

**Desviación visual a contar al owner:** las filas miden unos 66 px frente a los 58 del HTML, por las alturas de línea de
Flutter; la zona de toque de 48 px ya no las agranda (R17b).

**Al terminar:**
- El emulador vuelve a 8000 como joel.
- Banco desmontado: contenedores y volúmenes borrados, `bench_off.sql` aplicado y contraseñas y tokens de prueba
  borrados.
- Emulador apagado.
