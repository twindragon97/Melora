# M16 · Progreso de descargas — especificación

Fecha: 2026-10-28. **Aprobada** por el owner (D-272), con las propuestas de §1.2 y del texto del aviso de lote. Alcance decidido: **D-271** (`open-questions.md` L4375-4387) sobre
`docs/discovery/m16-progress-inventory.md` (en adelante **INV**). Prototipos: **M** = `Melora App.dc.html`,
**D** = `Melora App Desktop.dc.html`. Fidelidad 1:1 salvo los desvíos de D-271 (§7).
Base técnica: ADR-0005 §11 (+ nota D-224), ADR-0009 (SSE, con *polling* como modo degradado obligatorio),
ADR-0011 §10.7, `docs/architecture/ui-feedback-guide.md`.

## 0. Hechos verificados para los encargos (no re-derivar)

| # | Hecho | Evidencia |
|---|---|---|
| H1 | El worker avisa el progreso sólo cuando yt-dlp llama al *hook*, filtrado por `ProgressThrottle` (0,5 s / 1 %). **Si los bytes se paran, no llega ningún aviso.** | `acquisition/worker.py:1113-1139` |
| H2 | `ProgressNotifier` vive un intento y ya recibe `monotonic` inyectable. | `acquisition/progress_notifier.py:61-78` |
| H3 | El parser del aviso exige **exactamente** el conjunto de claves `{j,a,s,b,t,p}`. Añadir una clave **no es aditivo**: API vieja rechaza avisos de worker nuevo y al revés. Payload máx. 300 bytes. | `realtime/listener.py:65, 142`; `progress_notifier.py:32` |
| H4 | La caché guarda sólo el **último** aviso por job; `download.progress` se fusiona por job (gana el último). Calcular deltas en la API perdería muestras. | `realtime/progress_cache.py:30-67`; `realtime/stream_queue.py:8` |
| H5 | Hay **tres** salidas del progreso y ninguna lleva velocidad hoy: (a) `/me/downloads` `speed_bps`/`eta_s` a `null` (`routes/downloads.py:162-176, 249-250, 343-364`); (b) evento `download.progress` **sin** esas claves (`realtime/hub.py:370-386`); (c) `download_progress` de las filas de lista con nombres de ADR-0011 §10.7 `speed_bytes_per_second`/`eta_seconds` a `null` (`interfaces/http/track_row.py:612-639`). | citado |
| H6 | Cliente: (a) lo parsea (`downloads_responses.dart:119-120, 465-466`, `speed_bps` como `num`, `eta_s` **sólo `int`**); (c) lo parsea (`catalog_responses.dart:461-474`); **(b) no**: `DownloadProgressEvent` no tiene los campos (`realtime_events.dart:166-178`) y `withProgress` conserva el valor viejo de la fila (`downloads_responses.dart:522-541`). | citado |
| H7 | El cuerpo «Paused by you» (D-233) ya devuelve velocidad/ETA `null` y estado `queued`; el hub sólo emite `download.progress` para filas `downloading` (`_live_job_of` sobre el cuerpo). | `routes/downloads.py:149-165`; `hub.py:408-413` |
| H8 | Permiso `server.status.read` existe en servidor (Admin y Owner) y cliente, sin uso todavía. | `identity/permissions.py:82, 115, 124`; `domain/user.dart:71`; ADR-0006 L90 |
| H9 | La API monta el volumen de medios (`DEFAULT_MEDIA_ROOT = /data/media`); el worker escribe en `/data/media/audio`. `shutil.disk_usage` ya se usa en `media/artwork_janitor.py:220`. | `media/servable_audio.py:25`; `acquisition/publication.py:85`; `interfaces/http/app.py:901` |
| H10 | Lotes por SSE: cuerpo `{id, source{kind,id}, state, item_count, download_summary, revision}`; **sin título**. Estados: `in_progress, completed, completed_with_errors, waiting_for_choices, partially_completed, cancelled`. | `interfaces/http/bulk_reader.py:116-124`; `acquisition/bulk_state.py:22-27`; cliente `domain/bulk.dart` |
| H11 | Toast global: `ToastController.show` de una sola plaza (sustituye, 2,6 s). | `state/toast_controller.dart:18, 65` |
| H12 | Literal de M para el aviso: `stAvailable + ' · ' + título`; `stAvailable` = «On your server» / «En tu servidor» (el INV decía «Available», es incorrecto). | M L1072, L913, L978 |
| H13 | Tarjetas D: rejilla `repeat(auto-fit,minmax(180px,1fr))`, gap 14; orden y colores Downloading `#7FB0FF` · Queued `#FFB238` · Speed `#F3F4FA` («—» si `paused` o 0 activas) · Server free space `#35D6A4`. Cliente hoy: Downloading, Queued, Failed. | D L358-365, L1166-1170; `desktop_downloads_screen.dart:114-141` |
| H14 | La barra en Downloads D se pinta hoy en toda fila salvo «Paused by you». | `desktop_downloads_screen.dart:412` |

## 1. Velocidad y ETA (servidor)

### 1.1 Dónde se calcula: en el worker (velocidad) y en la proyección (ETA)

ADR-0005 §11 dice «servidor, con deltas reales». **El sitio es `ProgressNotifier`** (proceso worker), no la API:
ve cada aviso con su reloj monótono antes del filtrado por `stream_queue` y de la caché de último valor (H4).
Las cifras de yt-dlp (`audio_source.py:84-85`) **no** se usan (D-271).

**Ventana de suavizado** (en el notifier, por intento): se guardan las muestras `(t_monotónico, bytes_done)` de
cada `notify` con bytes, en una cola acotada a **32** muestras y descartando las de más de **4 s**.
`speed_bps = round((b_último − b_ref) / (t_último − t_ref))` con `ref` = la muestra más antigua de la ventana.

`speed_bps = null` cuando:
- hay menos de 2 muestras o `t_último − t_ref < 1,0 s` (aún no hay delta fiable; incluye arranque e intento nuevo);
- la fase no es `fetching` (`probing`, `postprocessing`, `ingesting`: fase sin bytes, D-225); al cambiar de fase
  se vacía la ventana;
- `bytes_done` retrocede respecto a la última muestra (reinicio del flujo): se vacía la ventana.

Un delta de 0 bytes sobre ≥ 1 s es un **0 real** y se envía como `0`.

**ETA** se calcula en `project_job_progress` (API), donde ya se fusiona el `bytes_total` persistido con el del aviso:
`eta_s = ceil((bytes_total − bytes_done) / speed_bps)` como **entero**. `null` si `bytes_total` es `null`/0
(D-37), si `speed_bps` es `null` o 0, o si la fase no es `fetching`.

### 1.2 Atasco: el valor caduca (propuesta propia)

Por H1, una descarga parada deja de avisar y la última velocidad se quedaría congelada («3.2 MB/s · ETA 6s»),
que es justo lo que prohíbe R7 de la guía (una espera no puede parecer otra cosa). Regla:
- **Servidor:** la caché anota la hora monótona **de llegada** de cada aviso. Al proyectar, si han pasado más de
  **`SPEED_STALE_S = 5 s`** desde la llegada, `speed_bps` y `eta_s` salen `null` (bytes y porcentaje no cambian).
  Cubre `/me/downloads` y las filas de lista (camino del *polling*).
- **Cliente:** por SSE no llega evento nuevo si no hay aviso, así que el cliente aplica la misma caducidad: una
  velocidad recibida hace más de 5 s sin evento posterior para ese job se pinta como ausente. No es interpolar
  (ADR-0005 §11): es dejar de mostrar un dato que ya no es actual.

### 1.3 Transporte

1. **Aviso NOTIFY:** clave nueva `"v"` = `speed_bps` entero o `null`. Conjunto exacto pasa a `{j,a,s,b,t,p,v}`;
   validación `v is None or _is_int_in(v, 0, MAX_BYTES)`. `ProgressNotice` gana `speed_bps: int | None`.
   El aviso sigue sin dato de usuario (auditoría RA-H2). Tamaño: +~16 bytes, holgado bajo 300.
2. **Caché/proyección:** `JobProgress` y `OwnJobProgress` ganan `speed_bps` y `eta_s`; sin aviso aplicable
   (reglas SA-1) ambos son `null`.
3. **`/me/downloads`** (`view=rows` y cuerpos de `_download_body`): `speed_bps`, `eta_s` desde la proyección.
   Los cuerpos de admisión nueva y de «Paused by you» siguen a `null`.
   **Aclaración:** `speed_bps`/`eta_s` se rellenan **sólo** en `/me/downloads?view=rows`, en el evento SSE
   `download.progress` y en las filas de lista. Los cuerpos `download` heredados (`/me/downloads` sin `view`,
   `GET /me/downloads/{job_id}` y los cuerpos de los POST) los mantienen a `null`, porque no proyectan los
   bytes vivos desde la caché.
4. **SSE `download.progress`:** añade `speed_bps` y `eta_s` (ADR-0009 ya los lista en su catálogo, L240).
   `downloads.changed` no cambia: `PROGRESS_FIELDS` ya los excluye de la comparación (`downloads_delta.py:27`).
5. **Filas de lista** `download_progress`: `speed_bytes_per_second` = `speed_bps`, `eta_seconds` = `eta_s`.

**Despliegue:** por H3, API y worker se reconstruyen **juntos** (misma imagen). Un desfase transitorio deja sin
progreso en vivo hasta reiniciar ambos; no rompe nada persistido.

## 2. «Server free space» (servidor + escritorio)

- **Ruta:** `GET /api/v1/admin/status/storage` → `200 {"free_bytes": int, "total_bytes": int, "measured_at": RFC3339}`.
- **Permiso:** `server.status.read` (H8). Sin él, `403` estándar. **No** va en `summary` ni en `/me/*`: una clave
  presente sólo para algunos roles es el riesgo de discriminar por presencia de clave.
- **Qué se mide:** `shutil.disk_usage(media_root)` del proceso API, el volumen de medios (H9). Si la ruta no
  existe o falla el `stat`: `503` con `code = storage_unavailable`, nunca un número inventado (D-37).
- **Cadencia:** sin caché en servidor (`statvfs` es barato). El cliente lo pide al abrir Downloads de escritorio y
  cada **30 s** mientras esté visible; no viaja por SSE.
- **Cliente:** la tarjeta sólo existe si la sesión tiene `serverStatusRead`; un Listener ve cuatro tarjetas.
  Valor «812 GB» con la misma base de unidades que `downloadBarSizeLabel` (verificar y reutilizar); sin dato o con
  error, «—».

## 3. Tarjeta «Speed» (escritorio)

Valor = suma de `speed_bps` de **mis** filas en `downloading` (con la caducidad de §1.2), formateada con
`downloadBarSpeedLabel` (`app_strings.dart:126`). «—» si: no hay filas descargando, mi pausa está activa
(`paused_by_you`), o todas las velocidades son `null`. Etiquetas «Speed»/«Velocidad», color `#F3F4FA`.
**Orden final:** Downloading · Queued · Speed · Server free space (sólo Owner/Admin) · Failed (quinta, D-271).

## 4. Barra sólo en las filas que descargan (escritorio)

En Downloads D la barra (5 px, `progressCyan`) se pinta **sólo** con disponibilidad `downloading` y sin pausa
propia (cambia la condición de H14). El hueco de 260 px y el texto `dlMeta` se conservan en las demás filas.
Formatos de texto 1:1: M `x MB / y MB · velocidad · ETA` (M L1135); D `x / y MB · p%` sin velocidad (D L1038).

## 5. Aviso al terminar (ambos shells)

**Disparo** (sobre el almacén en vivo de mis descargas, SSE o *polling*):
- **Suelta:** una fila mía con `bulk_id == null` pasa de `downloading`/`queued` a `available` (upsert con ese
  `row_state` o `removed` con `row_state: available`). Texto **1:1 de M**: «On your server · ‹título›»
  (ES «En tu servidor · ‹título›»).
- **Lote:** un lote que el cliente ha visto en `in_progress`/`waiting_for_choices` pasa a `completed`,
  `completed_with_errors` o `partially_completed`. **Ninguno** por `cancelled`. Las filas del lote no avisan
  una a una. Texto (**propuesta propia**, revisable):
  - `completed`: «On your server · ‹nombre de la lista›» / «En tu servidor · ‹nombre›».
  - con errores o parcial: «‹a› of ‹n› on your server · ‹nombre›» / «‹a› de ‹n› en tu servidor · ‹nombre›»,
    con `a`/`n` de `download_summary` (nombres de claves a verificar en `bulk_state.py:88`). Las fallidas ya
    dejan marca persistente en su grupo (R4).
  - Nombre: el de la lista si el cliente lo tiene cargado (por `source{kind,id}`); si no, «‹n› songs»/«‹n› canciones».
- **Nunca** en la primera foto ni en una resincronización (reconexión, vuelta del *polling*): sólo transiciones
  vistas entre dos lecturas del mismo almacén. Un lote ya terminado cuando se ve por primera vez no avisa.
- **Concurrencia:** `ToastController` sustituye (H11, R5); si en la misma lectura termina un lote y una suelta,
  gana el del lote.
- **Accesibilidad:** el toast se anuncia (región viva / `SemanticsService`), y su animación de entrada se para con
  `disableAnimations` **y** `reduceMotion` (R10, R11). Verificar si el host actual ya lo hace; si no, es parte de la pieza.
- **Privacidad:** sólo avisa de solicitudes propias; un job compartido que termina por otro usuario avisa a cada
  solicitante por su propia fila, sin revelar a los demás.
- **Sólo con el canal en tiempo real (D-274):** los avisos funcionan únicamente con el canal SSE activo; en el
  *polling* de respaldo no hay avisos (el cliente no ve las transiciones de forma fiable).
- **Limitación conocida (D-274):** una descarga suelta que termina mientras un lote está `in_progress` no avisa:
  las filas de las pistas del lote ya han perdido `bulk_id` y no se distinguen de una suelta, y se prefiere no
  avisar a avisar pista a pista. Un lote en `waiting_for_choices` no silencia las sueltas.

## 6. Progreso de lote = contadores existentes

Sin UI nueva (D-271.1). Se **verifica en vivo** que los chips del recuadro (M L346-357, D L445-456;
`detail_scaffold.dart:618-669`, `detail_desktop.dart:527`) cambian sin recargar al avanzar un lote, por SSE y
con el SSE cortado (*polling*). Entra en los escenarios del owner (§9), no en una pieza de código.

## 7. Desvíos del prototipo (D-271, D-273)

1. «Server free space» sólo con `server.status.read`. 2. Quinta tarjeta «Failed». 3. Barra sólo en filas que
descargan (D L394-399 la pinta en todas). 4. Aviso al terminar también en D y uno por lote (M: por pista, sólo móvil).

## 8. Contrato, compatibilidad y privacidad

| Cambio | ¿Aditivo? | Riesgo comprobado |
|---|---|---|
| `speed_bps`/`eta_s` dejan de ser siempre `null` en `/me/downloads` | sí (mismas claves) | Cliente instalado ya las formatea; `eta_s` debe ser **int** (el cliente descarta `double`) |
| `download.progress` + `speed_bps`, `eta_s` | sí | El cliente elige el evento por `type`, no por claves; las nuevas se ignoran hasta C1 |
| `download_progress` de filas de lista con valores | sí (mismas claves) | Ninguno; `eta_seconds` también int |
| Aviso NOTIFY + `"v"` | **no** (H3) | API y worker en la misma imagen; despliegue conjunto (§1.3) |
| `GET /api/v1/admin/status/storage` | ruta nueva | Ningún parser existente la lee |

Ningún cuerpo nuevo se discrimina por presencia de clave. **Privacidad:** la velocidad es de jobs que el usuario
solicitó y ve ya por bytes; con pausa propia sale `null` aunque el job compartido siga para otro (H7, D-233), y
eso se prueba. El espacio libre es agregado de la instancia y revela consumo global: por eso es de administración.
Nada nuevo se persiste: sin migración.

## 9. Pruebas

**Unitarias (con cada pieza S/C):**
- Notifier: < 2 muestras → `null`; Δt < 1 s → `null`; velocidad correcta con reloj falso; fase no `fetching` y
  retroceso vacían; muestras > 4 s fuera; tope 32; payload ≤ 300 bytes con valores máximos.
- Parser: acepta `v` int/null; rechaza `v` negativo, float, bool, > `MAX_BYTES`, clave ausente o sobrante.
- Proyección: ETA entera con `ceil`; `null` sin total, con velocidad 0/`null`, fuera de `fetching`; caducidad a 5 s
  con reloj falso; aviso de otro intento → ambos `null`.
- Cuerpos: «Paused by you» sigue `null` aunque la caché tenga velocidad; evento SSE lleva ambos campos.
- Storage: 200 con `disk_usage` falso; 403 a Listener; 503 si falla.
- Cliente: parseo del evento y `withProgress` sustituyen velocidad/ETA; caducidad 5 s; suma de la tarjeta y sus
  tres casos de «—»; tarjeta de espacio ausente sin permiso, «—» con error; barra sólo en `downloading`;
  toasts: suelta, lote, ninguno en primera foto/resync/cancelado, lote gana, anuncio, `reduceMotion`.

**Integración (piezas T aparte):** worker real con proveedor falso que entrega bytes a ritmo controlado →
NOTIFY → `/me/downloads` y SSE con `speed_bps` > 0 y `eta_s` coherente; con pausa propia, `null` aunque otro
usuario mantenga el job; storage con usuario Admin, Owner y Listener. Cada prueba nueva se ve **en rojo** antes
(salida pegada) y la mutación se revierte antes de informar.

**Escenarios del owner** (tras revisión y auditoría, `milestone-gates.md`; reconstruir api+worker antes):
1. Móvil: una canción desde la búsqueda muestra «x MB / y MB · n MB/s · ETA ns» y al acabar «On your server · título».
2. Escritorio: Downloads con 2-3 en curso: «Speed» suma y cambia; Pause my downloads → «—» y barras quietas.
3. Escritorio Downloads: filas en cola y fallidas sin barra.
4. Cuenta Owner: tarjeta «Server free space» coherente con `df -h` del volumen en el host. Cuenta Listener: no aparece.
5. «Download all» de un álbum: un solo aviso al final, contadores del recuadro avanzan en vivo; repetir con el
   SSE cortado (modo degradado) y ver que avanzan por *polling*.
6. Cortar la red del servidor a mitad de una descarga: en ≤ 5 s la velocidad/ETA desaparecen, la barra no salta.

## 10. Piezas

Una pieza por encargo (`agent-boundaries.md`). Cliente y servidor pueden solaparse; dos piezas de servidor no.

| Pieza | Lado | Contenido | Depende de | Paralelizable con |
|---|---|---|---|---|
| S1 | servidor | Ventana en `ProgressNotifier`, clave `v`, parser, `ProgressNotice` + unitarias | — | C1-C4 |
| S2 | servidor | Llegada en caché, caducidad, `JobProgress`/`OwnJobProgress`, ETA, tres salidas (H5) + unitarias | S1 | C1-C4 |
| T1 | servidor | Integración de S1+S2 (worker→NOTIFY→`/me/downloads`/SSE, pausa compartida) | S2 | piezas C |
| S3 | servidor | Ruta storage + permiso + unitarias | — (tras T1 por `melora_ci`) | piezas C |
| T2 | servidor | Integración de S3 por rol | S3 | piezas C |
| C1 | cliente | Velocidad/ETA en `DownloadProgressEvent`, `withProgress`, caducidad 5 s + unitarias | contrato §1.3 | S1-T2 |
| C2 | cliente | Tarjeta «Speed», orden de tarjetas, barra sólo en `downloading` + pruebas | C1 | S* |
| C3 | cliente | Tarjeta «Server free space» (permiso, 30 s, «—») + pruebas | contrato §2; C2 (mismo fichero) | S* |
| C4 | cliente | Toasts suelta/lote + accesibilidad + pruebas | — (fichero distinto de C2/C3) | S*, C1 |
| R | revisión + auditoría | Diff completo de M16, en paralelo (read-only) | todas | — |
| D1 | docs | Nota en ADR-0005 §11 (ventana y caducidad), ruta en ADR-0011, título de M16 en `implementation-plan.md:128` (ya no «por *polling*», INV G10) | R | — |

Los agentes de cliente van en secuencia entre sí (worktrees rotos); C4 puede ir antes que C1 si conviene.
