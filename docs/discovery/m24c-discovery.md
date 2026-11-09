# M24c · Administración de descargas — descubrimiento

Fecha: 2026-11-09. Alcance del plan (`docs/implementation-plan.md:138`): «cola global, pausa y reanudación,
reordenar prioridades, atribución visible para admin». Depende de M24a y M15 (aprobados).

Convención: **(O)** observado en una fuente con línea; **(I)** inferido; **(?)** desconocido. Las preguntas
marcadas **BLOQUEANTE** cambian navegación, datos, permisos o comportamiento.

Abreviaturas: M = `Melora UI-UX Design/Melora App.dc.html`; D = `Melora UI-UX Design/Melora App Desktop.dc.html`.

---

## 0. Lo ya decidido (no se vuelve a preguntar)

| Fuente | Qué fija |
|---|---|
| D-35 (`open-questions.md:366-371`) | Pausar toda la cola, reordenar la cola global, cancelar jobs globalmente y cambiar la concurrencia son operaciones **administrativas** |
| ADR-0005 §12 (`0005-jobs-and-downloads.md:550`) | `downloads.queue.read` = vista global con atribución; `downloads.queue.manage` = cancelar y reordenar globalmente, fijar `admin_priority`, **pausar la cola global**; `downloads.settings.manage` = concurrencia, calidad, cuotas, `per_user_slot_share`, `claim_scan_limit`, pesos, retención de atribución |
| ADR-0005 L177, L680, L808 | La atribución sólo la ve quien tiene `downloads.queue.read`; ninguna consulta que llegue a un usuario sin ese permiso se calcula sobre el estado global |
| ADR-0005 L468 | Cancelación administrativa global: cancela el job, marca a todos los solicitantes `cancelled` con motivo administrativo, auditada con el **número** de solicitantes, nunca su identidad (D-45, D-85) |
| D-58 / ADR-0005 §14 (L572, L589) | La atribución caduca a los 30 días del estado terminal; pasado el plazo la vista admin **no puede** responder «quién pidió esto». Efecto buscado |
| ADR-0028 §1 (L56-74) | **Tres pausas independientes**: propia (`user_scheduler_state.paused_at`, D-229), freno automático (`acquisition_scheduler.brake_*`, D-230) y pausa global de admin (`acquisition_scheduler.admin_paused_at`). Ninguna levanta a otra; lo que ya descarga termina |
| ADR-0028 §1 (L110-122) | Texto del Listener con la pausa global: `queue_wait = paused_by_admin` → «Downloads are paused by the administrator». `slowed_down` no dice el motivo del freno: el motivo es del administrador |
| D-229 (`open-questions.md:3976-3981`) | «Pause all / Resume all» de Downloads = pausa **propia** (M15). Pausar la cola de **todos** es M24c |
| ADR-0028 §4.2 (L663-665), «Qué queda abierto» 4-5 (L921-922) | El evento de salud sólo va al log en M15; persistirlo y su pantalla, y el endpoint/pantalla de `max_parallel_jobs`, ritmo y pausa global, son M24c |
| ADR-0006 §8 (`0006-auth-sessions-permissions.md:252`) | La lista de operaciones críticas (reautenticación ≤ 5 min) **no** incluye ninguna operación de cola ni de concurrencia |
| D-327 (`open-questions.md:5069-5076`) | M24c es uno de los milestones pendientes del plan, antes de las mejoras |
| Patrón de M24a (D-327 punto 9, Q-2) | Pantallas nuevas: primero maquetas HTML móvil + escritorio aprobadas por el owner, luego fuente 1:1 |

---

## 1. Inventario

### 1.1 Lo que dibuja el prototipo (sólo móvil)

| # | Elemento | Fuente (O) | Texto exacto | Qué hace en el prototipo | Clase |
|---|---|---|---|---|---|
| I1 | Fila de entrada en el bloque admin del perfil | M L1469; textos L963, L959; ES L1028 | «Server download queue» · sub «All users · N job(s)» o «The server queue is empty» | Navega a la subpantalla `admQueue`. `N` = `liveJobs` (descargando + en cola, global) | `missing backend contract` (no hay endpoint que dé el número) |
| I2 | Cabecera de la subpantalla | M L1281, L949; ES L1014 | «Server download queue» / «Every job the server is working on, across all accounts.»; `isAdmin: true` (insignia Admin) | Estática | `clear` |
| I3 | Dos cifras | M L1282 | «Downloading» N (azul `#7FB0FF`) · «Queued» N (ámbar `#FFC46B`) | Cuenta global de jobs por estado | `missing backend contract` |
| I4 | Sección «Jobs by account» / «Trabajos por cuenta» | M L1284-1296; `tagRow` L1208 | Por cuenta: avatar con iniciales y degradado, nombre, «N jobs»/«1 job», etiqueta «active» (azul) si alguno descarga o «queued» (ámbar) | Una fila **por cuenta**, nunca por job. Tocar = toast con el nombre (`this.say(label)`), es decir **sin destino** | `missing backend contract`; el toque es (?) → P1 |
| I5 | Estado vacío | M L959, L1296 | «The server queue is empty» / «Nothing is downloading for any account right now.» | Fila sin acción | `clear` |
| I6 | Interruptor de pausa global | M L1299, L954; estado inicial `queuePaused: false` L1045 | «Pause the whole queue» · sub «Affects every account» / «Afecta a todas las cuentas» | Conmuta un booleano local, sin confirmación | `missing backend contract` (columna y lector existen; falta escritor) |
| I7 | «Maximum parallel jobs» | M L1300, L954 | Valor «2» a la derecha, fila navegable | Toast con la etiqueta; **no hay editor dibujado** | `ambiguous` → P6 |
| I8 | «Retry failed jobs» | M L1301, L954 | Sin valor | Toast con la etiqueta; ni confirmación, ni recuento, ni resultado | `ambiguous` → P5 |
| I9 | Insignia y aviso del bloque admin | M L961 | «Server administration» · «Admin» · «You manage music.melora.io. These controls affect every account on the server.» | Ya entregado en M24a | `clear` |

### 1.2 Lo que el plan o las decisiones implican y el prototipo no dibuja

| # | Elemento | Fuente | Clase |
|---|---|---|---|
| I10 | **Reordenar prioridades** globales = fijar `acquisition_job.admin_priority` | plan L138; D-35; ADR-0005 §12; lector 0037:253-265 (`ORDER BY admin_priority DESC, created_at, id`) | `missing backend contract`; sin superficie visual → P2 BLOQUEANTE |
| I11 | Cancelación administrativa global | D-35; ADR-0005 L468 | `ambiguous`: decidida, fuera de la línea del plan y del prototipo → P9 |
| I12 | Vista **por job** (pista, estado, solicitantes) | plan «atribución visible»; ADR-0005 L177 | `ambiguous`: el prototipo sólo agrega por cuenta (I4) → P1 BLOQUEANTE |
| I13 | Estado del freno y evento de salud visibles al admin | ADR-0028 §4.2 L663-665, L921 | `missing backend contract`; sin diseño → P3, P7 |
| I14 | Otros ajustes de `downloads.settings.manage`: `per_user_slot_share`, `max_active_requests_per_user`, ritmo (`start_interval_ms`, `start_jitter`), `admin_priority_max_share`, `max_queue_wait_s`, pesos `w_u`, retención de atribución | ADR-0005 §12, L429; ADR-0028 §2.1 | `future` → P13 |
| I15 | Texto del Listener con la pausa global | `queue_wait = paused_by_admin` en `download_rows.py`; cliente `app_strings.dart`, `downloads_responses.dart` | `clear` (ya existe; M24c sólo lo activa al escribir `admin_paused_at`) |
| I16 | **Escritorio**: pantalla de cola admin | D no tiene administración (grep sin `admin`); `docs/design/m24a-desktop.html` y `m24a-mobile.html` no tienen nada de cola | `ambiguous`: sin fuente visual → P8 BLOQUEANTE |
| I17 | «Clear finished» de escritorio | D L354, L871; M14 lo mandó a M24c (`open-questions.md:3919`); el cliente lo **retiró** a propósito: `desktop_downloads_screen.dart:10` («lo terminado ya sale de la lista solo») | `unsupported` (retirado). Propuesta: cerrar el puntero de la nota de M14 |
| I18 | «Pause all / Resume all» de Downloads | D L353, L1174-1175; D-229 | `clear`, fuera de M24c (pausa propia, M15) |
| I19 | Nota de prioridad de escritorio «…Drag a row to reprioritise **the server queue**.» | D L886 | `ambiguous`: habla de la cola del servidor, que para un Listener no existe (D-35). Era U1/Q1 de M15; (?) si quedó resuelto allí → P14 |
| I20 | Actualización en vivo de la vista admin | ADR-0028 L903 (la pausa admin llega a la UI con el sondeo); canal M19 | `ambiguous` → P11 |

**Recuento:** `clear` 5 (I2, I5, I9, I15, I18) · `ambiguous` 7 (I7, I8, I11, I12, I16, I19, I20) ·
`missing backend contract` 6 (I1, I3, I4, I6, I10, I13) · `future` 1 (I14) · `unsupported` 1 (I17). Total 20.

**Diferencias móvil/escritorio:** el prototipo de escritorio no tiene administración ninguna; el cliente ya la
tiene (decisión de M24a) y en escritorio enlaza a la cola desde Settings
(`desktop_settings_screen.dart:357-362`, `Routes.adminSection('queue')`), pero la vista que pinta,
`_QueueView`, es la móvil (`admin_screen.dart:871`, `:903`, `shell: MeloraShell.mobile` fijo).

---

## 2. Lo que ya existe y lo que falta

### 2.1 Servidor (O)

| Pieza | Evidencia | Estado |
|---|---|---|
| Fila única `acquisition_scheduler` | migración `0035_download_scheduler_schema.py` (≈L90-125); ADR-0028 §2.1 L133-163 | Existe. Config: `max_parallel_jobs` (DEFAULT 2, `CHECK ≥ 1`, sin tope superior), `per_user_slot_share`, `start_interval_ms`, `start_jitter`, `admin_priority_max_share` (`CHECK 0..1`), `max_queue_wait_s`, `claim_scan_limit`, `brake_*`. Estado: `brake_level`, `brake_until`, `brake_reason`, `clean_since_brake`, `last_signal_at`. **Pausa global: `admin_paused_at timestamptz NULL`** (L118) — el encargo la llama `queue_paused`; el nombre real es `admin_paused_at` |
| Lector de la pausa global | `0037_download_scheduler_claim.py:161` (`IF s.admin_paused_at IS NOT NULL`); `acquisition/store.py:1325` (`is_admin_paused` → `queue_wait`) | Existe; **ningún escritor** |
| `admin_priority` | `0016_acquisition.py:140` (int NULL); reserva admin `0037:178` (`floor(cap·share)` recortada a `cap-1`), selección `0037:253-265`; excluida del tope por usuario `0037:304` | Lector existe. **`melora_app` tiene `REVOKE UPDATE` sobre la columna** (`0035:24`, `m15-queue.md:81`, `m15-review.md:61` D3-A2): M24c necesita **migración** que la conceda, no sólo endpoint |
| Lectura de `max_parallel_jobs` | `0037` (`cap := CASE WHEN brake_level > 0 THEN 1 ELSE max_parallel_jobs END`, ADR-0028 L303); el worker recorta sus slots a `[1, max_parallel_jobs]` (ADR-0028 L269-270) | Lector existe; escritor sólo la migración |
| Evento de salud | `acquisition/worker.py:438-443` `_SCHEDULER_HEALTH_EVENTS = (brake_started, bot_check, unavailable_streak_brake, unavailable_streak_single_requester)`; `_log_scheduler_health` L529-538 (sólo `logger.warning`, sin job ni usuario) | Sólo log. Persistir exige tabla nueva **y** grant de INSERT al rol del worker (hoy sólo tiene SELECT/UPDATE sobre sus tablas, `0016:368-376`, `0038`) |
| Reintento de un job fallido | `store.retry_failed_job` (`store.py:433`), llamado desde `service.py:655` por `POST /me/downloads` | Por job y por usuario. Defecto abierto: `improvements.md` §13 (L1194-1198) — reencola el job **de todos**, fuera de su cuota, y voltea su fila `failed`→`queued` (fuga D-34/D-83). Un reintento masivo de admin lo multiplica |
| Permisos | `identity/permissions.py:61-63` (`DOWNLOADS_QUEUE_READ`, `_QUEUE_MANAGE`, `_SETTINGS_MANAGE`), en paquetes Admin (L110-112) y Owner (todos) | Existen; **ninguna ruta los usa** (grep en `src`). No están en `REVOCABLE_PERMISSIONS` (L271, sólo `downloads.request`) |
| Rutas admin | `interfaces/http/routes/admin_*.py`; `admin_status.py` sólo almacenamiento (`SERVER_STATUS_READ`); `admin_settings.py` = patrón de recurso de una fila con `PUT` idempotente y auditoría estricta | No hay ninguna ruta de cola ni de planificador |
| `user_scheduler_state` | ADR-0028 L165-172 | Sin columna `weight` a propósito (sin escritor). Pesos `w_u` = futuro |

### 2.2 Cliente (O)

| Pieza | Evidencia | Estado |
|---|---|---|
| `_QueueView` (cifras, «Jobs by account», interruptor) | `features/admin/admin_screen.dart:794-919` | **Mock** sobre `mock_admin.dart:110` (`globalDownloadQueue`) y `admin_controller.dart:337-342` (`pauseGlobalQueue` sólo cambia estado local). Pinta I2-I6; **no pinta I7 ni I8** |
| Entrada en perfil móvil y en Settings de escritorio | `profile_screen.dart:437`; `desktop_settings_screen.dart:340-362` | Mock (`countLiveJobs` sobre el mock) |
| Texto `paused_by_admin` | `app_strings.dart`, `downloads_responses.dart`, `pause_all_optimism.dart` | Existe |

### 2.3 Lo que falta (resumen)

- **Endpoints** (I): `GET /admin/downloads/queue` (cifras + agregado por cuenta [+ jobs, según P1]) con
  `downloads.queue.read`; `PUT`/`DELETE` de la pausa global con `downloads.queue.manage`;
  `GET`/`PUT` de `max_parallel_jobs` con `downloads.settings.manage`; `POST` de reintento masivo; escritor de
  `admin_priority`; lectura del freno/salud.
- **Migraciones**: grant de `UPDATE (admin_priority)` a `melora_app`; tabla de eventos de salud + grant al
  worker (si P7); tope superior de `max_parallel_jobs` en `CHECK` (si P6).
- **Auditoría**: tipos de evento nuevos en el registro de M24a (P10).
- **Diseño**: pantalla de escritorio; editor de concurrencia; confirmación de reintento; superficie de
  prioridad; fila de salud.
- **Cliente**: sustituir el mock, añadir I7/I8, shell de escritorio.

---

## 3. Troceado propuesto (estilo M24a-1..6)

Cada pieza = servidor + pruebas, y en otro encargo cliente; integración aparte (`agent-boundaries.md`).

| Pieza | Contenido | Depende de |
|---|---|---|
| **M24c-0** | Maquetas HTML de las pantallas nuevas (escritorio entero; en móvil sólo lo que el prototipo no dibuja: editor de concurrencia, confirmación de reintento, prioridad, salud) aprobadas por el owner | P1, P2, P8 |
| **M24c-1** | **Pausa global**: escritor de `admin_paused_at`, `GET`/`PUT`/`DELETE`, auditoría, interruptor real en móvil y escritorio. El Listener ya ve `paused_by_admin`. La pieza más pequeña con valor | P3, P4, P10 |
| **M24c-2** | **Vista de la cola**: endpoint de cifras y agregado por cuenta (I1, I3, I4, I5) sobre `downloads.queue.read`, respetando D-58; el cliente deja el mock | P1, P11 |
| **M24c-3** | **Concurrencia**: `GET`/`PUT` de `max_parallel_jobs` con tope, editor | P6 |
| **M24c-4** | **Reintentar fallidos** masivo, tras decidir `improvements.md` §13 | P5 |
| **M24c-5** | **Prioridad global**: migración de grant + escritor de `admin_priority` + lista de jobs de una cuenta (si P1 la quiere) | P1, P2 |
| **M24c-6** | **Salud**: estado del freno legible y, si P7, persistencia del evento | P3, P7 |
| (M24c-7) | Cancelación global, sólo si P9 la mete | P9 |

Orden recomendado: 0 → 1 → 2 → 3 → 6 → 4 → 5. La 5 es la que más contrato nuevo exige y la que menos
dibuja el prototipo.

---

## 4. Preguntas de producto

Referencia (`look-at-spotify-first.md`): **Spotify no tiene cola global de administración**; tampoco
YouTube Music ni Apple Music. Toda recomendación de abajo es **propia y sin verificar** hasta que se haga la
investigación del §5.

**P1 · ¿Qué ve el admin: agregado por cuenta o lista de jobs?** — BLOQUEANTE (datos y navegación)
El prototipo sólo agrega por cuenta (I4) y el toque no lleva a nada.
- (a) **Agregado por cuenta como el prototipo, y tocar una cuenta abre sus jobs vivos** (pista, artista,
  estado, progreso; sin mostrar si el job lo comparten otras cuentas).
- (b) Sólo el agregado, sin detalle (lo mínimo que dibuja el prototipo).
- (c) Lista plana de jobs con todos sus solicitantes.
**Recomendación: (a).** Cumple «atribución visible» sin exponer más de lo necesario (ADR-0005 L25: la
atribución existe para operar, no para vigilar) y da el sitio natural a priorizar y cancelar. (c) revela en
una pantalla qué escucha cada cuenta y qué comparten. Un job compartido aparecería en dos cuentas: hay que
decir si cuenta doble en las cifras (I3 cuenta jobs, no solicitudes).

**P2 · ¿Cómo se «reordena» la cola global?** — BLOQUEANTE (contrato y diseño)
En el servidor sólo puede ser `admin_priority` (int, `DESC`), con la reserva acotada al 50 % (D-231).
- (a) **Acción por job «Download next» / «Remove priority»** (pone o quita `admin_priority`), en el detalle de P1(a).
- (b) Niveles fijos Alta/Normal/Baja (estilo SABnzbd/qBittorrent).
- (c) Arrastrar en una lista global.
- (d) Subir/bajar.
**Recomendación: (a).** Un solo nivel encaja con cómo se lee hoy la columna y con el «Download next» que
M15 propuso para el Listener; arrastrar exige una lista global que el prototipo no tiene y un orden total
que el algoritmo no garantiza (equidad por encima del rango). Sin verificar: cómo lo hacen Lidarr/SABnzbd.

**P3 · ¿La pantalla distingue la pausa del admin del freno automático?** — BLOQUEANTE (comportamiento)
Los datos ya son independientes (ADR-0028 §1). Queda la UI.
- (a) **El interruptor es sólo la pausa del admin; debajo, una fila de estado de sólo lectura** cuando hay
  freno: «Slowed down until 14:32 — YouTube rate limit» (motivo visible al admin) o «Downloading one at a
  time».
- (b) El interruptor refleja ambas cosas.
- (c) El freno no se muestra.
**Recomendación: (a).** (b) haría que quitar la pausa pareciera no funcionar mientras el freno sigue.

**P4 · ¿Quién puede?** — BLOQUEANTE (permisos)
- (a) **Admin y Owner por paquete, como hoy; nada retirable.** Una sola pantalla mezcla tres permisos: la
  fila que el actor no puede usar se oculta (o se deshabilita con motivo, como la ficha de usuario de M24a).
- (b) Añadir `downloads.queue.manage` a `REVOCABLE_PERMISSIONS`.
- (c) Sólo Owner para la concurrencia.
**Recomendación: (a).** Hoy los paquetes no permiten que un actor tenga uno sin los otros, pero la UI debe
leer `permissions[]` y no el rol (ADR-0006 §1).

**P5 · ¿«Retry failed jobs» es masivo?** — BLOQUEANTE (comportamiento y privacidad)
- (a) **Masivo, con confirmación que dice cuántos** («Retry 7 failed downloads?»), excluyendo los fallos
  permanentes (`failure_class` no reintentable) y **sólo tras cerrar `improvements.md` §13** (que reencolar
  no voltee en silencio la fila de los demás solicitantes ni salte su cuota).
- (b) Por job, desde el detalle de P1.
- (c) Masivo sin filtro.
**Recomendación: (a).** (?) Ventana: ¿todos los fallidos que aún existen o sólo los de las últimas N horas?
La atribución de jobs terminales caduca a 30 días (D-58).

**P6 · ¿Se edita «Maximum parallel jobs» y con qué tope?** — BLOQUEANTE (comportamiento)
Hoy `CHECK ≥ 1` sin tope superior; con el freno el `cap` cae a 1 automáticamente.
- (a) **Editable, selector 1..4**, con aviso de que más paralelo acerca el freno de YouTube; tope también en
  el `CHECK`.
- (b) Sólo lectura (lo cambia la configuración del servidor).
- (c) Editable sin tope práctico.
**Recomendación: (a).** D-230 fijó 2 por el riesgo de bloqueo; el tope 4 es propio y sin medir. (?) ¿Debe
la pantalla mostrar también el tope por usuario derivado (`per_user_slot_share`)?

**P7 · ¿Se persiste y se muestra el evento de salud?** — no bloqueante para M24c-1..3
- (a) **Tabla de eventos sin datos de usuario** (tipo, nivel, motivo, instante), retención corta (30 días),
  y una fila «Last slowdown: …» en la pantalla.
- (b) Sólo el estado actual del freno (lo que ya hay en `acquisition_scheduler`), sin historial.
- (c) Seguir sólo en el log.
**Recomendación: (b) en M24c, (a) a mejoras.** (b) no necesita tabla ni grant nuevo al worker y responde a
la pregunta útil («¿por qué no descarga?»).

**P8 · ¿Escritorio con diseño propio?** — BLOQUEANTE (navegación)
- (a) **Maquetas HTML de escritorio primero (M24c-0)**, como en M24a.
- (b) Reutilizar la vista móvil en el panel de escritorio, como hoy.
**Recomendación: (a).** Es el patrón aprobado en D-327 punto 9.

**P9 · ¿Entra la cancelación global?** — no bloqueante
- (a) **Fuera de M24c, a mejoras**: no está en la línea del plan ni en el prototipo.
- (b) Dentro, por job desde P1(a), auditada con el número de solicitantes (ADR-0005 L468).
**Recomendación: (a)**, salvo que el owner la quiera para limpiar jobs atascados.

**P10 · ¿Se auditan estas acciones y piden reautenticación?** — BLOQUEANTE (permisos y comportamiento)
- (a) **Auditadas en el registro de M24a** (pausar, reanudar, cambiar concurrencia, reintento masivo con su
  número, priorizar), sin identidad de solicitantes; **sin reautenticación** (ADR-0006 §8 no las lista).
- (b) Auditadas y con reautenticación.
- (c) Sin auditar.
**Recomendación: (a).**

**P11 · ¿La vista se actualiza sola?** — no bloqueante
- (a) **Carga al abrir y sondeo cada pocos segundos mientras está abierta**; tiempo real por M19 después.
- (b) Tiempo real desde el principio (un evento admin nuevo en el canal de M19).
- (c) Sólo al abrir y al tirar para refrescar.
**Recomendación: (a).**

**P12 · ¿La pausa global pide confirmación?** — no bloqueante
El prototipo conmuta sin preguntar. **Recomendación:** sin diálogo, pero con la regla de `ui-feedback.md`
(cambio visible inmediato y aviso de que afecta a todas las cuentas). Alternativa: diálogo de confirmación.

**P13 · ¿Entran otros ajustes (`per_user_slot_share`, ritmo, cuotas, retención de atribución)?** — no bloqueante
**Recomendación: no**, a mejoras; el prototipo sólo dibuja la concurrencia.

**P14 · La nota de escritorio «Drag a row to reprioritise the server queue» (D L886)** — no bloqueante
(?) No verificado en este encargo si M15 la resolvió (U1/Q1 de `m15-queue-discovery.md`). Si sigue, la
palabra «server queue» promete al Listener algo de M24c. **Recomendación:** comprobar y, si sigue, alinear
con el texto móvil.

---

## 5. Investigación pendiente (para el orquestador; sin WebSearch aquí)

- **Lidarr / Sonarr** (Activity → Queue): columnas por elemento, acciones «Remove», «Blocklist», «Retry»,
  existencia de «retry all», filtros de fallidos.
- **SABnzbd**: pausa global con temporizador («pause for N minutes»), prioridades Force/High/Normal/Low,
  mover arriba/abajo, límite de descargas simultáneas.
- **qBittorrent**: pausa global vs por elemento, «queueing» con máximo de descargas activas, mover
  arriba/abajo/al principio.
- **Jellyfin / Navidrome**: dónde ven los admins las tareas programadas y su estado; si atribuyen actividad
  a usuarios en el panel.
- **MeTube / yt-dlp frontends**: cómo muestran el bloqueo de YouTube y si tienen «retry failed».

Lo que hay que sacar: (1) si la prioridad es un nivel o una posición; (2) si «retry all» confirma y filtra;
(3) si la pausa global y la limitación automática se muestran separadas.

### 5.1 Resultado (orquestador, 2026-11-09)

**Fuentes oficiales**
- **SABnzbd** ([API](https://www.sabnzbd.org/wiki/configuration/4.2/api),
  [Switches](https://sabnzbd.org/wiki/configuration/4.2/switches)):
  - **Pausas.** La pausa global y la de cada trabajo son llamadas distintas, y reanudar la cola no reanuda los
    trabajos pausados uno a uno.
  - **Orden.** Se cambia **por posición**: mover un trabajo a un índice, siendo el 0 arriba, o intercambiar dos.
  - **Prioridad.** Existe además una prioridad por niveles, con «Force» para saltarse la cola. Así que tiene las
    dos cosas: nivel y posición.
- **Lidarr** ([Activity, wiki de Servarr](https://wiki.servarr.com/Lidarr_Activity)):
  - la cola es la del cliente de descargas;
  - un fallo se gestiona con «Remove» y la lista de bloqueo, y se reintenta quitando la entrada de esa lista;
  - Lidarr **no sabe qué usuario pidió cada cosa**.
- **Overseerr** ([users](https://docs.overseerr.dev/using-overseerr/users)): es la capa de peticiones encima de
  las *arr*. El admin ve quién pidió qué y aprueba **una petición cada vez**. Las acciones masivas son sobre
  usuarios (permisos), no sobre peticiones.

**Foros y artículos de terceros**
- **Sonarr** ([foro](https://forums.sonarr.tv/t/any-way-to-mark-all-or-multiple-downloads-as-failed/26535)): la
  gente pide «marcar todo como fallido» o «reintentar todo» porque no lo tiene de serie. Herramientas externas como
  decluttarr lo automatizan.

**Conclusiones**

| Pregunta | Qué se encontró | Efecto en la recomendación |
|---|---|---|
| (1) Nivel o posición | Los gestores de descargas dan las dos, y la acción más común es «mover arriba» o «forzar» un elemento | Apoya P2(a), «Download next» como un único «al principio»; no hace falta arrastrar |
| (2) «Retry all» | Las *arr* no lo traen de serie; quien lo usa lo pide filtrado por fallos | P5(a) es una solución propia, dicha como propia |
| (3) Pausa global frente a limitación | SABnzbd las separa y no mezcla la pausa global con la de cada elemento | Apoya P3(a) |
| Atribución | Ningún gestor la tiene; vive en la capa de peticiones (Overseerr), donde se ve por petición | Apoya P1(a): agregado por cuenta con detalle bajo demanda |
