# M14 — Revisión y auditoría del servidor (R1/R2, 2026-10-20)

Diff revisado: `git diff c12062c..HEAD -- MeloraServer/src` (S1–S8b). Tres revisiones
(`code-reviewer`: R1a servicio y store, R1b drenador, R1c proyección y rutas) y una
auditoría (`security-auditor`: R2a). Las tres revisiones dieron **BLOCK**; la auditoría,
**PASS con hallazgos** (nada crítico ni alto; aislamiento, IDOR y validación correctos).

El cliente se revisa y audita aparte, cuando C2/C3 estén hechos.

## Bloqueante

| id | hallazgo | decisión |
|---|---|---|
| R1c-B1 | `GET /me/downloads` devuelve filas con `job_id`/`track_id` nulos y fallidas: el parser del cliente v4 instalado exige ambos y rompe la lista entera (y con ella el Cancel por pista). | El `GET /me/downloads` por defecto vuelve a ser **exactamente** el anterior (sólo jobs vivos). La vista completa de M14 se sirve en **`?view=rows`**, que pide el cliente nuevo (C2). |

## Altos

| id | hallazgo | decisión |
|---|---|---|
| R1c-H1 / R1b-H1 | Un lote con sólo items `needs_pick` se da por terminado: las listas emiten `active_bulk: null` (vuelve «Download all» y un toque crea otro lote), y si luego se confirma la identidad el item admitido queda `active` para siempre (asentar y la cola sólo miran lotes `active`). | **Una sola definición de «lote vivo»**: hay algún item `deferred`, `needs_pick`, o `active` con job no terminal. La usan el drenador (lote ocioso), `create_bulk` (unirse/asentar) y las listas. Un lote con elecciones pendientes sigue `active` hasta que se resuelven o caducan (`pick_dismissed`). |
| R1a-H1 / R1a-L3 | Asentar un lote deja colgados sus items `active` con job terminal o purgado (`job_id` nulo): nadie vuelve a mirarlos. | Al asentar un lote, en la misma transacción, sus items `active` con job terminal pasan a `fulfilled`/`failed(previous_failure)` y los de job purgado a `failed`. Y `list_settleable_items` mira lotes no cancelados. |
| R1b-H2 | El tope diario no es atómico contra un clic concurrente: el clic cuenta y audita sin la clave 5. | La transacción de escritura del clic toma la clave 5 del usuario como primera sentencia antes de contar y materializar. |
| R1b-H3 | Usuarios con la cuota llena gastan todo el presupuesto de cada turno: inanición total del resto. | Cursor rotatorio entre turnos y un usuario con cuota llena se salta sin gastar presupuesto. |
| R1c-H2 | La precedencia difiere entre filas de lista y `/me/downloads`; `awaiting_pick` no se mapea igual. | Una sola precedencia ordenada que importan los dos módulos (la de S7a: pick propio > job propio > diferido `matching` > diferido `queued` > fallo), y `AWAITING_PICK` ⇒ `needs_pick` en los dos. |

## Medios

| id | hallazgo | decisión |
|---|---|---|
| R2a-M1 / R1b-M1 / R2a-L3 | Un item con un error inesperado, o de base de datos tras llamar al proveedor, se reintenta en cada turno sin contar intentos (y repite llamadas al proveedor); uno no clasificado aborta el turno entero, siempre el mismo. | Captura por item de todo lo demás ⇒ `_schedule_retry` (acaba en `failed(provider_exhausted)`); los pasos asentar/revisar/terminar también por item. |
| R1b-M2 / R2a-L2 | La transacción de la clave 9 dura el turno entero (minutos): bloquea migraciones y es *idle in transaction*. | Clave 9 como lock **de sesión** (`pg_try_advisory_lock`) en la conexión dedicada, lecturas cortas, desbloqueo en `finally`. Se actualiza `advisory-lock-keys.md`. |
| R1b-M3 | `RateLimited` no enfría entre turnos. | `halted_until` con enfriamiento exponencial; los items de proveedor se saltan hasta entonces. |
| R2a-M2 | Liked sin techo de tamaño; `list_needs_pick_items` sin `LIMIT`. | Techo de lote **10 000** (igual que `MAX_ITEMS_PER_PLAYLIST` y que el límite de descargas por dispositivo de Spotify). Liked por encima: la foto toma las 10 000 más recientes (orden visible). Decisión propia, revisable; desviación del paquete. `list_needs_pick_items` con `LIMIT` y reparto por usuario. |
| R1a-M1 | Dos `create_bulk` de usuarios distintos con órdenes cruzados se interbloquean al crear jobs. | **Reintento** de la transacción entera ante SQLSTATE 40P01 (2 reintentos con espera aleatoria). Se descartó admitir por `track_id` porque rompe el orden visible de admisión bajo cuota (§3.6). |
| R1a-M2 | `preview` de una playlist falla (`FOR SHARE` en transacción de sólo lectura). | Lectura de la playlist sin bloqueo en `preview`. |
| R1a-M3 | El `SET LOCAL lock_timeout` de `get_playlist` se arrastra al lote entero y el `FOR SHARE` bloquea editar la playlist durante el lote. | La foto de la playlist en su propia transacción corta, como el álbum. |
| R1c-M2 | `cancelled` del resumen se suma encima del estado de la fila (puede pasar de `total`). | `cancelled` sólo cuenta filas que hoy están `not_available`. |
| R1c-M3 | Liked proyecta todos los «me gusta» en cada página con un parámetro por id (límite de asyncpg). | Arrays (`= ANY(:ids)`) en los cargadores. |

## Bajos

| id | hallazgo | decisión |
|---|---|---|
| R2a-L1 | El camino de identidad no re-comprueba el permiso tras la llamada al proveedor. | Re-comprobación dentro de `_admit_in_own_transaction` tras `lock_item`. |
| R1b-L1 / R1a-L4 | Colisión en `assign_track` ⇒ `fulfilled` sin mirar al hermano. | Se mira el estado del hermano; `fulfilled` sólo si está vivo o cumplido, si no se admite sin asignar. |
| R1b-L3 | `attempts` compartido entre materialización e identidad. | Se reinicia al asignar la pista. |
| R1a-L1 | `withdraw_request` cancela items aunque no retire nada. | Los items sólo se cancelan si se retiró la solicitud. |
| R1a-L2 | `item_count` cuenta pistas borradas entre la foto y la admisión. | `item_count` = entradas que sobreviven. |
| R1a-L5 | Docstring de `user_has_other_live_item_on_job` y ADR-0005 L92 desfasados. | Se corrigen. |

## Aceptados sin cambio (a `docs/improvements.md` o documentados)

- R1c-M1: el resumen del lote lee el estado global del job y no la pausa propia. Nada escribe
  `paused` hasta M15; se anota para M15.
- R1b-L2: el camino «ya mapeado» no gasta tope ni audita. Coherente con §3.1 («no gasta tope»)
  y con D-150 (la pista ya es visible para el usuario, R2a-Q4).
- R1b-L4: un hilo del proveedor que agota el plazo sigue vivo; se documenta.
- R2a-L4: sin tope de lotes activos por usuario; la cuota acota los jobs. Mejora.
- R1c-L2: un item cuyo job acaba `cancelled` se proyecta `failed`; se documenta.
- Las sumas del resumen de lote pueden quedarse por debajo de `total` con jobs purgados; se documenta.

## Piezas de arreglo (una por encargo, servidor en secuencia)

- **F1** vida del lote y asentado (R1c-H1, R1b-H1, R1a-H1, R1a-L3, R1a-L1, R1a-L5, `LIMIT` de needs_pick).
- **F2** resiliencia del drenador (R2a-M1, R1b-M1, R1b-H3, R1b-M3, R2a-L1, R1b-L1, R1b-L3).
- **F3** locks y tope (R1b-H2, R1b-M2).
- **F4** servicio (R1a-M1, R1a-M2, R1a-M3, R1a-L2, techo de 10 000).
- **F5** proyección y `/me/downloads` (R1c-B1, R1c-H2, R1c-M2, R1c-M3, R1c-L1).
- **F-IT** regresiones de integración de F1–F5.
- **R1'/R2'** revisión y auditoría del diff de los arreglos.

# Cliente (R1d datos/estado, R1e UI, R2b auditoría; 2026-10-20)

Diff: `git diff 163d5b3..HEAD -- MeloraClient/lib`. R1d **PASS**, R1e **BLOCK** (dos medios),
R2b **PASS** (sólo bajos).

| id | hallazgo | decisión / pieza |
|---|---|---|
| R1e-M1 / R2b-L2 | Sin guarda en vuelo en «Download all»/«Cancel download»: doble toque ⇒ dos peticiones (dos diálogos D-219 en álbum externo). | CF1: botón con estado en vuelo. |
| R1e-M2 | Artista de catálogo muestra un «Download all» deshabilitado (D-221 pide ninguno); el flag del servidor se ignora. | CF1: el botón exige `supportsBulkDownload` y `bulkSource`. |
| R1e-L1 | Liked y álbum externo fijan el flag en el cliente. | CF1: se lee del servidor. |
| R1e-L2 | El badge no cuenta `matching` y el grupo Queued sí. | **Decisión**: el badge suma `matching` (coherencia con la pantalla). CF1. |
| R1e-L3 | Try again/Cancel de Downloads fallan en silencio. | CF1: toast y guarda. |
| R1e-L4 | Píldora Choose sin `resolutionId` en móvil. | CF1. |
| R1e-L5 | «0%» en escritorio sin porcentaje. | CF1. |
| R2b-L3 | Start/cancel no comprueban el usuario tras los `await`. | CF1. |
| R1e-6a | En móvil «Cancel download» es un ✕ (texto sólo en tooltip). | Aceptado: el prototipo móvil es un cuadrado de 50 px con ⤓; desviación del paquete. |
| R1d-M1 | `domain/track_list.dart` importa `data/api` (y con él dio y Riverpod). | CF2: tipos de lote a `lib/domain/bulk.dart` + prueba de arquitectura. |
| R1d-L1 / R2b-info | `refresh()` puede quedar pisado por un sondeo anterior. | CF2: número de lectura. |
| R1d-L2 | Dos clases `DownloadSummaryResponse`. | CF2: renombrar la de `view=summary`. |
| R1d-L3 / R2b-L4 | `ExternalAlbumBulk` no está atado al usuario. | CF2. |
| R1d-L4 | Una lista de lotes falla entera por un item ilegible. | CF2: se salta el item. |
| R2b-L1 | `jobId` sin codificar en la ruta de cancelar. | CF2: `Uri.encodeComponent`. |

# Re-revisión y re-auditoría de los arreglos del servidor (F0–F5; 2026-10-20)

R1'a (drenador y locks) **BLOCK**; R1'b (servicio y proyección) **PASS**; R2'a **PASS con
hallazgos**. Todos los ids de la primera ronda quedan arreglados salvo los que siguen.

| id | hallazgo | decisión / pieza |
|---|---|---|
| R1'a-N1 (alto) | Un 429 en el camino de identidad no frena el drenador: `resolver.py` convierte `RateLimited` en `TRANSIENT_FAILURE`, se cuenta como intento y además **reinicia** el enfriamiento. | F6a: `RequestedResolution` lleva la señal de límite; `_identify` llama a `_halt_provider()`; los contadores sólo se reinician con éxito real. |
| R1'a-N2 (alto) | El aplazamiento por colisión con un hermano fallido se repite cada 60 s para siempre (no cuenta intento, nunca llega a identidad) y el lote no termina. | F6a: si el hermano está fallido y la admisión difiere por identidad o pide elección, el item hereda el fallo del hermano; sólo `deferred(quota)` sigue esperando sin contar. |
| R1'a-N3 (medio) | `_schedule_retry` no cuenta intentos de un `needs_pick` listo que falla siempre. | F6a: se cuentan también desde `needs_pick`. |
| R2'a-N1 (medio) | La ventana de `list_needs_pick_items` (500, 100 por usuario) se llena de elecciones pendientes antiguas y las ya resueltas de otros no se revisan nunca. | F6b: la consulta sólo trae items accionables (resolución ≠ `needs_choice` o identidad ya confirmada). |
| R1'b-M1 (medio) | `active_bulk` puede apuntar a un lote guardado `finished` que cancelar y crear no tratan como vivo. | F6b: `active_bulk` sólo para lotes guardados `active` y vivos; `mark_bulk_finished` re-comprueba la vida en su `WHERE`; admitir un `needs_pick` de un lote terminado lo **reabre**. |
| R1'a-N5 (bajo) | El cursor rotatorio vuelve a la cabeza si el último servido no tiene candidatos. | F6b. |
| R1'a-N6 (bajo) | Una cancelación durante el unlock de la clave 9 se salta `invalidate()`. | F6b: `except BaseException`, invalidar y relanzar. |
| R1'a-N4 / R2'a-N2 | Ritmo, enfriamiento y cursor viven en memoria del proceso: con varias réplicas de `api` no se comparten. | **Decisión**: Melora despliega **una sola réplica de `api`** (compose actual). Se documenta como restricción en §3.4 y en los comentarios; compartirlo en BD queda en `improvements.md`. |
| R2'a-N3 | Un lote grande sostiene bloqueos y el reintento lo repite hasta 3 veces. | Aceptado: acotado por el techo de 10 000 y el limitador. |
| R1'a-N7 / R2'a-N4 / R1'b-L2 | Etiqueta `provider_exhausted` para errores de BD; foto de playlist fuera de la transacción; cancelación al apagar. | Aceptados y documentados. |
| R1'b-L1 | La fila de R1a-M1 decía «orden por `track_id`». | Corregida arriba. |

# Revisión y auditoría de F6a+F6b (2026-10-20)

Diff `12b28a1..44fcbad -- MeloraServer/src`. Revisión **PASS**, auditoría **PASS**: los siete
ids de la tabla anterior quedan cerrados. Los bajos que aparecen (freno reiniciado por
respuestas sin proveedor, backoff de `needs_pick`, carrera reabrir/crear, docstring de
`mark_bulk_finished`) van a `docs/improvements.md` §27 (2-5): ninguno es bloqueante y la
regla del proyecto deja las mejoras para el final.

# Revisión y auditoría de CF5 y de las pruebas F-IT (2026-10-20)

`6e504d6..21eda10 -- MeloraClient` (CF5): revisión **PASS**, auditoría **PASS** sin
hallazgos. Dos bajos a `docs/improvements.md` §27 (6-7). `dc8ef5b..79bf1ff --
MeloraServer/tests`: revisión **PASS**, nada debilitado. Con esto todo el código que se
entrega está revisado y auditado.

# Sincronización por sondeo, D-222 (Q1-Q3, QF1-QF4b; 2026-10-20)

Tras la primera prueba del owner (progreso nunca visible, estados que saltan). Piezas:
Q1 progreso real en filas y cadencia 0,5 s / 1 %; Q2 estado del lote en filas de YouTube
Music; Q3 barra y sondeo de 2 s; QF1 escritor de progreso; QF2 sondeo acotado y overlay;
QF3 campo `acquisition_job`; QF4/QF4b cola con job a 2 s y fin de lote. Cada pieza con
revisión y auditoría: todas **PASS** al final; los medios encontrados por el camino (el
«vivo» demasiado amplio, el backoff saltado, estados congelados, la cola con job a 10 s,
restos de un lote cancelado) se arreglaron y re-revisaron. Bajos en `docs/improvements.md`
§27.8.
