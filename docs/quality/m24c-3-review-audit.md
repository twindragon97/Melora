### M24c-3 · Concurrencia de descargas, de 1 a 4 (2026-11-10/11)

Especificación: `docs/specifications/m24c-downloads.md` §3. Decisiones: D-343, D-344, D-345 y **D-349** (el worker
arranca con 4 ranuras). No lleva migración propia: el `CHECK` de 1 a 4 y el `GRANT UPDATE` de `max_parallel_jobs`
van en la **0067** (`bec1a91e`), que ya estaba aplicada a `melora` desde M24c-2.

**Servidor:**

| Pieza | Commit | Qué es |
|---|---|---|
| S4a | `7ae2c975` | `PUT /admin/downloads/settings/max-parallel-jobs`. Con `downloads.settings.manage`, valida 1..4 (entero estricto); un valor igual no audita; audita `downloads.settings.max_parallel_jobs.changed`. Sale `acquisition/admin_actor.py` como guarda común |
| R7a | `87cf1e04` | un cuerpo mal formado da `validation_error`; `MAX_PARALLEL_JOBS_LIMIT` vive solo en `acquisition/max_parallel_jobs.py` |
| I6 | `07c54d3b` | integración: cambio real, mismo valor, 422, el `CHECK` para el rol de la app, 403, actor degradado, evento en vivo y recorte de la 0067 |
| I6b | `7c4d9c51` | la prueba de la 0067 exige la cola sin pausar y restaura el valor antes de volver a subir |
| D-349 | `2d186473`, `eb2dc2d8` | `MELORA_WORKER_SLOTS` pasa de 2 a 4 por defecto en el compose |

**Cliente:**

| Pieza | Commit | Qué es |
|---|---|---|
| C4a | `bb2803d1` | datos y estado: `AdminQueueParallelController`, con su propio `confirmationSeq` |
| C4b | `91176b2b` | fila, hoja 06 y diálogo D06 con chips 1-4 |
| R8b | `9f9c79e9` | al cerrar el selector o la confirmación se vuelven a comprobar el servidor, el usuario y el permiso |
| R8a | `bcc71780` | pruebas de reconciliación |
| R8c | `e4792e0b` | pruebas del Save con el valor del momento y con cambio de usuario |

**Revisión y auditoría.** Hay una ronda de cada para el servidor, otra para el cliente, re-revisiones y
re-auditorías de los arreglos, y otra ronda aparte para `2d186473`. Todas dan **PASS**. Lo que encontraron y se
cerró:
- **Cuerpo mal formado:** daba un código de rango en vez de `validation_error`. Lo cerró R7a.
- **Tope repetido en dos sitios.** Lo cerró R7a.
- **Selector o confirmación cerrados tras cambiar de sesión o de permiso:** aplicaban igual. Lo cerró R8b.
- **Re-revisión, puntos 1 y 2 (cobertura del Save).** Los cerró R8c.
- **Re-revisión, puntos 6 y 7 (prueba de la 0067).** Los cerró I6b.
- **Revisión de `2d186473`:**
  - D-349 decía que sustituía toda la D-230; ahora dice que solo las ranuras (`eb2dc2d8`).
  - El techo de CPU de D-230 nunca llegó al compose; queda en §48k.7.
  - El pool del worker es `NullPool`, así que 4 ranuras no agotan conexiones.

Los huecos aceptados están en `docs/improvements.md` §48k.

**Baterías, medidas por el orquestador:**
- Servidor, `tests/unit tests/architecture`: **7433** pasadas.
- Servidor, integración completa: **2673 pasadas y 1 saltada** (1:54:32) con el árbol en `e4792e0b`. I6b se midió
  después por fichero: 8/8.
- Cliente: `flutter analyze` limpio y **4505** pruebas pasadas.
- `2d186473` solo toca el compose y la documentación.

**Rebuild (autorizado por el owner):**
- Imágenes anteriores guardadas como `melora-api:pre-m24c3` y `melora-worker:pre-m24c3`.
- `alembic_version` = `0067_queue_admin_writes`; `max_parallel_jobs` en 2; api `healthy`.
- El 2026-11-11 se recreó el worker con D-349: `MELORA_WORKER_SLOTS` = 4 (el `.env` no lo fija).

#### Recorrido §3.6

Escenarios 1 y 4 en la instancia real (`melora`), con el emulador como joel y una segunda sesión de joel por consola,
que hace de «otro admin».

Escenarios 2 y 3 en un **banco aparte**, que eligió el owner. En `melora` no se podían ver, por dos motivos:
- **El planificador:** separa cada arranque unos 20 s (`start_interval_ms`), una cuenta sola usa la mitad de los
  huecos (`per_user_slot_share` 0,5) y las pistas bajan en unos 10 s.
- **Las ranuras:** el worker tenía 2, así que 3 y 4 no tenían efecto. Esto dio D-349.

El banco fue una api y un worker temporales contra `melora_ci`, con 4 ranuras, `start_interval_ms` 0 y el reparto por
cuenta a 1. Se hicieron descargas reales de YouTube Music como el Owner de prueba.

| # | Criterio | Resultado |
|---|---|---|
| 1 | Tocar la fila abre 06 con el chip actual; «Cancel» no cambia nada | **PASA.** La hoja sale con el 2 marcado. Al elegir 3 y pulsar «Cancel», la fila sigue en 2, la base en 2 y no hay auditoría. |
| 2 | Elegir 3 y «Save» ⇒ la fila cambia en ≤ 100 ms; con cola, hasta 3 a la vez | **PASA.** En el emulador, el volcado de la pantalla justo después de «Save» ya muestra 3. En el banco, con 6 pedidas, arrancaron 3 a la vez (07:27:06 UTC), con 3 en cola y **nunca 4**; al terminar, entraron las otras 3 (07:27:17-18). |
| 3 | Bajar a 1 con 3 corriendo ⇒ las 3 terminan; después, de una en una | **PASA.** Se bajó a 1 a las 07:27:23, con 3 en marcha. Terminaron a las :27, :29 y :38, sin cortarse. Las 4 que se pidieron después esperaron a que acabara la última y fueron de una en una: 38→48, 48→58, 58→08 y 08→19. |
| 4 | Otro admin ve el valor nuevo en vivo | **PASA.** La sesión de consola, anotada con un `GET`, recibió `admin.downloads_queue.changed` con `max_parallel_jobs: 3` unos 120 ms después de pulsar «Save». |

La auditoría tiene `{"from": 2, "to": 3}` y `{"from": 3, "to": 2}` en `melora`, y `2→3` y `3→1` en el banco.

**Qué se vio en la pantalla y qué se midió en la base.** En la primera pasada del banco (2026-11-11, mañana), los
escenarios 2 y 3 se hicieron por la API y se leyeron en la base: no se vieron en el emulador. El owner lo preguntó, y
se repitieron **en el emulador Android**: la app se conectó a `10.0.2.2:8001` como el Owner de prueba, y los cambios
de valor se hicieron desde la hoja 06. Las descargas se pidieron por consola.

- **Escenario 2:** con 3 elegido en la pantalla, la cola mostraba «DOWNLOADING 3 · QUEUED 3» con el máximo en 3
  (captura `m3b_run_115110`). La base confirma 3 arranques a las 10:51:04 UTC y nunca 4.
- **Escenario 3:** se dejó abierta la hoja con el 1 elegido y se pulsó «Save» a las 10:53:05.98 UTC, con 3
  descargando. La pantalla pasó a «DOWNLOADING 3 · QUEUED 6» con el máximo en 1 (`m3b_r2_115308`): las 3 siguieron.
  Terminaron a las :10, :11 y :15. La siguiente arrancó a las :15, y a partir de ahí fueron de una en una: la
  pantalla mostró «DOWNLOADING 1» (`m3b_r2_115330`) hasta vaciarse, a las 10:54:17.
- Al acabar, la app del emulador volvió a `10.0.2.2:8000` como joel. El banco quedó desmontado otra vez.

El banco necesitó un arreglo de procedimiento: `melora_ci` guarda en `keyring_check` la huella del llavero del banco
anterior, y la api nueva se niega a arrancar. Los scripts del banco borran ahora esa fila al montar y al desmontar.

**Estado final:**
- `melora`: valor en 2, cola sin pausar, pausa propia de joel sin tocar. Quedan descargadas 9 pistas pedidas como joel
  para tener cola (Ace of Spades, Chalice of Agony y otras).
- El banco está desmontado: contenedores y volúmenes `scratch_*` borrados, y `melora_ci` vaciado y devuelto a
  2 | 0,5 | 20000 | 0,25.
- Emulador cerrado y credenciales de consola borradas.

Capturas en el scratchpad de la sesión (`shots/m3_*`).
