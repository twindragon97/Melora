# M23b — revisión y auditoría (2026-11-03)

Diff revisado: `7d735499..e30504f1` (servidor `MeloraServer/src`, cliente `MeloraClient/lib`). Cinco
revisiones de código por área y dos auditorías de seguridad, todas de sólo lectura. Resultado: tres áreas
bloquean (selección, turno, cachés) y dos piden arreglos medios. **Todo lo que se arregle vuelve a revisión y
auditoría antes del paquete** (`.claude/rules/milestone-gates.md`).

## Decisiones y bloques de arreglo

### F1 — Lógica del turno (puro: `turn_logic`, `turn_queue`, `daily`, `tag_fill_plan`, `daily_groups`)

| Id | Hallazgo | Decisión |
|---|---|---|
| R1-1 **alta** | Un mix corto no pide relleno si otro de la tanda es publicable: `fill_decided` = `fully_decided` con relleno vacío, y la rama `all_done and any_publishable` va antes que `wants_tag_fill` | Arreglar: Daily/Discovery decidido y bajo 12 no está «hecho» hasta intentar el relleno |
| R1-2 media | `reached_twelve` mira la tanda, no el mix que pide relleno | Arreglar: por mix |
| R1-3 media | Los `Unqueried` ocupan hueco en la cola y DM-63 se mide sobre otro conjunto | Arreglar: no consumen hueco |
| R2-H3 media | `published` se registra por acciones planificadas, no por `PublishResult` | Arreglar: resultado de lo publicado de verdad |
| R2-H4 media-baja | Agotar 10 intentos registra `no_candidates` | Arreglar con un resultado propio `attempt_limit` en `_MIX_OUTCOMES` (la 0047 sigue siendo mutable) |
| R1-4 media-baja | Lo que el intercalado del Daily descarta por el tope no se repone | Arreglar |
| R1-5 baja | El relleno cuenta el tope sobre los 40 candidatos y no sobre lo resuelto | Arreglar |
| R1-8 baja | `affinity` no filtra `match` no finito | Arreglar |
| R1-6 baja | Quick picks: tope por artista por parte | **Se mantiene**: la spec dice «dentro de cada parte» |
| R1-7 baja | `can_expand` sólo con señal de Last.fm | **Se mantiene**: las semillas del grafo salen de `top_artist` |

### F2 — Ejecutor del turno y presupuesto de YouTube Music

| Id | Hallazgo | Decisión |
|---|---|---|
| R2-H1 **alta** | El espaciado de 5 s convierte la 2.ª reserva del turno en `NO_BUDGET`: ~12 resoluciones/h en vez de 120 | Arreglar: distinguir «espaciado» de «sin ficha» y esperar dentro del turno |
| R2-H2 **alta** | Una regeneración que no llega a 25 publica una generación nueva en cada turno | Arreglar: tras publicar la regeneración, la demanda pasa a `filling` y se crece por el final (DM-43, DM-45) |
| R2-H6 baja | Un mix borrado durante el turno se toma por «vínculo cambiado» | Arreglar: distinguir |
| R2-H7 baja | Un fallo de Quick picks/Because tras publicar deja la demanda | Arreglar: registrar el resultado de lo publicado |
| R2-H9 baja | Se reserva antes de comprobar metadatos | Arreglar |
| R2-H10 baja | El bucle registra sólo el tipo de la excepción | Arreglar con `exc_info` donde el mensaje no lleve nombres |
| R2-H5 media-baja | `RateLimited` tragado en `matching/resolver.py` (M20) reinicia la racha | **Anotado** en `improvements.md`: es código compartido con la ruta interactiva |
| R2-H8 baja | R0 `resolved` no sigue fusiones | **Anotado**; DM-50 ya acepta que la regeneración lo corrija |

### F3 — Bucle de señales y cachés

| Id | Hallazgo | Decisión |
|---|---|---|
| R3-M1 media | Sin cuota por categoría (ADR-0014: `graph` 20 MB, `charts` 5 MB) | Arreglar: cuotas por categoría además del tope global |
| R3-M2 media | Lo privado cuenta para los 40 MB y nunca se desaloja | Arreglar: el umbral de desalojo cuenta sólo lo desalojable; aviso en el log si lo privado pasa del tope |
| A-B1 baja | `parse_track_duration` puede lanzar `OverflowError` con un entero enorme | Arreglar |
| A-B2 baja | La prueba de métodos prohibidos se elude concatenando | Arreglar: comprobar `READ_METHODS` |
| R3-B1 baja | Las duraciones de etiqueta no sustituyen filas vencidas | Arreglar |
| R3-B4 baja | Sin `@attr.artist` no hay guarda DM-31 en top tracks | Arreglar: contrastar `artist.name` de las filas |

### F4 — Permisos (0047)

| Id | Hallazgo | Decisión |
|---|---|---|
| A-2 baja-media | Worker con `UPDATE` sobre `track_recording`, `artwork`, `artwork_source` sin usarlo; `SELECT` de tabla entera en `artwork*`; `INSERT, DELETE` sobre `ytm_background_budget` | Arreglar: sólo `INSERT` (+ `SELECT` por columnas), `SELECT, UPDATE` en el presupuesto; la prueba de esquema fija el techo |
| A-3 baja | API con `SELECT` entero sobre `mix_generation_state` sin leerla | Arreglar: `SELECT (user_id), DELETE` |
| A-4 doc | El comentario de la 0047 dice «nunca sobre las privadas» y el worker escribe mixes | Corregir el comentario y ADR-0036 p15 |

### F5 — API y órdenes

| Id | Hallazgo | Decisión |
|---|---|---|
| R4-M1 / A-1 media | `purge-data` dice que conserva los vínculos y los borra; faltan recuentos | Arreglar |
| R4-M2 media | `generate` se salta la readiness | Arreglar: exige motor `ready` y vínculo `linked` |
| R4-B1 baja | `generate` con demanda `none` dice que hay turno | Arreglar: avisar |
| R4-B2 baja | `show`: `no_duration` y `null` miden lo mismo | Arreglar |
| R4-B4 baja | Un vínculo creado durante la purga sobrevive | Arreglar: bloquear la tabla en la purga |
| `ensure_state` | Sin llamadas | Quitar |

### F6 — Cliente

| Id | Hallazgo | Decisión |
|---|---|---|
| C-M1 media | Un fallo al abrir un mix queda fijo | Arreglar: reintento al reabrir / botón |
| C-M2 media | Mixes y recomendaciones se piden en cada cambio de `SessionState` | Arreglar: `select` de (url, `user.id`) |
| C-B1 | `ref` antes de `mounted` | Arreglar |
| C-B2 | La tarjeta de espera parpadea al cargar | Arreglar |
| C-B3 | Sin `scope` se pierde el aviso | Arreglar |
| C-B5 | Mix vacío dice «playlist»; «Made for » sin nombre | Arreglar |
| C-B6 | Textos dependen del nombre del enum | Arreglar |
| C-dead | Ramas `artist/genre/radio`, `attributionText`, comentario desfasado | Quitar |
| C-B4 | «New» no sale en escritorio | **Al owner** en el paquete (no hay diseño) |
| HTML | Tarjeta de escritorio con medidas de móvil; cabecera de mix sin duración | **Al owner** en el paquete |

## Para el owner (no son arreglos)

- **Privacidad por inferencia (A-H2):** las pistas que los mixes dan de alta aparecen en el catálogo compartido. En una instancia de 2-3 usuarios, otro puede deducir gustos. D-03 lo acepta para los clics; aquí es automático y en volumen.
- **Contabilidad de YouTube Music (A-H1):** una ficha cubre una resolución (2-3 llamadas). Es lo que dice §7.2.
- La cabecera del mix sin duración total y «New» en escritorio.

## Re-revisión y re-auditoría de los arreglos (2026-11-03)

Diff: `e30504f1..b6fae2f8` (F1a-F7, N-1).

| Vuelta | Revisión | Auditoría |
|---|---|---|
| 1.ª | **Bloquea**: las cuotas congelaban la lectura sin desalojar (→ F7) | **Bloquea**: N-1, la purga con `SHARE ROW EXCLUSIVE` no frenaba los `FOR SHARE` y se interbloqueaba con `unlink` (→ `EXCLUSIVE`, `b6f1927e`); N-2 recuentos |
| 2.ª | **PASS** con O1-O3 | **PASS** (N-1, N-2 cerrados) con LOW-1 e INFO-1 |

| Id | Hallazgo | Decisión |
|---|---|---|
| O1 baja | Al agotarse una regeneración se aplazan todos los mixes vencidos, también los que no se planificaron | **Se mantiene** tras probarlo: aplazar sólo lo planificado (`937449fa`) lo bloqueó la 3.ª revisión (M-1). `planned` sale de los grupos y no de las filas de `mix`, así que un mix que el plan ya no contiene (un slot de Daily que desaparece, o un usuario sin grupos) no se aplazaba nunca y se promovía en cada vuelta del worker. Revertido; el coste del original es que un mix que vence durante una regeneración agotada espera hasta 24 h más |
| O2 / INFO-1 | El texto de `PurgeLockTimeout` no orienta al operador | Arreglar: texto neutro |
| O3 | El tope de tiempo del turno reutiliza `attempt_limit` | **Se mantiene**: el operador ve lo mismo («no se terminó»), anotado |
| LOW-1 baja | Tres `INSERT ... SELECT` leen `lastfm_link` sin bloqueo y pueden dejar filas vacías de estado tras una purga | Arreglar: `FOR SHARE` del vínculo |

Batería de integración completa sobre `b6fae2f8`: 2213 passed, 1 skipped, los 8 trozos con salida 0.

**3.ª vuelta, sobre `937449fa`:** auditoría PASS (LOW-1 cerrado; el worker tiene el `UPDATE` de columna sobre `lastfm_link`
que exige `FOR SHARE`, 0045). Revisión BLOQUEA por M-1, la regresión de O1 descrita arriba: O1 se revierte y quedan LOW-1 y O2.
Observaciones aceptadas: `_ENSURE_SYNC_ROWS` bloquea en `FOR SHARE` todas las filas `linked` en cada reclamo (barato con 2-3
usuarios; con más, crear sólo las que falten antes de bloquear); `PostgresGenerationStateStore.request_initial` sólo lo usan las
pruebas, y el evaluador llama a la función del módulo dentro de su transacción con el vínculo bloqueado.

**4.ª vuelta, sobre `8a58e7f3` (lo que se entrega):** revisión de confirmación PASS: el revert de O1 es completo y no entra nada
nuevo. La auditoría cubre este diff sin repetirse: `b6fae2f8..8a58e7f3` es `b6fae2f8..937449fa` (auditado PASS) menos O1, y los
ficheros de O1 vuelven byte a byte a `b6fae2f8` (auditado PASS en la 2.ª vuelta). La 0047 que queda inmutable es la de `a7104749`
(F4, auditada).

**5.ª vuelta, `66c7833c` (fallo hallado al reconstruir el servidor del owner):** el turno real caía con `AttributeError`:
`LazyCatalogProvider` no delegaba `duration_of`, que el comparador pide cuando un resultado llega sin duración. Las pruebas no lo
veían porque usan proveedores falsos. Arreglo con prueba que exige todo el protocolo. Revisión PASS; auditoría PASS. Notas de la
auditoría: una ficha cubre hasta `keep_candidates` (5) llamadas `duration_of` además de la búsqueda y los detalles; y
`_fill_missing_durations` traga `RateLimited` (misma familia que R2-H5, improvements §45).

**6.ª vuelta, `11434667` (hallado midiendo el servidor del owner):** un Daily publicado llegó a 6 pistas de un artista con tope 3.
Cada turno replanifica y `append` añadía lo que faltaba sin contar los artistas ya publicados. Arreglo: `append` aplica el tope
contando lo publicado. Revisión PASS; auditoría PASS. Anotado en improvements §45: el plan no conoce el tope de lo publicado (M1,
un mix puede quedarse corto hasta la regeneración; M2, alguna resolución gastada en balde) y la selección cuenta por clave de
Last.fm, que en casos raros puede no coincidir con el artista del catálogo.

**7.ª vuelta, `d46a5138`, `74020b8d`, `c12b815d` (hallado midiendo):** con los cuatro mixes del owner a 25, la demanda inicial
siguió abierta de 14:12 a 16:07 (unos 20 turnos agotando su tiempo, ~80-90 resoluciones/h) porque `decide_turn_end` medía el plan
del turno y no lo publicado; se cerró sola al quedar decididos todos los candidatos. Arreglo: `MixProgress.full` y
`is_settled`. La revisión bloqueó por B1 (DM-63 contaba los mixes asentados) y B2 (la precarga de duraciones y `show` no omitían
los asentados); arreglados. Re-revisión PASS; auditorías PASS (sólo bajan las llamadas a Last.fm y YouTube Music). Anotado L5:
el turno toma `now` dos veces (cola y final); la ventana es estrecha y cae del lado conservador.
