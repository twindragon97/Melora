# M15 · Cola, fairness y repriorización — discovery

Fecha: 2026-10-21. Autor: system-architect (solo lectura; sin código).
Leyenda: **O** observado · **I** inferido · **?** desconocido. Clasificación:
`clear` / `ambiguous` / `missing backend contract` / `future (Mxx)` / `unsupported`.
M = `Melora UI-UX Design/Melora App.dc.html`, D = `Melora App Desktop.dc.html`.
Sin herramientas web en esta pasada: toda comparación con Spotify u otras apps va
marcada **«a investigar»** y no se presenta como hecho.

---

## 1. Alcance de M15 y fronteras

**Definición:** «Cola, fairness y repriorización», depende de M14
(`implementation-plan.md:127`). Bloqueo de cierre: Scheduler Concurrency Gate
(`implementation-plan.md:416`, `:427`).

| Entra en M15 | Fuente |
|---|---|
| Planificador justo por usuario (virtual-time fair queueing, `V_u`, anclaje, renormalización) | ADR-0005 §5.1-§5.5 (L213-L330); `m13-download.md:76` lo difiere explícitamente a M15 |
| Serialización de la selección con advisory lock global (`classid 4`) en `READ COMMITTED` | ADR-0005 §5.9 (L378-L421); `advisory-lock-keys.md:29` |
| Tope de slots simultáneos por usuario + relajación sin competencia | ADR-0005 §5.10 (L423-L445) |
| Varios slots de descarga (`max_parallel_jobs`); hoy el worker hace un job a la vez | ADR-0005 §13 (L558-L559); `m14-download-all.md:365` («un job a la vez por worker hasta M15»); nota del orquestador bajo D-221 (`open-questions.md:3920`) |
| `effective_rank` materializado (`eff_local_rank`, `eff_bulk_created_at`, `eff_bulk_id`) y su recálculo bajo lock por usuario | ADR-0005 §16.6 (L741-L774); enmienda M14 «`eff_*` se crean en M15» (ADR-0005:966) |
| `POST /me/bulk-downloads/{id}/reorder` con `If-Match` sobre `revision`; `bulk.revision` deja de ser `null` | ADR-0011 §10.8 (L530, L537); `m14-download-all.md:55`, `:375`; `m19-realtime.md:254-255`; ADR-0027:258 |
| Acción `reprioritize_own` servida de verdad en filas `queued`, y la posición en **su** cola | ADR-0011 §10.6 (L465, L500) |
| El drenaje de diferidas pasa a recorrer **cada usuario en orden de `effective_rank`** (la rotación entre usuarios del drenador de M14 puede quedarse) | ADR-0005 §5.7 (L360); `m14-download-all.md:170-172` («la equidad de verdad es M15») |
| Pruebas del Scheduler Concurrency Gate (I1-I15) contra PostgreSQL real | ADR-0005 §15 (L601-L629) |
| **Por decidir (Q3):** «Pause my downloads» propio (D-57) | ADR-0005 §6 (L450-L456); `m14-review.md:53-54` («nada escribe `paused` hasta M15») |

| Frontera | Va a | Fuente |
|---|---|---|
| Download all, `BulkDownloadRequest`, cancelación de lote, idempotencia | **M14** (aprobado) | `implementation-plan.md:126`; `m14-download-all.md` |
| Progreso de lote (barra, métricas de velocidad/espacio) | **M16**, ya sobre el canal de M19 | `implementation-plan.md:151-156` (ajuste 7); `m14-download-all.md:362-363` |
| UI de la cola global, pausa global, reordenar la cola global, fijar `admin_priority`, pesos `w_u`, topes por usuario, atribución visible para admin, «Retry failed jobs» masivo | **M24c** | `implementation-plan.md:138`; D-35 (`open-questions.md:371`); ADR-0005 §12 (L550); `m13-download.md:80` |
| **Corte propuesto:** M15 implementa en el **algoritmo** el paso 1 (reserva administrativa; `admin_priority` ya existe en el esquema) y la pausa global como lectura de `queue_paused`, **sin UI ni endpoint para fijarlos**; M24c pone el endpoint y la pantalla | propia (I), coherente con el ajuste 6 del plan (`implementation-plan.md:149`): la infraestructura va en su milestone, la UI admin después. Ver T8 |
| Pause all / Clear finished de escritorio | M24c según la nota de M14 (`open-questions.md:3919`) — **reabierto en Q3** porque D-57 es una acción de usuario | |

---

## 2. Lo ya decidido (no se vuelve a preguntar)

| Fuente | Qué fija |
|---|---|
| D-35 (`open-questions.md:366-371`) | Listener reprioriza **solo lo suyo**; pausar/reordenar la cola global = admin |
| D-56 (`:533-539`) | Fair scheduling por usuario; rechazados máximo-de-solicitantes y repriorización inerte; admin puede fijar prioridad global |
| D-57 (`:541-546`) | Cuota de activas configurable; «Pause my downloads» solo afecta lo propio; job compartido no se detiene |
| D-82 §8, §9, §11, §15 (`:834-848`) | «Tracks download in the order you see them. Drag to reprioritise.»: orden visible = orden inicial del lote y **arrastrar** lo cambia; orden de lote ≠ cola global; lotes solapados sin sobrescribir; 500 pistas no monopolizan; `QUEUED` → repriorizar |
| D-83 §2 (`:864-867`) | Defaults aprobados `per_user_slot_share` 50 %, `claim_scan_limit` 16, `lock_timeout` 5 s, `classid` 1-5; se validan en el Gate |
| D-183 (`:3643-3646`) | En escritorio se **arrastra en la propia playlist para reordenar la playlist** (no la descarga) |
| ADR-0005 §4 (L181-L193) | Precedencia: `admin_priority` (acotada) → equidad → `effective_rank` → `created_at` |
| ADR-0005 §5.2-§5.3 (L225-L301) | Selección en dos sentencias + bucle con exclusión; cobro a **todos** los solicitantes activos |
| ADR-0005 §5.4 (L303-L322) | Anclaje `V_u := max(V_u, V_min_activos)`; crear lote no ancla |
| ADR-0005 §5.6 (L332-L338) | Reserva admin ≤ `admin_priority_max_share` (50 %), envejecimiento `max_queue_wait` (6 h) |
| ADR-0005 §5.8 (L368-L376) | El usuario ve **su** posición en **su** cola; nunca posición global, `V_u`, ni que un job es compartido; textos honestos de espera |
| ADR-0005 §6 (L447-L457) | Pausa propia sobre `job_requester`; no rebaja `V_u`; reanudar ancla bajo lock |
| ADR-0005 §16.5-§16.6 (L733-L774) | **Arrastrar reescribe `position` de ese lote**; `effective_rank = min_lex(position, -bulk.created_at, bulk.id)` |
| ADR-0011 §10.8 (L530, L537) | `reorder` con `item_order` completo + `If-Match`/`409`; idempotente; «`item_order` … es lo que la UI promete (…Drag to reprioritise)»; sin prioridad absoluta en el contrato |

---

## 3. Estado del código hoy (medido con grep)

| Hecho | Evidencia |
|---|---|
| Reclamación **FIFO global**: `WHERE state='queued' … ORDER BY next_attempt_at NULLS FIRST, first_eligible_at ASC LIMIT 1 FOR UPDATE SKIP LOCKED`, luego `UPDATE … WHERE state='queued'` | `MeloraServer/src/melora/acquisition/worker.py:416-434`, `_claim_next_job` L437-L480 |
| Sin reserva admin, sin cabezas por usuario, sin `V_u`, sin tope por usuario, sin advisory lock de scheduler | grep sin resultados de `virtual_time`/`user_scheduler_state`/`eff_local_rank` en `acquisition/`; `classid 3` y `4` no tienen constante en `data/advisory_lock.py:49-66` (existen 1, 2, 5, 6, 7, 8, 9) |
| **Un job a la vez**; sondeo cada 5 s (sin LISTEN) | `acquisition/settings.py:113-115`, `:97` |
| No existe `max_parallel_jobs` ni ajuste de concurrencia | `acquisition/settings.py` completo (`AcquisitionSettings`, `WorkerSettings`) |
| Esquema: `admin_priority` y `first_eligible_at` existen; `eff_*` omitidos a propósito; no hay `user_scheduler_state` | migración `0016_acquisition.py:8-9`, `:140`, `:183`; `0032_bulk_download.py:26` |
| `bulk_download_item.position` existe (≥0) | `0032_bulk_download.py:129`, `:165` |
| **El worker no puede leer `job_requester`**: `melora_worker` solo tiene SELECT/UPDATE sobre `acquisition_job` (+ `job_attempt`, `job_event`, `audio_asset`…) | `0016_acquisition.py:36-38`, `:368-376` |
| `job_requester` ya filtra `active`/`paused` en todas las consultas, pero **nada escribe `paused`** | `acquisition/store.py:262`, `:560`, `:671`, `:927`; `docs/quality/m14-review.md:53-54` |
| Drenador de M14: un item por usuario y vuelta, orden `position`, en `melora-api` con `classid 9` | `m14-download-all.md:170-172`; ADR-0005 enmienda §5.7 (L968-L973) |
| `item_order` ≠ `null` ⇒ 422 | `interfaces/http/routes/bulk_downloads.py:68-76` |
| `bulk.revision` se emite `None` | `m19-realtime.md:36`, `:222`, `:254-255` |
| Servidor lista `reprioritize_own` para `QUEUED` pero **lo filtra** porque no está en `SERVED_ACTIONS` | `interfaces/http/track_row.py:285`, `:293-295`, `:310` |
| **El servidor no emite ningún campo de posición en la cola propia** (ADR-0011 L465 lo promete para `queued`). Grep de `queue_position` en `MeloraServer/src` sin resultados; el nombre del campo en el contrato puede ser otro y hay que fijarlo | grep; ADR-0011 §10.6 L465 |
| Cliente: `TrackAction.reprioritise` lo **calcula localmente** para `queued` y al pulsarlo solo muestra el toast «Drag tracks in Downloads to reprioritise them» (desviación sin prototipo, `m9-playlists-discovery.md:76`) | `MeloraClient/lib/domain/track_list.dart:25`, `:43-44`, `:478-480`; `features/detail/detail_scaffold.dart:914-915`; `ui/strings/app_strings.dart:1445` |
| Cliente: nota «…Drag to reprioritise.» existe pero oculta | `app_strings.dart:1399`; `detail_scaffold.dart:208`; `playlist_screen.dart:192` |
| Cliente: `#n` en filas `queued` ya soportado en la vista (`queuePosition`), sin dato del servidor | `MeloraClient/lib/ui/track_row.dart:109`, `:133`, `:299` |
| Arrastre existente en el cliente: solo cola de reproducción y playlist (D-183) | `state/queue_controller.dart:252`; `features/shell/desktop_queue_panel.dart:168`; `features/playlists/reorder_playlist_item.dart:21` |

**Lo que falta, resumido:** tabla `user_scheduler_state`; columnas `eff_*`; clave
`classid 4`; selección justa + tope + reserva admin; worker multi-slot; endpoint
`reorder` + `revision`; acción `reprioritize_own` servida y campo de posición propia;
drenaje por `effective_rank` dentro de cada usuario; (si Q3) escritura de `paused`;
batería del Gate.

---

## 4. Scheduler Concurrency Gate (ADR-0005 §15, L601-L629)

**Condiciones de la prueba** (L604-L609): PostgreSQL **real** (el de `docker compose`), no
mocks ni SQLite · **conexiones/procesos concurrentes reales** ejecutando el camino de
claim de producción (un bucle de un hilo «no prueba nada») · **≥4 selectores** ·
dos topologías: **1 worker × N slots** y **N workers × 1 slot** · fallos inyectados:
`kill -9` con claim en vuelo, rollback forzado tras el cobro, expiración de lease.

| # | Invariante |
|---|---|
| I1 | Nunca dos jobs no terminales con el mismo `(track_id, variant_key)` |
| I2 | Ningún job reclamado por dos workers (un `JobAttempt` por `job_id`+`attempt_no`) |
| I3 | Ningún worker ocioso con jobs elegibles (K slots ocupados en tiempo acotado) |
| I4 | Ningún usuario supera `max_concurrent_jobs_per_user` con ≥2 activos |
| I5 | A con 2 000 jobs, B con 1: B servido en ≤ nº de usuarios activos claims (+ margen de la relajación) |
| I6 | Cobro y servicio atómicos (nº cobros = nº claims), con rollbacks y kills |
| I7 | Job compartido cobra exactamente una vez a cada solicitante activo |
| I8 | Pausar/reanudar en bucle no mejora la cuota |
| I9 | `max_active_requests_per_user` no se supera con N peticiones simultáneas |
| I10 | `kill -9` con el lock tomado no detiene la cola |
| I11 | Recuperación por lease no cobra dos veces ni pierde el cobro |
| I12 | «Download all» N veces en paralelo: un item por pista, una solicitud por job, sin duplicados |
| I13 | Lotes solapados: un job, una solicitud, dos relaciones; cancelar uno recalcula, cancelar ambos cancela |
| I14 | Reordenaciones concurrentes de lotes solapados: `effective_rank` = su derivación, orden total |
| I15 | Lote ≫ cuota se admite entero y las diferidas drenan en orden de `effective_rank`, aun perdiendo el disparador |

**Criterio de cierre (literal, L629):** la equidad no se declara correcta hasta que
**I3, I4, I5 e I6** pasen **de forma repetida** en **las dos topologías**; el lote no
se declara correcto hasta que **I12, I13, I14 e I15** pasen en las mismas condiciones.
Además valida los defaults de D-83 (`per_user_slot_share`, `claim_scan_limit`,
`lock_timeout`) y los `classid` (L602; D-83 §2).

Observaciones:
- I12-I15 son invariantes **de lote** que M14 entregó sin este Gate; M15 hereda
  probarlos. I8 solo es probable si entra la pausa propia (Q3).
- I14 e I15 cambian de forma con las enmiendas de M14 (drenador en `api` con
  `classid 9`, ítems con `track_id` nulo): la prueba debe escribirse contra lo
  enmendado, no contra el texto original de §5.7(c).
- Plan §19 (`implementation-plan.md:429`): los defaults `Pending approval` **bloquean
  cerrar** el milestone que los usa → Q4.

---

## 5. Inventario de interfaz (cola y prioridad)

| # | Elemento | M | D | Comportamiento | Clasificación |
|---|---|---|---|---|---|
| U1 | Nota de prioridad en el recuadro de estado de playlist | L931 (`priorityNote`), usada L1182; ES L996 | L886, usada L1086; ES L913 | M: «Tracks download in the order you see them. Drag to reprioritise.» D: «…Drag a row to reprioritise **the server queue**.» Solo texto | `ambiguous`: el texto de D contradice D-35/D-82 §8 (arrastre en la cola **del servidor**); M es compatible y es el que cita D-82. Pendiente desde `m14-download-all-ui.md` Q6 (L78-79) |
| U2 | Asa de arrastre para repriorizar | **No existe** en filas de detalle ni de Downloads | **No existe** | Las únicas asas `cursor:grab` son de la cola de **reproducción** (M L799, D L730) | `missing backend contract`; el gesto está **decidido** (D-82 §8, ADR-0005 §16.5) pero **sin dibujo** → Q1 |
| U3 | Arrastre en la playlist (escritorio) | — | (D-183) | Reordena la **playlist**, decidido | `clear`, pero **choca** con U1/U2 en playlists de escritorio (`m9-playlists-discovery.md:219`) → Q1 |
| U4 | `#n` en filas QUEUED de Downloads | L1136 `'#' + (o.pos‖4)`; `pos` = índice dentro del grupo QUEUED L1160 | L1064 `n: i+1` (índice dentro del grupo) | Índice de la fila dentro del grupo «Queued» | `clear` por ADR-0005 §5.8 (posición **en su cola**); `missing backend contract` (no hay campo, §3). Detalle: ¿cuentan las diferidas? → T5 |
| U5 | Grupos de Downloads por estado (Downloading/Queued/Failed + Needs your pick por D-220) | L1453-1454 | L1062-1065, L1172-1173 | Orden dentro del grupo = el del array | `clear`; el orden de «Queued» pasa a ser `effective_rank` (I) |
| U6 | Acción de fila `reprioritise` en QUEUED | No hay acción en prototipo; existe en contrato (ADR-0011 L465) y en el cliente (toast) | ídem | Hoy un toast que remite a un arrastre inexistente | `missing backend contract` → Q1 |
| U7 | «Pause all» / «Resume all» en Downloads | — | L353, L871, L1174-1175 | Conmuta un `paused` local; sin distinción de rol | `ambiguous`: M14 lo leyó como pausa global (admin, M24c); para un Listener encaja con **D-57 «Pause my downloads»** → Q3 |
| U8 | «Clear finished» | — | L354, L871 | Toast «List cleared» | fuera de M15 (no es cola ni prioridad); `future (M24c)` según M14 |
| U9 | Admin «Server download queue»: jobs por cuenta, «Pause the whole queue — Affects every account», «Maximum parallel jobs» = 2, «Retry failed jobs» | L949-963, L1282-1303, L1469 | **No existe** en D | Vista global con atribución | `future (M24c)`; **pero** «Maximum parallel jobs = 2» es el único valor del prototipo para la concurrencia → Q4 |
| U10 | Textos honestos de espera («hay otras descargas en esta instancia», «ya tienes el máximo simultáneo», «pausado por ti/por el administrador») | No existen | No existen | Exigidos por ADR-0005 §5.8 (L375-L376) | `ambiguous` (sin diseño; propuesta propia, no bloqueante) |
| U11 | Badge `n · downloads` | — | L54, L1140, L1143 | activas + en cola | `clear`; no cambia en M15 |

**Diferencias móvil/escritorio relevantes:** Pause all solo en D; admin de cola solo en M;
textos de la nota distintos; ninguno dibuja asa de repriorizar.

---

## 6. Preguntas para el owner (solo las que bloquean)

### Bloque A — Cómo se reprioriza (bloquea el diseño de UI y del contrato)

**Q1 · El arrastre en la lista ya está decidido; ¿qué hacemos donde choca?** — BLOQUEANTE
Ya decidido: D-82 §8 (`open-questions.md:834`) y ADR-0005 §16.5 (L735-L736) dicen que se
**arrastra en la lista** y eso reescribe el orden de **ese** lote; ADR-0011 L537 lo
recoge en el contrato. Lo nuevo es que **D-183** hizo que, en una **playlist de
escritorio**, arrastrar una fila reordene la playlist. En álbumes (ambos shells) y en el
detalle móvil (que reordena desde el editor, D-183) no hay choque. Además ningún
prototipo dibuja el asa (U2).
- (c) **Mantener el arrastre donde no choca** (álbumes, Liked y detalle móvil mientras hay
  lote activo) y, en playlist de escritorio, otra salida (p. ej. el arrastre de la playlist
  reordena la playlist **y** el lote a la vez, o la playlist no reprioriza).
- (a) **Sustituir el arrastre por una acción de fila «Download next»** en el menú de una
  fila `queued`, en Downloads y en el detalle; la nota U1 queda «Tracks download in the
  order you see them» sin «Drag». **Es una enmienda a D-82 §8 / ADR-0005 §16.5.**
- (b) **Arrastre en Downloads**, grupo «Queued», que reordena mi cola entre lotes (exige
  contrato nuevo, T2).
- (d) (a) + (c).

**Recomendación: (d)** — conservar lo decidido donde no choca y añadir «Download next»
como acción de fila, que resuelve la playlist de escritorio sin tocar D-183, sirve igual
en Downloads y cabe en el contrato (reescribir `position` del lote). Si el owner prefiere
una sola vía, (a). **Origen: propia, a investigar.** Conocimiento previo **no
verificado**: Spotify no expone una cola de descargas reordenable (descarga la lista en
su orden); gestores como JDownloader/qBittorrent usan «mover arriba/abajo/al principio»;
MeTube no reordena. Confirmar antes de citarlo como referencia.

**Q2 · Si tengo un «Download all» de 500 en marcha y pulso Download en una canción
suelta, ¿se adelanta?** — BLOQUEANTE (fija el rango de las peticiones sueltas, T2)
- (a) **Sí, va la siguiente** de lo mío (lo pedido a mano es lo más urgente).
- (b) No, va al final de lo mío (FIFO estricto).
- (c) Intercalada como si fuera un lote nuevo de 1 (entrelazado de ADR-0005 §16.6 L763).

**Recomendación: (a)**, que para una sola pista coincide en la práctica con (c) (el lote
más reciente gana el desempate). **Origen: propia**, coherente con lo ya escrito («se
sirve primero lo que el usuario acaba de pedir», ADR-0005 L763). A investigar: si
Spotify/YouTube Music priorizan una descarga suelta frente a una lista.

### Bloque B — Frontera con M24c

**Q3 · ¿Entra «Pause my downloads» (D-57) en M15, y el «Pause all» de escritorio pasa a
ser eso para un Listener?** — BLOQUEANTE (alcance)
- (a) **Sí**: M15 implementa la pausa propia (ADR-0005 §6) y «Pause all/Resume all» de
  escritorio la usa; móvil gana el mismo control en Downloads. La pausa global sigue en M24c.
- (b) Sí en servidor, pero sin botón hasta M24c.
- (c) No, todo lo de pausar va a M24c.

**Recomendación: (a)**. D-57 ya la decidió como acción de usuario, el ADR la especifica
completa, el invariante I8 del Gate solo se puede probar si existe, y el botón ya está en
el prototipo de escritorio. **Origen: D-57 + propia.** A investigar: Spotify no tiene
«pausar descargas» explícito (se controla por conexión); los gestores de descarga sí.

### Bloque C — Valores de arranque que el Gate necesita aprobados

**Q4 · Aprobar estos defaults (plan §19: un `Pending approval` bloquea cerrar M15).**
Salvo los de D-83, ninguno está en la tabla de `implementation-plan.md` §17.

| Ajuste | Propuesta | Origen |
|---|---|---|
| `max_parallel_jobs` (slots de la instancia) | **2** | prototipo admin «Maximum parallel jobs = 2» (M L1300); ADR-0005 §5.9 habla de 2-4 |
| `max_concurrent_jobs_per_user` | derivado: `max(1, floor(slots × 50 %))` = 1 con 2 slots | ADR-0005 §5.10 |
| `admin_priority_max_share` | 50 % (≥1 slot al pool justo) | ADR-0005 §5.6 |
| `max_queue_wait` (envejecimiento) | 6 h | ADR-0005 §5.6 |
| `fairness_cost_model` | `job_count` | ADR-0005 §5.1 |
| `max_active_requests_per_user` | **ya en la tabla como «sin fijar»** (`implementation-plan.md:399`); hoy `None` = sin cuota (`settings.py:43`) | D-57 |

Opciones: (a) **aprobar la propuesta tal cual**; (b) aprobar con `max_parallel_jobs = 1`
en producción hasta medir YouTube (el Gate se prueba igual con slots de prueba);
(c) aprobar y fijar además una cifra para `max_active_requests_per_user`.
**Recomendación: (a)**, con el riesgo de T4 (anti-bot con 2 descargas simultáneas) a
medir en el paquete de prueba. **Origen: ADR-0005 + prototipo.**

**No bloqueantes (propuestas para enseñar en el paquete):** `#n` = posición en **mi**
cola (ADR §5.8); textos honestos de espera de U10 (propios); nota U1 con el texto de M,
sin «the server queue».

---

### Investigación de referencias (orquestador, 2026-10-21)

Hecha por la regla `look-at-spotify-first.md` para Q1–Q3. **Fuentes de terceros (foros), no
documentación oficial**: no se encontró documentación oficial ni en un sentido ni en otro.

- **Spotify — sin reordenar ni priorizar descargas.** No aparece ninguna opción para cambiar el
  orden de la cola de descargas; los hilos de la comunidad tratan del orden **de visualización**
  offline, no de la cola ([Offline content order](https://community.spotify.com/t5/Android/Offline-Content-order/m-p/4853049/highlight/true),
  [Playlist order changes when offline](https://community.spotify.com/t5/iOS-iPhone-iPad/Playlist-order-changes-when-offline/m-p/5027702/highlight/true)).
- **Spotify — sin «pausar descargas».** En Windows la pregunta «cómo pausar descargas» no tiene
  control descrito ([hilo](https://community.spotify.com/t5/Desktop-Windows/How-do-you-pause-downloads-on-Windows-10/m-p/5056620/highlight/true));
  un usuario cuenta que no pudo quitar elementos de la cola ([hilo](https://community.spotify.com/t5/Android/Any-way-to-force-Spotify-to-stop-searching-for-Internet/m-p/4868463));
  lo más parecido es el **modo sin conexión** (ajustes de reproducción), que no es una pausa de cola.
- **YouTube Music:** nada que confirme reordenar o pausar descargas; lo que hay es el arrastre
  de la cola **de reproducción** ([9to5Google, 2018](https://9to5google.com/2018/05/03/youtube-music-queue-redesign-player/)).
- **Gestores de descarga:** ytdlnis reordena arrastrando ([docs](https://ytdlnis.org/docs/guides/download-queue));
  Musika ofrece pausar, reanudar y cancelar, con reordenar «próximamente»
  ([docs](https://www.mintlify.com/jed1boy/Musika/features/offline-playback)).

**Lectura:** las apps de streaming tratan la descarga como algo que pasa solo, en el orden de la
lista; reordenar y pausar es cosa de gestores de descarga. Melora es ambas cosas (comparte un
servidor y una cola entre usuarios), así que las respuestas de Q1–Q3 son **propias**, con los
gestores como referencia y la estructura «en el orden que ves» de Spotify como base.

## 7. Ambigüedades técnicas (para ADR, no del owner)

**T1 · Quién ejecuta la selección justa — la mayor decisión de M15.** La consulta del
§5.2.3 (ADR-0005 L263-L282) une `job_requester` y cobra en `user_scheduler_state`, pero
`melora_worker` no tiene permisos sobre datos privados (`0016_acquisition.py:36-38`,
`:368-376`; ADR-0003 frontera 7), y M14 movió el drenador a `melora-api` exactamente por
eso (ADR-0005 enmienda §5.7, L968-L973). Opciones:
- (a) **Función SQL `SECURITY DEFINER`** propiedad del rol de app, `claim_jobs(worker_id, k)`,
  que devuelve solo `job_id`/`track_id`/`variant_key`; el worker no ve usuarios. Mínimo
  cambio de topología.
- (b) **Despachador en `melora-api`** que asigna bajo `classid 4`, y el worker solo reclama
  lo asignado. Más piezas, latencia extra, dos procesos en el camino crítico.
- (c) Conceder SELECT a `melora_worker` sobre `job_requester`/`user_scheduler_state`:
  **contradice la frontera 7**; descartable salvo enmienda de ADR-0003.
Inclinación: (a). Requiere ADR (enmienda a ADR-0005 §5.9/§9 y a ADR-0003 frontera 7) y que
cobro y reclamación sigan en **una** transacción (I6).

**T2 · Rango de peticiones sin lote.** §16.6 deriva `effective_rank` solo de relaciones de
lote, y M14 decidió no persistir la pista suelta como lote de 1 (ADR-0005:944-949): una
petición desde búsqueda tiene `R(u,j) = ∅`. Además `ensure_playable` sigue sin `bulk_id`
(`m14-download-all.md:379-382`, «para M15 si el rango lo necesita»). Hay que fijar un
`effective_rank` sintético para sueltas (p. ej. `(0, -requested_at, job_id)`) según Q2, o
volver a persistir lotes de 1. Si Q1 elige arrastre entre lotes en Downloads (b), hace
falta además un contrato de **orden propio del usuario** distinto de
`/bulk-downloads/{id}/reorder`; y «Download next» sobre una pista en varios lotes debe
decidir qué lotes reescribe (propuesta: todos los lotes activos del usuario que la contienen).

**T3 · Worker multi-slot y topologías del Gate.** Hoy `run_forever` procesa un job
(`settings.py:113-115`). Hace falta: N tareas por proceso, heartbeat y plazo por job,
`max_parallel_jobs` global (slots × workers) y la variante N procesos × 1 slot para el
Gate. Decidir si el claim en lote (§5.9(c), k slots en una transacción) entra o se reclama
de uno en uno. Cambiar el sondeo de 5 s por `LISTEN` es opcional (I3 lo mide).

**T4 · Riesgo de proveedor con descargas paralelas.** El pacing por proveedor es de
instancia (ADR-0005 §13, L560) y M13 ya vio 403 anti-bot (`m13-download.md` §4.5.1). Con 2
slots puede empeorar. No es una decisión de M15, es un riesgo a medir; la equidad no lo
corrige.

**T5 · Posición propia (`#n`) y diferidas.** Falta el campo en el contrato (§3). ¿Cuenta
solo `job_requester` activos o también items `deferred` (`acquisition_job: false`,
ADR-0011 L519)? Afecta a la coherencia de `#n` cuando una diferida se admite. Propuesta:
contar ambas en orden de `effective_rank`.

**T6 · Eventos en tiempo real del reordenado.** Un reorder cambia `#n` de muchas filas:
decidir si M19 emite un evento de lote con `revision` (y el cliente relee) o N eventos de
fila (coalescencia, ADR-0005 «Qué queda abierto» 11). `bulk.revision` hoy `null`
(ADR-0027:258). Y cada claim cambia el `#n` de las pistas restantes del usuario.

**T7 · Orden de locks.** El drenador sostiene `classid 9` y toma `5` por usuario; el reorder
toma `5`; el claim tomará `4`. ADR-0005 §5.9(b) exige orden fijo «usuario antes que
scheduler» y prefiere que ninguna transacción tome ambos. Hay que actualizar
`advisory-lock-keys.md` (abierto desde ADR-0005 «Qué queda abierto» 10) y verificar que el
anclaje de §5.4 —que ocurre en la admisión, bajo `5`, pero escribe `V_u`, que exige `4`—
no obligue a tomar las dos claves en la misma transacción.

**T8 · Alcance del paso 1 (reserva admin) sin UI.** Implementar la reserva y la pausa global
como lectura en M15 (probadas con SQL de fixture) o dejar el paso 1 entero a M24c.
Propuesta: implementarlo en M15 para no reabrir el algoritmo serializado después.

**T9 · Reorder parcial.** El contrato exige `item_order` completo. Con «Download next» el
cliente tendría que mandar el lote entero para mover una pista. Decidir si se añade una
forma compacta (`{item_id, to: "top"}`) como extensión aditiva (plan §16).
