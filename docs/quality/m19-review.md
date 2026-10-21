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

## R20 · Re-cierre: C9g (2026-10-21)

`ceaddaa`: **revisión PASS, auditoría PASS.** Con esto todo el árbol que se entrega al owner
(hasta `ceaddaa`) está revisado y auditado. Desplegado: imagen de `api` y `worker` reconstruida,
base de desarrollo en `0034` (el worker lo confirma), código de S9e/S10 comprobado dentro del
contenedor; cliente Windows Release compilado.

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R20-B1 | rev. | baja | la píldora Try again de la fila externa no se pinta deshabilitada mientras el reintento vuela (el segundo toque no hace nada); Descargas sí usa `watchDownloadRowBusy` | Aceptado; mejora |
| R20-B2 | rev. | baja | si la fila de la búsqueda se desmonta antes de la respuesta, un rechazo no avisa | Aceptado (mismo criterio que Descargas) |
| R20-N1 | rev. | nit | el comentario de `handleExternalAction` dice «por `ServerDownloadsController.retry`»; ahora va por `runDownloadRowAction` | Siguiente pieza de cliente |

## R19 · Re-cierre: S10, S10-IT, C9f-2, C9f-1 (2026-10-21)

`ae9d0a5..0f2cf18`: **revisión PASS, auditoría PASS.** Sin bucle por `previous_failure_skipped`
en ninguna de las cuatro pantallas; sólo Try again manda `retry`; `retry` pasa por cuota, tope
diario, limitador y clic en vuelo; sin oráculo (la respuesta de admisión es uniforme).

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R19-M1 | rev. | media, previa | el Try again de una fila externa identificada descarta el `bool` de `ServerDownloadsController.retry(row)`: con 409 (cuota) o 403 no sale ningún aviso y el botón sigue ahí | **C9g**: pasar por `runDownloadRowAction`, como Descargas (aviso y bloqueo del doble toque) |
| R19-L2 | rev. | baja | nombres de prueba de C9d-2 dicen «ofrece Download» y comprueban Try again | **C9g** |
| R19-L1 | rev. | baja | la prueba (c) de C9f-1 repite un paso de la (b) | Aceptado (distingue por inspección) |
| A19-I1 | aud. | baja, previa (M13) | `retry` reencola el job `failed` **compartido**: vuelve a contar en la cuota de los demás solicitantes con fallo sin pasar por su `_enforce_quota`, y les deja ver que otro pidió la misma pista | `improvements.md` §28.13 (decidir en ADR-0005 §8) |
| R19-I1 | rev. | info | la cura en dos toques gasta dos plazas del tope diario | Aceptado |

## R18 · Re-cierre: cliente C9e-1…C9e-5 (2026-10-21)

**C9e-1/2/3** (`e14a29a`, `ce37af3`, `388bd25`): **revisión PASS**. **C9e-4/4b/5** (`6a9ea5f`,
`8337f80`, `1b61d94`): **revisión BLOCK**. **Auditoría de C9e: PASS.**

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R18-A1 | rev. C9e-4 | alta, bloq. | premisa falsa de C9e-4b: una descarga suelta pedida desde la búsqueda deja una fila `track|T|vk` **sin** `external_video_id` (`download_rows.py`: sólo los items de lote lo rellenan), así que nunca entra en `externalKeys`; Try again pide por search-result con `on_failed=skip` y el servidor contesta `previous_failure_skipped`: vuelve el bucle de R17-M2 en el camino principal | **S10**: search-result acepta un reintento explícito (`retry_failed`, por defecto `false` ⇒ `on_failed=retry`), como pide ADR-0005 §3.4 para el reintento del usuario; ADR-0020 enmendado (aditivo). **C9f-1**: Try again sin fila identificada lo manda |
| R18-A2 | rev. C9e-4 | alta | las pruebas de Try again sin identificar pasan porque el falso nunca contesta `previous_failure_skipped`; ninguna usa la forma real de un `failed` suelto (`track_id` sin `external_video_id`) | **C9f-1**: falso que modela `on_failed=skip` y prueba con la forma real |
| R18-M3 | rev. C9e-4 | media | tocar una fila externa `failed` abre la hoja de Download («Download this track?») y ejecuta un reintento | **C9f-2**: la hoja de una fila `failed` habla de reintentar (texto propio, revisable; D-09 sigue: tocar una pista ausente pide confirmación) |
| R18-B4 | rev. C9e-4 | baja | el aviso de `previous_failure_skipped` dice que «Retry download» es simulado y remite a él; la acción ya existe y se llama Try again | **C9f-2** |
| R18-L1 | rev. C9e-1 | baja, previa | sin canal, una fila externa local `notAvailable` (job cancelado por otro actor) no ofrece Download | **C9f-2**: la rama local da `[download]` en `notAvailable` |
| R18-I1/I2, A18-L1/L2 | rev. + aud. | baja/info | `_pollsInFlight` por `videoId`; título de prueba que promete más; doble clic en Try again (servidor converge); permiso revocado con el diálogo abierto (403) | Aceptados |

## R17 · Re-cierre: cliente C9d-1…C9d-5 (2026-10-21)

**Almacén** (C9d-1, C9d-5): **revisión PASS**. **Filas externas** (C9d-2, C9d-3, C9d-3b,
C9d-4): **revisión BLOCK** por C9d-3; C9d-2, C9d-3b y C9d-4 bien. **Auditoría de C9d: PASS.**
El orden de las filas de la foto REST y la del canal es el mismo (`merge_download_rows` en
`downloads_feed_reader.py` y en la ruta REST).

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R17-M1 | rev. ext. | media, bloq. | en las dos pantallas de búsqueda un `watchRowDownloadOverlay` exterior reaplica el almacén sobre el «en cola» de la petición en vuelo: con `departed` o fila `failed`, Download muerto mientras vuela | **C9e-1**: quitar el overlay exterior (`watchExternalItem` ya lo aplica) y prueba de búsqueda |
| R17-M2 | rev. ext. | media | Download sobre una fila externa `failed` llega al servidor con `on_failed=skip` ⇒ `previous_failure_skipped`, aviso que remite a un Retry que la fila no tiene. **Heredado de M14** (las filas del proveedor en `failed` ya ofrecían Download) | **C9e-4**: según D-82 / ADR-0005 §16.1, `failed` ofrece **Try again**: la fila externa `failed` con fila viva en el almacén reintenta esa fila (`ServerDownloadsController.retry`) |
| R17-S1 / A17-L1 | rev. ext. + aud. | baja | `paintedAvailability` hace depender la guarda de la interfaz y es redundante (el botón sólo existe en `failed`/`notAvailable`; el servidor converge en el job activo propio sin cuota); tras el 202 puede volver a verse la fila vieja y repetirse la petición | **C9e-2**: la guarda sólo bloquea lo que está en vuelo; fuera `paintedAvailability` y `_blocksNewRequest`. Residual aceptado: la ventana hasta el delta del canal (servidor idempotente, 10/min) |
| R17-B3 | rev. ext. | baja | `_stopPolling` antes de saber si la petición sale: si falla, el job deja de sondearse | **C9e-2**: parar el sondeo viejo tras el éxito |
| A17-H1 | aud. | hipótesis | un `_poll` en vuelo del job viejo que vuelve tras arrancar el nuevo cancela el sondeo nuevo y escribe el estado viejo | **C9e-3**: el resultado de un sondeo se descarta si su `jobId` ya no es el actual de ese `videoId` |
| R17-B1 | rev. ext. | baja | `needsPick` cuenta como en curso en el código y no en la regla f | Spec §3 regla f enmendada |
| R17-L1..L3, B2 | rev. | baja | título de prueba desactualizado (`:842`); la prueba de `departed` vacío ya no distingue (`:862`); dos docstrings imprecisos; la rama sin almacén pinta `failed` sin acciones | **C9e-5** |
| A17-H2 | aud. | hipótesis, previa | sondeo lento sin tope con `PollRetry`; `_pollsInFlight` no se vacía al cambiar la generación | `improvements.md` |

## R16 · Re-cierre: cliente C9a…C9c-c y S9f (2026-10-21)

**C9a + C9b + S9f** (`47b9e67`, `b219183`, `3c1deae`): **revisión BLOCK** (C9b); C9a y S9f
pasan. **C9c-a/b/c** (`0caca82`, `74ecfc5`, `3ebc5c7`): **revisión BLOCK** (A1 es de la propia
decisión R14-M3). **Auditoría de C9a…C9c-c: PASS** (L1 = R16-M1).

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R16-A1 | rev. C9c | alta, bloq. | una foto del canal igual al almacén ya no sube `resyncRevision`: el canal sólo manda foto tras perder continuidad, y lo que pasó en el hueco (pista completada desde otro dispositivo con la app en segundo plano) no se relee | **C9d-1**: la foto del canal sube siempre `resyncRevision` (regla c intacta); lo barato de R14-M3 se queda (identidad de mapas, sin `structuralRevision`); el coste de Liked va a mejoras |
| R16-M3 | rev. C9c | media | `_sameRows` no mira el orden: el orden de llegada de los deltas se queda para siempre | **C9d-1**: comparar también el orden |
| R16-M1 / A16-L1 | rev. C9b + aud. | media | la rama del almacén de `watchExternalItem` se salta el filtro de `downloads.request`: Download visible sin permiso (el servidor da 403) | **C9d-2**: la rama del almacén aplica el mismo filtro |
| R16-M2 | rev. C9b | media | botón muerto: `request()` rechaza un `videoId` ya presente en `availabilityByVideoId`, que no se borra al acabar en `failed`/`cancelled`; con C9b el almacén ofrece Download y pulsar no hace nada | **C9d-3**: la guarda sólo bloquea lo que está en vuelo o activo (`queued`/`matching`/`downloading` o en `inFlightVideoIds`); con una petición en vuelo, `watchExternalItem` pinta el optimista antes que el almacén (escenario C) |
| R16-B1 | rev. C9b | baja | un `departed` sobrevive a la relectura de la lista y la tapa (otro usuario descarga la pista que cancelé ⇒ sigo viendo «no disponible» hasta la próxima foto del canal) | **C9d-4**: spec §3 regla f (`departed` sólo corrige un estado en curso de la página) |
| R16-B2 | rev. C9b | baja | la respuesta de la descarga externa sólo quita `external|vid` de `departed`, no la clave identificada | **C9d-3** (mismo fichero) |
| R16-B3..B6 | rev. C9c | baja | docstrings desfasados (`resyncRevision`, `structuralRevision`, `ListHeaderRefresh`); faltan pruebas del caso real (foto REST con progreso más viejo ⇒ igual; lotes distintos ⇒ sube); `_sameJson` sin atajo `identical`; el resumen entra en `isUnchanged` y sube `structuralRevision` | **C9d-1** los docstrings; **C9d-5** el resto |

## R15 · Re-cierre: servidor S9e (2026-10-21)

**S9e** (`f342466`): **re-revisión PASS, re-auditoría PASS.** Contabilidad del registro
recorrida a mano (misma sesión ×6 ⇒ 5 y 503; cuatro sesiones ⇒ s0 entra, s1 503; el 503 no
desplaza; `admit` síncrona). Quitar `on_end` era código muerto. Tres mutaciones del revisor
quedan cubiertas.

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R15-B1 | rev. | baja | `test_un_503_no_desplaza_al_viejo_de_la_misma_sesion` afirma sobre la conexión de otra sesión, que nunca podría desplazarse (hoy lo cubre otra prueba) | **S9f**: afirmar sobre la conexión de la misma sesión |
| R15-B2/B3 | rev. | baja | «siempre desplaza» y «200 por proceso» prometen más: con desplazadas pendientes en el límite la reconexión da 503, y el tope real es 4+1 y 200+1 | Spec §1.6 y docstring de `stream_registry.py` enmendados |
| R15-B4 | rev. | baja | falta la prueba del tope 4+1 entre sesiones distintas (s1 503 tras reconectar s0) | **S9f** |
| A15-I1 | aud. | info | mientras una desplazada no termina, otra sesión del mismo usuario puede recibir 503 al reconectar | Aceptado (reintenta a los 10 s); misma raíz que §28.9 |
| A15-I2 | aud. | info | sesión revocada sigue ocupando sitio hasta cerrar el TCP; con varios workers los límites se multiplican | Aceptado (sólo su cuota; documentado «por proceso») |

## R14 · Revisión final: cliente C1-fix2d…C8c y servidor S9d (2026-10-21)

**Cliente** (`76c5e1a`, `9d0df42`, `02b3491`, `fc44b34`, `133a215`, `cada38f`): **revisión BLOCK,
auditoría PASS.** Rojos de C7d vistos: 13 de 14 mutaciones (la 14.ª, M4b, destapó un hueco:
nada probaba que sin foto mande la página). **Servidor S9d** (`f3dce65`): **re-revisión PASS,
re-auditoría PASS**; S9-IT (`ff7c5a2`) prueba lo que dice. La imagen no copia
`melora-clave-maestra.key` (el `Dockerfile` sólo copia `src/`, `pyproject.toml`, `uv.lock`,
`README.md`).

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R14-A1 | rev. cliente | alta, bloq. | la respuesta de cancelar quitaba `departed`: si el `removed` del canal llega antes, la fila vuelve a «Matching» | **C9a**: cancelar no quita `departed`; spec §3 regla a enmendada |
| R14-A2 / A14-L1 | ambos | alta, bloq. | la espera de foto tras `hello` podía no bajar nunca (413, `superseded`, foto descartada) y dejar todas las listas sin superposición | **C9a**: autoridad = `hasRowsSnapshot`, sin espera; spec §3 regla d enmendada; prueba M4b |
| R14-M1 | rev. cliente | media | álbum externo sin canal: la fila que se completa cambia de clave y pierde el índice en la misma transición ⇒ no relee | **C9b**: detección de cambios también con `previous.externalKeys` |
| R14-M2 | rev. cliente | media | el estado optimista de la fila externa (sondeo por job 2 s/10 s de `external_download_controller`, que recalcula el estado) manda sobre el almacén | **C9b**: con autoridad, manda el almacén; el optimista sólo para la petición en vuelo |
| R14-M3 | rev. cliente | media | coste: el lector de `view=rows` lee al montarse aun con canal; cada foto igual reconstruye todo; Liked se recarga entera por foto del canal | **C9c**: foto igual = sin cambio (identidad y revisiones); sin lectura al montar con canal y foto; isolate como mejora. *La parte de `resyncRevision` la revierte R16-A1.* |
| R14-B1..B5 | rev. cliente | baja | `lookup` que no borra; cola de `lookup` perdida tras excepción; espera de cabecera sin plazo máximo; artista sin relectura estructural; `kAlbumPollInterval` vivo | **C9c** salvo B4 (aceptado) |
| A14-I1/I2 | aud. cliente | info | registro sin U+2028/2029/bidi; cola de `lookup` (= B2) | I1 aceptado |
| R14-S1 | rev. S9d | baja | con 4 conexiones vivas, la reconexión de la misma sesión recibe 503 antes de desplazar | **S9e**: excluir sólo la conexión actual de esa sesión del recuento (máximo 4 + 1) |
| R14-S2/N1 | rev. S9d | baja | las pruebas no saltan los latidos `: ping`; `on_end` sin llamadores | **S9e** |
| A14-R1 | aud. S9d | baja | una conexión con ventana TCP cero retiene su sitio hasta el apagado o la muerte del TCP (no el TTL) | Aceptado; `improvements.md` §28.9 (plazo de respuesta o `send_timeout` del proxy, M26) |
| R14-B3s | rev. S9d | — | R13-B2 sin rastro en el diff | Cerrado: S9d comprobó en el cliente (`realtime_channel.dart`) que una trama final sin `hello` se trata bien |

## R13 · Servidor S9b + S9c (2026-10-21)

**Diffs:** `f83bd62` (S9b), `ab134d3` (S9c). **Revisión: BLOCK** (M-1). **Auditoría: PASS.**
A12-H1, H2 y H4 cerrados en la capa de aplicación; desplazamiento sólo por el `session_id` del
token; apagado correcto con `proxy_headers=False`, `server_header=False` y `log_config`
conservados; `ensure_ascii=False` no rompe el bloque.

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R13-M1 | revisión | media, bloq. | `melora api` sale con 0 si el arranque falla en el lifespan (`Server.run()` directo pierde el `STARTUP_FAILURE` y la captura de `KeyboardInterrupt` de `uvicorn.run`); `create_app` sin tratar | **S9d**: replicar `uvicorn.run` (código ≠ 0 si no llegó a `started`, Ctrl-C limpio); prueba |
| R13-M2 / A-H1 | ambos | media | los límites cuentan streams gobernados, no conexiones: un desplazado que no lee sigue vivo con su foto en el búfer y fuera del recuento ⇒ repetir el desplazamiento acumula conexiones | **S9d**: la conexión desplazada **sigue contando** en el límite por usuario/proceso hasta que su respuesta termina de verdad (sale la dependencia); el desplazamiento de la misma sesión se sigue permitiendo, pero 4 conexiones vivas del usuario ⇒ 503 |
| R13-B1 | revisión | baja | un token que caduca en 1–2 s todavía paga la foto | **S9d**: margen mínimo (p. ej. < 5 s ⇒ sin foto) |
| R13-B2 | revisión | baja | una trama final puede llegar sin `hello` delante | Aceptado si el cliente lo tolera: comprobado en S9d con una prueba de cliente o anotado |
| R13-B3 | revisión | nit | rama del gobernador sin guarda `not producer.cancelled()` | **S9d** |
| A-S9-1 | auditoría | baja | `touch_last_seen` registra el `session_id` al fallar, ahora cada 30 s por stream | **S9d**: sin `session_id` en el registro |
| A-S9-2 | auditoría | info | ninguna prueba demuestra que un 403 no desplaza ni ocupa sitio en el `StreamRegistry` | **S9d**: prueba |
| A-H2 | auditoría | info | un surrogate suelto con `ensure_ascii=False` mataría el stream; PostgreSQL no puede devolverlo | Aceptado |

## R12 · Servidor S8c + S9a (2026-10-21)

**Diffs:** `b5181c6` (S8c), `6e877d5` (S9a). **Revisión: PASS. Auditoría de S9a: PASS.** R11
cerrado entero (fuga de `_closing`, alta atómica, reconexión agrupada, semáforo, lotes cerrados,
progreso fuera del delta). Endpoint: `user_id` sólo del principal; token sólo en cabecera;
`access_token_expires_at` en la sesión no cambia ninguna decisión; vivacidad por `session_id`
con usuario, revocación, caducidad, estado y permiso; envoltorio exacto; `Cache-Control:
no-cache` y `X-Accel-Buffering: no` los pone FastAPI.

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| A12-H1 | auditoría | media | sin límite de streams por usuario/proceso | En S9b (en curso) |
| A12-H2 | auditoría | media | un cliente que no lee bloquea el generador en `yield`: el stream sobrevive al TTL y a la revocación | En S9b (en curso) |
| A12-H4 / R12-B6 | ambos | baja | un fallo que no es de base en la revalidación sale como traza | Añadido a S9b |
| R12-M1 | revisión | media | `json.dumps` con `ensure_ascii` infla los caracteres no ASCII (6–12 unidades) frente al tope de 32 MiB del cliente | **S9c**: `ensure_ascii=False` (CR/LF siguen escapados) y fila con título acentuado en la prueba de bytes exactos |
| R12-M2 | revisión | media | en el apagado, `resend_snapshot` sin hub y `wait_for_activity` sin ceder: bucle activo que bloquea el proceso | **S9c** |
| A12-H3 / R12-B1 | ambos | baja | `last_seen_at` no se actualiza mientras dura el stream | **S9c**: `touch_last_seen` estrangulado en la revalidación |
| R12-B2 | revisión | baja | un token a punto de caducar paga la foto entera | **S9c**: mirar el plazo antes de suscribir |
| R12-B3 | revisión | baja | un progreso fusionado conserva el hueco del primero y puede adelantar al `changed` que introduce su intento | **S9c**: el progreso fusionado pasa al final de la cola |
| R12-B4/B5 | revisión | baja | el desbordamiento tira el progreso antes que forzar una foto; la cola cuenta eventos, no bytes | Aceptado; medir en S9-IT |
| R12-tamaño | revisión | decisión | el servidor no impone los topes de 32 MiB/64 KiB | **Decisión: el servidor no acota la foto** (una foto truncada sería falsa); el cliente degrada al sondeo tras 3 excesos. S9-IT mide una foto de 10 000 filas. Spec §2 anotada |

## R11 · Servidor S8b, núcleo del hub (2026-10-21)

**Diff:** `6a0b137`. **Revisión: BLOCK. Auditoría: PASS** (aislamiento por `user_id` correcto;
el aviso falso en bucle sólo cuesta una consulta de versiones cada 250 ms en total).

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| R11-A1 / SA-L2 | ambos | alta, bloq. | `HubRegistry._closing` nunca se vacía: cada tarea cancelada retiene el hub y su última foto (medido en 3.14) | **Arreglar** en S8c: `add_done_callback` que saque la tarea; prueba con `weakref` |
| R11-M1 / SA-L1 | ambos | media | `on_reconnect` y el fallo de la consulta de versiones marcan **todo** sucio ⇒ N relecturas completas a la vez, reintento fijo a 2 s, mismo pool que HTTP | **Arreglar**: pasar por la comparación agrupada de versiones; espera creciente con jitter y tope; semáforo global de relecturas muy por debajo del pool |
| R11-M2 / SA-F1 | ambos | media | `snapshot()` fija la base sin mandar `downloads.changed` a los que ya estaban (spec §1.5) y, si se suscribe antes, el nuevo puede recibir un `changed` antes que su foto | **Arreglar** en S8c: operación atómica bajo el lock: delta a los existentes ⇒ añadir al nuevo ⇒ foto al nuevo |
| R11-B2 | revisión | baja | los lotes cerrados se arrastran en cada foto mientras viva el hub | Descartarlos una vez enviados en estado cerrado |
| R11-B3 | revisión | baja | la comparación incluye los campos de progreso de memoria | Excluir progreso de la comparación (el progreso va por `download.progress`) |
| R11-B4 | revisión | baja | la tarea del hub no registra su muerte inesperada | Añadir el registro (sólo tipo) |
| R11-B5 / SA-I1 | ambos | baja | darse de baja dos veces lanza `ValueError` | Idempotente |
| R11-B1 | revisión | baja | coste por relectura con lotes grandes (items leídos dos veces) | Medir en S9-IT con un lote grande |
| SA-cond | auditoría | — | `subscribe(user_id)` se fía del parámetro | **Condición de S9**: el `user_id` sale sólo del principal autenticado |

## R10 · Cliente C7a, C7b, C5b (2026-10-21)

**Diffs:** `3960ce4`, `e537eae`, `464a99d`. **Revisión: BLOCK.**

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| R10-H1 | alta, bloq. | Liked relee **todas** las páginas en cada cambio: con un «Download all» de miles de pistas, una relectura completa cada ~2,5 s, la lista encoge a 50 filas y puede no completarse | **Liked relee sólo la cabecera** (`refreshHeader`: primera página con `limit=1`, actualiza `activeBulk` y resumen sin tocar filas). Encargo C5c |
| R10-M1 | media | `ListHeaderRefresh` reconstruye todas las filas y recorre el almacén en **cada** cambio, incluidos los ticks de progreso | Comprobar cambios antes de construir; contador de cambios estructurales en el almacén que `applyProgress` no suba. C5c |
| R10-M2 | media | el álbum externo no adopta un lote que no conocía (abierto sin `active_bulk`, lote lanzado desde otro dispositivo) | Adoptar el lote de su `source` desde el almacén. C5c |
| R10-M3 | media | una foto vacía `departed`: tras cancelar, la siguiente foto borra la salida y vuelve el «Matching» de la superposición propia | **`applySnapshot` conserva `departed`** salvo las claves que reaparecen en filas. Encargo C7c |
| R10-M4 | media | sin canal, el almacén sólo se llena desde Downloads y puede estar más viejo que la superposición propia de la página, y ganarle | **El almacén sólo manda** sobre la superposición propia **con el canal abierto y la foto recibida**; si no, manda la propia. C7c |
| R10-L1..L5 | baja | índice que nunca borra entradas; orden de `departed` en un caso teórico; clave fija al abrir | Aceptados |

La reconciliación de fin de lote de M14 (`_beginReconcile`, §27.9) **no se retira** hasta que C7c esté hecho y probado con el canal.

## R9 · Cliente C1-fix, C5, C6, C6b (2026-10-21)

**Diffs:** `54e3330`, `e500db5`, `cb1c3a6`, `e452671`. **Revisión: BLOCK.**

| id | sev. | hallazgo | decisión |
|---|---|---|---|
| R9-B1 | bloq. | los topes de R7 (64 KiB/línea, 1 MiB/evento) cortan fotos legítimas (~150 filas ya superan la línea; un lote admite 10 000) y el canal reconecta en bucle cada 10 s | **32 MiB por evento, sin tope de línea; tras 3 excesos seguidos, «no disponible» y sondeo**; prueba con 10 000 filas. Spec §2 enmendada. Encargo C1-fix2a |
| R9-M1 | media | las acciones de una fila local no siguen al estado superpuesto (Cancel en una `available`; sin Download para reintentar una externa `failed`) | Recalcular con `servedActionsFor`. Encargo C1-fix2b |
| R9-M2 | media | la cabecera del álbum de catálogo se recalcula siempre y pierde «cancelled» | No recalcular: conservar `list.summary`. C1-fix2b |
| R9-M3 | media | una externa que pasa a local deja de casar (álbum externo parado en «queued» en C7) | **Requisito de spec antes de S8 y C7**: `external_video_id` siempre que se conozca, `removed` con la clave antigua, índice `video_id → clave`. Spec §2 enmendada |
| R9-L1 | baja | un 401 permanente sin código en `/events` reconecta sin fin | Al 2.º seguido, `refreshNow()`; si persiste, `RealtimeUnavailable(401)`. C1-fix2a |
| R9-L2 | baja | rendimiento: cada tick copia el mapa y las filas de búsqueda observan el almacén entero | `select` por clave en widgets de una fila (C1-fix2b); índice por `jobId`, más adelante |

**Re-revisión de C1-fix2a/2b (`c57e320`, `823f948`): PASS.** R9-B1, L1, M1, M2 y L2 cerrados.
Pendientes, en el encargo C1-fix2c: MEDIUM-1 (al recuperar el foco, un canal en 413 vuelve a
bajar hasta 3 eventos de ~32 MiB ⇒ un único intento al salir de 413), LOW-2 (las cuentas de
«seguidos» no se reinician con otro fallo) y LOW-3 (un trozo vacío borra la marca de `\r`).
C1-fix2c hecho; LOW-3 resultó inalcanzable (`utf8.decoder` no emite trozos vacíos): se deja la guarda y su prueba, que no se pudo ver en rojo.
Aceptados: copias de más en el parser cerca de 32 MiB (lineal; ~30–60 MB con una foto realista)
y que el tope cuente unidades UTF-16, no bytes.

**Auditoría de C1-fix2a/2b/2c: PASS**, tres bajos. El 401 ilegible no sube de forma relevante el
techo de renovaciones forzables (~11–15/min en el peor caso, del orden de antes; van en serie y
el servidor tiene periodo de gracia); un 401 legítimo de sesión revocada sigue cerrando la
sesión; las acciones recalculadas respetan `downloads.request`. Encargo C1-fix2d:
- A9-L1: con el tope único, una línea `event:` de 31 MiB pasa y su nombre va al registro ⇒ tope
  de 256 B para líneas que no son `data:` y nombre truncado a 64 caracteres en el registro.
- A9-L2: 32 MiB para cualquier evento permite a un servidor hostil imponer ~32 MiB por evento
  sin cortacircuitos ⇒ 32 MiB sólo para `downloads.snapshot`/`downloads.changed`, 64 KiB el
  resto. Decodificar fotos en un isolate y paginar la foto en el servidor quedan como mejora.
- A9-L3: al salir de `RealtimeUnavailable(401)` la cuenta vuelve a 0 ⇒ un único intento, como
  con el 413.

## R8 · Servidor S7a1 + S7a2 (2026-10-21)

**Diffs:** `d90905e`, `0a5ca62`. **Revisión: PASS. Auditoría: PASS** con un medio. Sin fuga entre
usuarios: la caché sólo se consulta con `job_id` de lecturas filtradas por `jr.user_id`.

| id | origen | sev. | hallazgo | decisión |
|---|---|---|---|---|
| A8-F1 | auditoría | media | el recorte no garantiza `bytes_done ≤ bytes_total` (`min` antes que `max`) y el `bytes_total` del aviso pisa al persistido: un aviso falso hace mentir el porcentaje | **Arreglar** (S7a3): con total persistido, no aceptar otro; aviso con `t < persistido` descartado; `t = 0` = nulo; orden `max(persistido)` luego `min(total)` |
| A8-F2 | auditoría | baja | la `phase` del aviso se sirve tal cual | **Arreglar**: sólo si no retrocede respecto a la persistida |
| A8-F3 / R8-3 | ambos | baja | `discard` por una foto atrasada borra un aviso válido del intento nuevo | **Arreglar**: descartar sólo si el intento del aviso ≤ el de la foto |
| A8-H1 | auditoría | baja | un aviso con `seq` enorme congela la caché todo el intento (heredado de S6b) | **Arreglar**: tope de salto de `seq` respecto al guardado |
| A8-H2 | auditoría | baja | inundar la caché expulsa entradas reales | Aceptado (memoria acotada; sólo disponibilidad) |
| A8-paused | auditoría | info | un solicitante `paused` ve bytes en vivo en listas pero no en `view=rows` | **Unificar** con el criterio de `view=rows` (estado del solicitante) |
| R8-1 | revisión | baja/media | intento actual = `MAX(attempt_no)`; entre el claim y el insert del intento nuevo se sirve el aviso del anterior | **Arreglar**: intento abierto (`ended_at IS NULL`); si no hay, persistido (comprobar que el reaper cierra `ended_at`) |
| R8-2 | revisión | baja | género no recibe la caché | **Arreglar** |
| R8-4 | revisión | baja | descarte duplicado y filtro de intentos distinto en `view=rows` y listas | **Unificar** en `progress_projection` |
| R8-5 | revisión | info | con tiempo real apagado la consulta de intentos se hace igual | Saltarla si la caché está vacía |
| R8-7 | revisión | nits | imports fuera de orden, alias sin necesidad (`RowProgress`, `_percent`), argumentos mal partidos | Con S7a3 |

**Re-revisión de S7a3 (`d28a011`): PASS.** Escenario clave comprobado: los tres caminos que
reencolan (`_RETRY_FAILED_JOB_SQL`, `_RETRY_AFTER_TRANSIENT_FAILURE_SQL`,
`_REQUEUE_AFTER_LEASE_EXPIRY_SQL`) ponen `bytes_done = 0, bytes_total = NULL` en la misma
sentencia, así que un reintento desde 0 se sirve. A8-paused confirmado sin divergencia. Encargo
S7a4: (L1) el reaper cierra el intento abierto en la misma transacción que reencola o marca
fallido (cierra también `improvements.md` §28.7); (L2) `discard_settled_notice` descarta
también si `notice.attempt_no > latest + 1` y trata `attempts is None` como `latest = 0`; prueba
que fije el escenario del reintento desde 0.

**Re-auditoría de S7a3 (`d28a011`): PASS.** A8-F1 cerrado: ya no se puede servir
`bytes_done > bytes_total` ni bajar de lo persistido; la fase no retrocede; el SQL de intentos
está parametrizado y acotado a jobs propios. **Riesgo aceptado (A8-H1 residual, R-1, R-2,
R-3):** con `CONNECT` a la base, avisos falsos pueden congelar el progreso en vivo de un job
(saltos de `seq` encadenados, primer aviso sin tope, `attempt_no` enorme) o mostrar un
porcentaje inventado entre lo persistido y el total, o un avance de fase falso. Todo es
visual, sobre jobs propios, y **falla hacia lo persistido** (no se sirve nada fuera de lo que
el usuario ya podía ver). Cerrarlo de verdad exige autenticar el payload (HMAC con un secreto
del worker): queda en `improvements.md` §28.8.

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
