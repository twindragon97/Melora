# M19 · Revisión y auditoría del código

Registro de los informes de `code-reviewer` y `security-auditor` sobre el código de M19
(el diseño está en `m19-design-review.md`). Cada entrada dice sobre qué diff se hizo, el
veredicto y qué se decidió con cada hallazgo. Por `.claude/rules/milestone-gates.md`, todo
código escrito después de una entrada vuelve a pasar por revisión y auditoría.

## R1 · 0033 + 0034 (2026-10-21)

**Diff:** `aa38499` (0033) y `df0f525` (0034). **Revisión: PASS**, sin bloqueantes ni
importantes. **Auditoría: PASS**, sin escalada de privilegios confirmada.

| id | origen | hallazgo | decisión |
|---|---|---|---|
| A-H3 | auditoría (baja) | `LISTEN` no tiene control de privilegios: `melora_worker` podía escuchar `melora_downloads` y aprender, por el uuid del payload, quién pidió cada job | **Arreglado**: payload vacío y la API compara versiones de los conectados (ADR-0027, enmienda del 2026-10-21) |
| A-H2 | auditoría (baja/media) | cualquier rol puede fijar el memo `melora.dv_lock` y saltarse la clave 10 | **Arreglado**: la clave 10 se pide siempre. El memo por usuario se queda (aceptado: sólo retrasa ≤ 30 s a ese usuario y exige un rol interno comprometido) |
| A-H1 | auditoría (media, condicionada) | un rol interno comprometido puede retener la clave 10 y abortar todos los `COMMIT` de descargas | Límite aceptado; `improvements.md` §28.1 (exige `ALTER ROLE` y medir antes) |
| A-H4 / R-m2 | ambos (baja) | reasignar el dueño de una fila sólo avisa al nuevo | Sin camino hoy; `improvements.md` §28.3 |
| A-nota | auditoría | borrar la fila del contador de un usuario vivo le apaga el tiempo real | Sólo se borra al eliminar la cuenta (`identity/user_deletion.py`); `improvements.md` §28.4 |
| R-m1 | revisión | terminales escritos a mano en 0034 | `improvements.md` §28.2 |
| R-m3 | revisión | avisa aunque el `UPDATE` no toque fila | **Arreglado** con A-H3 (`IF FOUND`) |
| R-m4 | revisión | los memos por usuario se acumulan en la sesión (hasta nº de usuarios) | Aceptado, no es defecto |
| R-gaps | revisión | sin prueba: `paused` al terminar, `fulfilled` nunca, item cuyo lote se borra en cascada, INSERT de job sin solicitante | Pieza S1b-IT parte D |

**Re-revisión del arreglo (`bb248f5`): PASS.** Orden correcto; las pruebas siguen
comprobando a quién se subió por el contador; la prueba de A-H2 detecta la regresión.
Menores: la rama `IF FOUND` no tiene prueba (provocar la carrera es caro; anotado para
S1b-IT parte D si sale barato) y las aserciones de avisos ya no filtran por usuario, así que
una batería en paralelo sobre `melora_ci` las haría intermitentes (hoy va en serie).

**Re-auditoría del arreglo (`bb248f5`): PASS.**

| id | hallazgo | decisión |
|---|---|---|
| RA-C1 | se editó 0033 en sitio: una base ya migrada a 0033 conservaría la función vieja | No aplica: medido el 2026-10-21, la base de desarrollo está en `0032_bulk_download` y 0033/0034 sólo existen en `melora_ci`, que la batería rehace desde `base`. **0033 no ha salido de desarrollo.** Si alguna vez una base llega a 0033 con la función vieja, `downgrade 0032` + `upgrade head` |
| RA-H1 | (baja) el memo por usuario deja en la sesión del worker un oráculo: `current_setting('melora.dv_<uuid>', true)` dice si un commit suyo subió a ese uuid; sólo sirve con el uuid ya filtrado por otro lado (el worker no ve ninguna tabla con uuid de usuario) | Aceptado con A-H2. Alternativa sin estado de sesión (`WHERE xmin <> pg_current_xact_id()`) anotada; ojo con los `SAVEPOINT` antes de elegirla |
| RA-H2 | el `pg_notify` de progreso de S5 debe auditarse igual | Va en el encargo y la auditoría de S5 |

## R3 · Cliente C3a–C4d (2026-10-21)

**Diff:** `85dffc7~1..7a42789 -- MeloraClient/lib`. **Revisión: BLOCK** (1 bloqueante, 3
importantes).

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| B1 | bloq. | un solo suelo: una lectura parcial (resumen del badge, foto REST sin lotes) lo sube y descarta deltas de filas/lotes que nada repone | **Suelo por faceta** (filas, lotes, resumen); spec §3 reglas 1/4/6 enmendadas. Encargo C4e |
| I1 | imp. | la foto REST pisa el progreso de memoria (sin `progress_seq`, % de la base) ⇒ la barra retrocede cada 30 s | Encargo propio tras C4e (spec §3 regla 4) |
| I2 | imp. | las filas de listas no usan `determinateProgress` (sin fase): barra llena y quieta en validación | Encargo propio |
| I3 | imp. | una lectura de filas descartada no programa relectura y la pantalla pasa a vacía | Con C4e |
| M1 | menor | orden de filas: las nuevas del canal van al final hasta la siguiente foto | Anotado para C5 (clave de orden estable) |
| M2 | menor | lotes viejos del canal fijan 2 s sin canal | Aceptado (coste) |
| M3 | menor | backoff (20 s) menor que la cadencia sana (30 s) | Con I2 |
| M4 | menor | sondeo doble filas+resumen con Downloads abierta | C8 |
| M5 | menor | barra animada: layout por fotograma; no respeta `disableAnimations` | Con I2 |
| M6/M7 | menor | comentario desplazado en `app_strings.dart`; orden de imports en `mobile_shell.dart` | Con I2 |
| M8 | aviso | `applySnapshot` vacía `departed` a menudo | C5 debe contar con ello |

**Re-revisión de C4e–C4g (`8410ead~1..93d4a4c`): PASS.** B1, I1, I2 (parcial) e I3 cerrados.

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| RR-I1 | imp. | el esqueleto de Downloads depende de `isLoaded` del controlador; con lecturas descartadas se queda 30 s con el almacén lleno | Encargo C4h |
| RR-M1 | aviso | **`applyActionResponse` no tiene llamadores**: las respuestas de descargar, cancelar y lote no pasan por el almacén, así que la protección de E2 (foto v10 tras cancelar v11) está probada pero no conectada | Encargo propio (C4i) tras C4h; es el criterio heredado de M14 |
| RR-M2 | menor | las filas de playlist/Liked/álbum toman `download_progress` sin fase: barra llena y quieta en validación | Criterio de C5 (superponer con `downloadProgressOfRow`) |
| RR-M3 | menor | la cifra «NN%» no pasa por el criterio de fase | C4h |
| RR-M4 | menor | relectura con sondeo desactivado; `_hasRereadAfterDiscard` sin reiniciar con error/`refresh()` | C4h |
| RR-M5 | aviso | un cambio de fase sin `progress_seq` nuevo queda tapado (cliente y proyección) | Encargo de S5: NOTIFY con seq nuevo en cada cambio de fase |
| RR-M6 | residual | con la memoria de la API fría, la foto REST (seq nulo) no gana a un seq conocido hasta el siguiente NOTIFY | Aceptado (regla 5) |

## R5 · Re-revisión del cliente C4h–C4i2 (2026-10-21)

**Diff:** `8c66319~1..0f242f1 -- MeloraClient/lib`. **Revisión: BLOCK.** Todas las acciones
pasan por el almacén; la guarda por usuario cubre las respuestas tardías; nada recalcula
`row_state`.

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| R5-B1 | media, bloq. | C4h usa `rowsFloor != null` como «hay filas», y desde C4i1 una acción pone el suelo sin filas ⇒ «no tienes descargas» recién pedida una descarga | Indicador propio «filas cargadas por foto o delta»; spec §3 regla 1 enmendada. Encargo C4j |
| R5-M1 | media | cancelar lote sólo sube lotes, y el servidor retira las filas del usuario ⇒ una lectura vieja las resucita | Cancelar lote sube lotes **y filas** (spec enmendada). C4j |
| R5-M2 | media | arneses de prueba de C4i2 sin aislar el canal real; la prueba «sin version» es débil | C4j |
| R5-L1 | baja | salir de la pantalla antes de la respuesta impide subir el suelo | Subir antes de la guarda de `mounted`. C4j |
| R5-L2 | baja | cambiar de pista corta la subida del suelo en picks | Guarda sólo de usuario. C4j |
| R5-L3 | baja | el `wire` de un lote desnudo lleva `version` | Aceptado (inocuo) |
| R5-L4 | baja | `desktopDownloadMeta` vacío pinta un `Text` vacío | Aceptado (cosmético) |

**Re-revisión de C4j (`354f776`): PASS.** R5-B1, M1, M2, L1 y L2 cerrados. Pendientes bajos:
un delta sin foto previa marca «filas cargadas» (se hará que sólo cuente con foto previa en la
próxima pieza de cliente) y falta una prueba de widget de R5-L1 en `detail_scaffold`.

## R7 · Auditoría del cliente C1–C4j (2026-10-21)

**Diff:** `df0f525~3..354f776 -- MeloraClient/lib`. **Auditoría: PASS**, sin High ni Medium.
Token sólo en cabecera; sin redirecciones con credencial; un refresco compartido; `superseded`
sin ping-pong; aislamiento entre cuentas correcto en almacén, canal y respuestas tardías.

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| A7-L1 | baja | parser SSE y cuerpo del 401 sin tope de tamaño: un servidor o proxy averiado agota la memoria | **Arreglar**: 64 KiB por línea, 1 MiB por evento, 16 KiB en `_decodeErrorBody` |
| A7-L2 | baja | eventos inválidos registrados con extracto de su contenido (`FormatException.toString()`) | **Arreglar**: sólo nombre del evento y tipo del error |
| A7-L3 | baja | un 401 ilegible en `/events` (proxy, cancelación) cierra la sesión sin que el usuario haga nada | **Arreglar**: en el canal, un 401 sin código legible es transitorio |
| A7-H1 | hipótesis | el backoff vuelve a cero en cada `hello`: un servidor averiado mantiene reconexiones cada ~1 s (y rotaciones) | **Arreglar**: reiniciar sólo tras `kRealtimeHealthyAfter` de canal sano |
| A7-H2 | hipótesis | `Retry-After` sin tope | **Arreglar**: tope de 300 s |
| A7-H3 | info | guardas por id de usuario, no por servidor | Aceptado (UUID) |
| A7-n | robustez | `fromJson` de filas dentro de `_onEvent` sin `try` | **Arreglar**: descartar el evento sin eco |

Todo en un encargo de cliente tras C5.

## R6 · Servidor S5, S6a, S6b (2026-10-21)

**Auditoría: PASS** con condiciones. **Revisión: PASS**; coincide en SA-4 (M1 ping periódico,
M2 `close(timeout)` + `terminate()`), añade L1 (`stop_realtime` sólo absorbe `CancelledError`:
un fallo de una tarea corta el resto del apagado) y L2 (= SA-2, comentario). Las cuatro van en
el encargo S6c.

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| SA-1 | baja | un rol con `CONNECT` puede fijar en la caché un progreso falso con `(a, s)` máximos que nada sustituye | **Criterio de S7a**: servir de la caché sólo si el dueño es el usuario, `state = downloading` y `attempt_no` coincide con el de la base; recortar `bytes_done ≤ bytes_total` y nunca por debajo de lo persistido; con prueba |
| SA-2 | baja | llenar la cola de NOTIFY hace fallar los `COMMIT` con aviso (ya pasaba con 0033/0034); el comentario de `worker.py` dice que el aviso de cierre no puede abortar | Corregir el comentario; el resto es `improvements.md` §28.1 (`ALTER ROLE … idle_in_transaction_session_timeout`) |
| SA-3 | baja | avisos falsos y reconexiones forzadas cuestan CPU y relecturas | **Criterio de S8**: agrupar `on_downloads_changed`/`on_reconnect` antes de releer |
| SA-4 | info | sin keepalive, una conexión medio abierta deja al listener esperando para siempre; `close()` sin plazo puede alargar el apagado | Arreglo pequeño junto a SA-2 |

## R4 · Servidor S3b, S4, S3a1, S3a2, S3c (2026-10-21)

**Diff:** `16bf567~1..149b55f -- MeloraServer/src`. **Revisión: PASS. Auditoría: PASS.** Sin
`FOR SHARE` ni E/S externa dentro de ninguna `versioned_read` (bajando a las funciones
llamadas); nunca dos conexiones a la vez; versión de las acciones leída tras el `COMMIT`; sin
oráculos (D-83, 404 de lotes, 404/409/422 de matching, 202 uniforme); `version` sólo en la raíz.
La integración de playlist contra Postgres real (`test_playlist_routes`) pasó en S3a1.

| id | origen | hallazgo | decisión |
|---|---|---|---|
| R4-m1 | revisión | un fallo de base al leer la versión de `POST /me/downloads` en `already_in_pool` da 500, no 503 (`ensured_availability_response` fuera del `try`) | Arreglo tras S5 |
| R4-m2 | revisión | código muerto: parámetro `acquisition_service` de `build_catalog_router` y método `read_own_track_acquisition_states` sin llamadores; docstring desactualizado | Arreglo tras S5 |
| R4-m3 | revisión | `on_your_server` del artista externo se lee fuera de la foto versionada | Aceptado: dirección segura (versión ≤ estado) y la spec sólo exige `top_tracks` |
| R4-n1 | revisión | en búsqueda e historial, `user_state` y la lectura local van dentro de la transacción | Aceptado: lecturas puras, ahorran una conexión |
| R4-n2 | revisión | el historial pasa de 1 a 2 conexiones secuenciales | Aceptado (el resto baja) |
| R4-A1 | auditoría (baja) | la búsqueda llama al proveedor antes de la base: si la base falla, se gasta cupo propio y responde 503 | Aceptado: el limitador por usuario lo acota |
| R4-A2 | auditoría (info) | tras un 202 uniforme, los cambios de un job ajeno ya en marcha suben la versión enseguida | Misma clase que A2-H1, aceptado |

## R2 · S2a + S2b (2026-10-21)

**Diff:** commits «M19 S2a» y «M19 S2b» (`versioned_read`, `service.py`, `bulk_reader.py`,
rutas de descargas y lotes). **Revisión: PASS**, sin bloqueantes ni importantes. Cliente
instalado de M14 comprobado compatible (`/{id}` de lotes ya era `{"bulk": …}`).

| id | hallazgo | decisión |
|---|---|---|
| R2-m1 | el docstring de `versioned_read` no avisa de que dentro no cabe E/S externa ni `FOR SHARE` (la transacción es `READ ONLY`) | Se añade antes de S3 |
| R2-m2 | el comentario dice «versión ≤ estado»; con `REPEATABLE READ` son de la misma foto | Se corrige con R2-m1 |
| R2-m3 | la prueba de `versioned_read` sólo afirma `version >= 0` | Se refuerza en S2-IT |
| R2-m4 | cada GET paga ~3 idas y vueltas más | Aceptado |

**Auditoría de S2a + S2b (`736f74e`, `6fdb3d3`): PASS**, sin vulnerabilidades. Aislamiento
por `session.user_id` en todas las lecturas; sin oráculo de existencia en `/{id}` de lotes;
errores genéricos; la conexión se libera antes de cargar metadatos.

| id | hallazgo | decisión |
|---|---|---|
| A2-H1 | la versión sube también por `attempts` y `failure_class`, que no salen en el cuerpo: delata el ritmo de reintentos del worker | Aceptado (ritmo interno, no actividad de otro usuario; avisar de reintentos es lo que se quiere) |
| A2-H2 | `/me/bulk-downloads` sólo pide sesión y ahora lleva la versión, que también cuenta los jobs sueltos | Aceptado: datos propios, asimetría de M14 hecha a propósito para poder cancelar lotes sin `downloads.request` |
