# M22b · Loved de Last.fm → Liked Songs: especificación

Fecha: 2026-11-04. Estado: **propuesta**, pendiente del APROBADO del owner. Base: `m22b-discovery.md` (inventario, flujo,
P1-P8, R1-R9, S0) y las respuestas **D-314** (`docs/discovery/open-questions.md:4702-4715`). ADR asociado:
`docs/decisions/0037-m22b-loved-sync.md` (Proposed). Nada de este documento reabre D-44 ni D-314: los concreta.

## 0. Entregas

| Entrega | Contenido | Decisión de origen |
|---|---|---|
| **M22b-1** | Importación de todos los loved (inicial y continua), resolución con «Needs your pick», conflicto (manda Melora), «Sync now» con límite, estado en la tarjeta | D-314.1, .3, .4, .5, .6, .7, .8 |
| **M22b-2** | Propagar el **unlove** de Last.fm: quitar sólo likes que vinieron de Last.fm, tras dos pasadas completas sin la clave o confirmación con `track.getInfo` | D-314.2 |

M22b-2 no empieza hasta que M22b-1 esté APROBADO y S0-4/S0-6 medidos. §9 sólo fija sus invariantes.

**No entra en M22b-1:** ningún borrado de like derivado de Last.fm; descargar audio (D-13/D-81, D-314.1); marca de origen
en Liked Songs (D-314.7); ritmos nuevos de lectura de Last.fm (D-314.6); un tope de YouTube Music propio (D-314.8,
ADR-0012:243).

## 1. Decisiones

- **[DM-1] Proceso: `api`, no `worker`.** Un `LovedSyncRunner` con `run_turn`/`run_forever`, arrancado en el *lifespan*
  del `api` bajo advisory lock de sesión **classid 13** (libres a partir de 13: `data/advisory_lock.py:51-74`). Mismo
  patrón que `PlaylistImportRunner` (M20 DM-3). Argumentos:
  1. **Lo que decide:** D-44 exige «Needs your pick» para la banda Media. Eso sólo lo hace `ResolutionService`
     (`matching/service.py:220-277`), que el `api` ya construye y el `worker` no (`m20-spotify-import.md:35-37`). El
     camino de resolución del `worker` (M23b, `rank_candidates`+`decide`) **descarta** la banda Media por diseño (DM-39
     de M23b). En el `worker` habría que montar `ResolutionService`, la materialización y los permisos de
     `match_resolution`, `track`, `track_like`, que hoy no tiene: más superficie en el proceso que guarda las `sk`.
  2. **Lo que cuesta (dicho entero):** el `api` gana lectura de columnas de Last.fm del propio usuario
     (`personalization_signal`, `lastfm_signal_sync`), escritura en `lastfm_love_sent`, `SELECT` de
     `mix_candidate_resolution` y de `lastfm_cache_usage`, y `SELECT, UPDATE` de `ytm_background_budget`. Lista exacta en
     §3.4 y ADR-0037 §3. Ninguna da acceso a secretos de Last.fm; el `api` no gana nada sobre `lastfm_link.session_key`.
  3. **Lectura de Last.fm sigue en el `worker`** (M23a). El `api` no llama a Last.fm en M22b-1: sólo lee la instantánea.
- **[DM-2] La instantánea es `personalization_signal` con `kind='loved'`** (0046). M22b no pide ninguna página propia.
  Un loved «está» si su fila existe; el `api` nunca borra ni escribe esa tabla.
- **[DM-3] Estado propio por clave**, tabla nueva `lastfm_loved_item` `(user_id, artist_key, title_key)` (§3.1). Es el
  `pending_resolution` de ADR-0012:255 y la memoria del conflicto. **No** se reutiliza `lastfm_love_sent` como estado
  remoto (R3: se borra al entregar un `unlove`).
- **[DM-4] Resolución por `ResolutionService`** con `request_kind = 'loved_sync'` (ya admitido por
  `ck_match_resolution_kind`, `0011_matching.py:78`; constante `LOVED_SYNC`, `matching/models.py:84-85`). Orden: R0
  (`mix_candidate_resolution` con `outcome='resolved'`, misma clave), R2 (catálogo, igualdad exacta como DM-41 de M23b),
  R3 (YouTube Music) sólo con reserva concedida (DM-6). Alta ⇒ se materializa **sin audio** y se aplica el like. Media ⇒
  expediente abierto, sale en «Needs your pick» de Descargas como fila sin pista con `display_snapshot` (DM-9 de M20).
  Sin candidatos ⇒ `no_match`. Fallo transitorio ⇒ sigue `pending_resolution` con `not_before` y backoff (DM-8).
  Fallo definitivo, o 5 transitorios seguidos ⇒ `failed`. `source_reference` determinista a partir de la clave (formato
  exacto en S4; no lleva `user_id`), para que el índice `ix_match_resolution_source_reference` (0042) reutilice el mapeo
  entre usuarios.
- **[DM-5] Escritura del like en una transacción**, **por el store, nunca por la ruta HTTP** (sin `enqueue_love`, así no
  sale `track.love`, anti-bucle A6 de M22). En la misma transacción, y si no se cumple se aborta sin tocar el like
  (ADR-0012:229): (a) la fila `personalization_signal` de la clave sigue existiendo; (b) `lastfm_link` sigue `linked`;
  (c) el ítem sigue sin `like_outcome`. Escribe:
  - `track_like (user_id, track_id, liked_at)` con `INSERT … ON CONFLICT DO NOTHING`. `liked_at` = `event_at` del love
    (D-314.5); si `event_at` es nulo (0046:120 lo admite), `now()`. Si el like ya existía: `like_outcome='already_liked'`
    y su fecha no cambia (ADR-0024:81); si no: `like_outcome='imported'`.
  - *Upsert* de `lastfm_love_sent (user_id, track_id, artist, track, sent_at)` con los nombres **tal como los lista
    Last.fm** y `sent_at = now()`; en conflicto, `DO UPDATE SET artist, track` (son los nombres que Last.fm tiene
    amados). Así un unlike posterior en Melora envía `unlove` por la ruta de siempre (D-294.1, D-314.3). Revisable con
    S0-2.
  - **Sin aviso propio** (D-318, verificado en S5): la ruta de likes no emite ninguno y no hay canal de biblioteca.
    Liked Songs se relee al abrirse (D-195) y, si está abierta, al llegar `lastfm.loved_sync.changed` (DM-11),
    agrupando avisos seguidos. Lo hace el cliente (C1-C3).
- **[DM-6] Cupo de YouTube Music: clases y suelo dentro del tope común de 120/h** (D-314.8, ADR-0014 §3.3.2). La fila
  única `ytm_background_budget` gana un subcubo de loved (ADR-0037 §4):
  - el cubo común se rellena a **90/h** (75 %) y el de loved a **30/h** (25 %, `loved_bulk_resolution_min_share`); la
    suma nunca pasa de 120/h;
  - `loved_*` gasta primero de su subcubo y, si está vacío, del común;
  - `mix` gasta del común y, **sólo si no hay demanda de loved**, también del subcubo (*work-conserving*);
  - `mix` cede ante demanda de `loved_incremental` (1.º en ADR-0014:165);
  - la demanda se señala con dos sellos `…_demand_until` que el runner renueva **sólo si la clase tiene ítems
    reservables ya** (`pending_resolution` con `not_before` vencido). Caducan a los 2 min sin renovar: un runner caído o
    un ítem atascado no bloquean los mixes;
  - el espaciado mínimo de 5 s y el disyuntor siguen siendo **de instancia** y valen para todas las clases.
  **Clase de un ítem:** `loved_bulk` si al sembrarlo el usuario aún no tiene `lastfm_loved_sync.initial_completed_at`
  (importación inicial); `loved_incremental` después. Esto cubre el despliegue: en el servidor del owner, el
  `loved_full` de M23a ya corrió, pero sus 61 entran como `loved_bulk` porque M22b aún no ha importado nada, y no bloquean
  los mixes. Dentro de cada clase, reparto por turnos entre usuarios (DM-8).
- **[DM-7] Conflicto: manda Melora** (D-314.3). Un ítem se aplica **una sola vez**: el runner nunca vuelve a escribir el
  like de un ítem con `like_outcome` puesto. Así un unlike en Melora no se deshace en el siguiente barrido por
  construcción, sin tocar la ruta de likes. Cada turno además reconcilia: ítem con `like_outcome` y sin fila en
  `track_like` ⇒ `removed_locally_at = now()`; ítem con `removed_locally_at` y con fila otra vez (volvió a darle like en
  Melora) ⇒ `removed_locally_at = NULL`. La marca sirve para la tarjeta y para que M22b-2 no la toque. **Un re-love en
  Last.fm no la limpia** (D-314.3 tal cual); ver Q1 en §10 tras S0-5.
  **Residuo aceptado:** si el usuario quita en Melora un like de una pista **antes** de que el runner haya procesado la
  clave que resuelve a esa pista, el runner la importará. La ventana es la de un turno; el `unlove` de la ruta (si había
  `love_sent`) hará que la clave desaparezca de Last.fm. Propio.
  **Segundo residuo (R38):** si el like ya existía y el usuario lo quita justo mientras el escritor actúa, la ruta no ve
  aún `love_sent` y no encola `unlove`; queda `already_liked` con `love_sent` y sin like, y el turno lo marca
  `removed_locally_at`. Last.fm sigue amado. Cerrarlo pediría `UPDATE` sobre `track_like`; no compensa.
- **[DM-8] Turnos:** cada `run_turn` (intervalo 30 s, configurable) hace, por este orden: (1) siembra ítems nuevos desde
  la instantánea; (2) reconcilia DM-7; (3) aplica likes de picks resueltos (ítems `needs_pick` cuyo expediente ya tiene
  `track_id`, con las comprobaciones de DM-5); (4) limpia ítems sin like aplicado cuya clave ya no está en la instantánea
  (`pending_resolution`, `no_match`, `failed`, o `needs_pick` con el expediente cerrado: no había like que borrar,
  ADR-0012:228); (5) tras cada `loved_full` con éxito posterior a su `updated_at`, devuelve los `failed` a
  `pending_resolution` (reintento semanal sin botón); (6) resuelve ítems `pending_resolution` con `not_before` vencido:
  primero `loved_incremental`, luego `loved_bulk`; dentro de cada clase, **un ítem por usuario y vuelta** ordenando
  usuarios por su última resolución (equivale al DRR de ADR-0014 con el volumen de hoy); tope
  `loved_sync_resolutions_per_turn` (20). R0/R2 no consumen reserva; R3 sólo con reserva concedida; sin reserva, el ítem
  sigue pendiente **sin contar intento** (ADR-0012:253). Un fallo transitorio sí cuenta: `transient_failures + 1` y
  `not_before = now() + backoff` (60 s doblando, tope 6 h, como `signal_turns.py:57-58`).
- **[DM-9] Ritmos:** los de M23a, sin cambiar (D-314.6): `loved_incremental` cada 6 h, `loved_full` cada 7 d
  (`signal_turns.py:44-45`). **«Sync now»** adelanta `next_due_at` de `loved_incremental` a `now()` (una petición a
  Last.fm, P3). No adelanta `loved_full` en M22b-1: es P5, puede ser muchas páginas y sólo hace falta para los unloves
  (M22b-2 lo amplía). Límite: **una aceptada cada 5 min por usuario**, contra `sync_now_at` en la base (sobrevive a reinicios y vale
  para varias réplicas; no hay limitador en memoria). Número propio, dicho como propio.
- **[DM-10] Importación inicial = el primer `loved_full` del usuario más la resolución de lo que trae**, sin job aparte.
  Verificado: al vincular, el `worker` siembra **todas** las señales con `next_due_at = now` (`signal_turn_store.py:27-31`),
  así que la lectura completa empieza en el siguiente turno de M23a, no a los 7 días. El escalonado de la lectura lo pone
  M23a y el de la resolución el cupo (DM-6). Se da por terminada (`initial_completed_at`) cuando existe un `loved_full`
  con éxito y ningún ítem queda en `pending_resolution`.
- **[DM-11] Contrato de estado = aviso, no datos.** El estado va en un bloque `loved_sync` nuevo de
  `GET /api/v1/me/integrations/lastfm` (§4.1). El progreso por SSE es un evento nuevo `lastfm.loved_sync.changed` con
  `{state}`; el cliente relee el GET (mismo patrón que `playlist_import.changed`, M20 DM-4). Sustituye el par
  `progress`/`completed` con resumen de ADR-0012:258-263 (enmienda en ADR-0037 §6). Lo que ADR-0012 protege se
  mantiene: con pendientes, el estado **nunca** es «al día».
- **[DM-12] Liked Songs sin marca de origen** (D-314.7). Una pista importada sin asset se pinta y se comporta como
  cualquier pista sin asset del catálogo (botón Download). Criterio de aceptación, no supuesto: lo mide S0-3.
- **[DM-13] Retención y privacidad** (R6, R8): `lastfm_loved_item` y `lastfm_loved_sync` se borran, y los expedientes
  `loved_sync` abiertos del usuario se caducan, al desvincular, al revincular con otra cuenta, al vencer la gracia de
  `auth_error` y en la purga de instancia (spec S8, `m22b-s8-purge.md`). Al borrar el usuario se borran ítems y sync (cascada y `USER_SCOPED_TABLES`), pero sus expedientes quedan abiertos y anónimos (`requested_by_user_id` a `NULL`, residuo §4 de S8). Los likes ya aplicados
  (`track_like`) **se quedan**: son biblioteca del usuario. `lastfm_love_sent` sigue ADR-0034 §7: se borra al
  desvincular y al revincular con otra cuenta (para no enviar `unlove` a una cuenta ajena) y se conserva en la gracia.
  La materialización en el catálogo compartido no dice de quién salió (residuo aceptado de M23b:80).
- **[DM-14] Pausa visible** (R9). Si la lectura se ha parado (`loved_incremental` con `last_outcome` en `unreadable` /
  `unknown_user`, o con `failing_since` de hace más de 24 h), o si `loved_full` acaba `malformed` con la importación
  inicial ya marcada (D-320, `lastfm_incomplete`), la tarjeta dice «paused» con el motivo, nunca «up to date». Con el vínculo en `auth_error`
  tampoco se lee nada (R85): `paused` con `lastfm_unreachable`. No hay
  pausa por la cuota de la categoría `loved` de `lastfm_cache_usage`: las señales de loved son fuente privada y
  `is_over_quota` sólo congela `graph`/`charts` (`cache_budget.py`), así que no puede darse (medido en S9).

## 2. Flujo (M22b-1)

1. Vincular (M21) ⇒ M23a siembra `loved_full` y `loved_incremental` vencidos ya. Nada nuevo.
2. El `worker` pagina y rellena `personalization_signal` (`kind='loved'`).
3. El runner del `api` siembra un `lastfm_loved_item` por clave nueva (`pending_resolution`, con nombres y `loved_at`
   copiados de la señal, clase según DM-6) y crea/actualiza `lastfm_loved_sync`.
4. Resuelve por turnos (DM-8) contra el cupo (DM-6). Alta ⇒ DM-5. Media ⇒ `needs_pick` con `resolution_id`. Nada ⇒
   `no_match`. Fallo definitivo ⇒ `failed`.
5. El usuario elige en «Needs your pick» ⇒ el expediente gana `track_id` ⇒ el siguiente turno aplica el like (DM-5).
6. Cada cambio de recuentos **o de estado** emite `lastfm.loved_sync.changed`; la tarjeta relee. Los recuentos los
   avisa el runner; el estado lo cambia además el **worker** al terminar una lectura `loved_incremental` o `loved_full`
   (con éxito o con error anotado), así que el worker también avisa (E1, 2026-11-05: sin ese aviso, «Sync now» sin
   novedades dejaba la tarjeta en «Syncing…» aunque el servidor ya derivaba `up_to_date`). Residual aceptado: si
   Last.fm no responde, «Syncing…» caduca a los 10 min sin evento propio; el cliente lo ve en el siguiente aviso, que
   llega con el reintento de la lectura (retroceso de §6 de M23a).
7. Unlike en Melora ⇒ la ruta de siempre envía `unlove` (hay `love_sent`) y el turno marca `removed_locally_at`.
8. Desvincular ⇒ purga (DM-13).

## 3. Datos: migración `0048_lastfm_loved_sync`

Las ≤ 0047 son inmutables (están en la base del owner). Todo lo de abajo va en **0048**. Enumerados como **tuplas
literales** con nombre propio para la prueba de arquitectura (`.claude/rules/server.md`).

### 3.1 `lastfm_loved_item` (por usuario, privada)

| Columna | Tipo | Notas |
|---|---|---|
| `user_id` | uuid FK `app_user` `ON DELETE CASCADE` | PK |
| `artist_key`, `title_key` | text | PK; misma normalización que `personalization_signal` |
| `artist_name`, `title` | text not null | Tal como los lista Last.fm (para `display_snapshot`, `love_sent` y M22b-2) |
| `loved_at` | timestamptz null | `event_at` de la señal |
| `normalizer_version` | integer not null | De la señal |
| `resolution_class` | text not null | `_LOVED_RESOLUTION_CLASSES = ("loved_incremental", "loved_bulk")` |
| `resolution_state` | text not null default `pending_resolution` | `_LOVED_RESOLUTION_STATES = ("pending_resolution", "needs_pick", "no_match", "failed", "resolved")` |
| `resolution_id` | uuid null FK `match_resolution.id` `ON DELETE SET NULL` | Expediente de «Needs your pick» |
| `track_id` | uuid null FK `track.id` `ON DELETE CASCADE` | Si se borra la pista, el ítem se va y se vuelve a sembrar |
| `like_outcome` | text null | `_LOVED_LIKE_OUTCOMES = ("imported", "already_liked")` |
| `removed_locally_at` | timestamptz null | DM-7 |
| `transient_failures` | smallint not null default 0 | DM-8; se pone a 0 al salir de `pending_resolution` |
| `not_before` | timestamptz null | Backoff tras fallo transitorio |
| `first_seen_at` | timestamptz not null default `now()` | |
| `updated_at` | timestamptz not null default `now()` | |

CHECK: `(resolution_state = 'resolved') = (track_id IS NOT NULL)`; `like_outcome IS NULL OR resolution_state =
'resolved'`; `removed_locally_at IS NULL OR like_outcome IS NOT NULL`; `transient_failures >= 0`. Índices:
`(resolution_class, not_before)` parcial `WHERE resolution_state = 'pending_resolution'`; `(user_id, track_id)` parcial
`WHERE track_id IS NOT NULL`.

### 3.2 `lastfm_loved_sync` (por usuario, privada)

`user_id` PK FK `app_user` `ON DELETE CASCADE`; `initial_completed_at` timestamptz null; `sync_now_at` timestamptz null
(última aceptada, DM-9); `last_resolution_at` timestamptz null (orden de DM-8); `updated_at` not null default `now()`.

### 3.3 Cambios sobre tablas existentes

- `ytm_background_budget` (fila única `id = 1`, 0047:311-328): columnas nuevas `loved_tokens float not null default 5`,
  `loved_refilled_at timestamptz not null default now()`, `loved_incremental_demand_until timestamptz null`,
  `loved_bulk_demand_until timestamptz null`. CHECK `loved_tokens >= 0`. La fila sigue siendo única.

### 3.4 Permisos (verificados contra 0045-0047)

`melora_app` (proceso `api`) **hoy**: `personalization_signal` sólo `SELECT (user_id)` + `DELETE` (0046:288-289);
`lastfm_signal_sync` sólo `SELECT (user_id)` + `DELETE` (0046:288,290); `lastfm_love_sent` `SELECT, DELETE` (0045:264);
nada en `ytm_background_budget` ni `mix_candidate_resolution` (0047:343-354); `match_resolution` con `UPDATE` de columnas
para M20 (0043). **0048 concede a `melora_app`:**

| Tabla | Concesión |
|---|---|
| `lastfm_loved_item`, `lastfm_loved_sync` | `SELECT, INSERT, UPDATE, DELETE` |
| `personalization_signal` | `SELECT (kind, artist_key, title_key, artist_name, title, event_at, normalizer_version)` |
| `lastfm_signal_sync` | `SELECT (signal, next_due_at, last_success_at, last_outcome, consecutive_failures, failing_since)`, `UPDATE (next_due_at)` |
| `lastfm_love_sent` | `INSERT`, `UPDATE (artist, track, sent_at)` |
| `mix_candidate_resolution` | `SELECT (artist_key, title_key, normalizer_version, outcome, track_id)` |
| `lastfm_cache_usage` | `SELECT (category, bytes)` |
| `ytm_background_budget` | `SELECT, UPDATE` |

**`melora_worker`:** nada nuevo sobre las tablas nuevas (no las toca). Su `SELECT, UPDATE` sobre `ytm_background_budget`
ya cubre las columnas nuevas. **Downgrade:** revoca explícitamente cada concesión de columna sobre tablas anteriores
(patrón 0046:312-314), suelta las columnas de `ytm_background_budget` y las dos tablas.

Registro: las dos tablas nuevas en `USER_SCOPED_TABLES` (`identity/user_deletion.py`) y en el `TRUNCATE` de
`tests/integration/test_owner_bootstrap.py`.

## 4. Contratos HTTP

### 4.1 `GET /api/v1/me/integrations/lastfm` — clave nueva `loved_sync` (aditiva)

`null` si el usuario no está vinculado. Si lo está, **todas las claves siempre**, `null` cuando no aplican (estilo de
`scrobbling`/`personalization`, `lastfm_link.py:71-84`):

```json
"loved_sync": {
  "state": "importing | syncing | up_to_date | paused",
  "paused_reason": "lastfm_unreachable | lastfm_incomplete | null",
  "total": 61,
  "added": 50,
  "pending": 4,
  "needs_pick": 3,
  "not_found": 2,
  "failed": 2,
  "last_synced_at": "2026-11-04T10:00:00Z | null",
  "sync_now_available_at": "2026-11-04T10:05:00Z | null"
}
```

`total` cuenta todos los ítems y no es la suma de los demás recuentos (incluye `resolved` aún sin like aplicado y likes quitados en Melora).

Derivación (función pura, S9), por orden: `paused` (DM-14) > `importing` (`initial_completed_at` nulo) > `syncing`
(`pending > 0`, o `sync_now_at > last_success_at` de `loved_incremental` **y** `sync_now_at` de hace menos de 10 min:
pasado ese plazo sin lectura, «Syncing…» caduca y se cae al estado de debajo, para no quedarse girando horas detrás de
un backoff) > `up_to_date`. `added` cuenta ítems con `like_outcome` y sin `removed_locally_at`. `last_synced_at` =
`last_success_at` de `loved_incremental`. Con la importación inicial marcada y sin fila `loved_incremental` (p. ej. tras la purga por gracia de `unknown_user`),
también `syncing` (R86): el worker recrea la fila en su siguiente turno (`signal_turn_store.py:28-34`, `:100`). Con vínculo
en `auth_error`, `paused`/`lastfm_unreachable` (R85). `paused_reason = lastfm_incomplete` (D-320): `loved_full` con
`last_outcome = 'malformed'` y `initial_completed_at` marcado; antes de la importación inicial manda `importing`. **[a verificar en C1]** que el parser instalado no elige tipo por presencia de
clave (lección de «aditivo no basta»).

### 4.2 `POST /api/v1/me/integrations/lastfm/loved-sync` — «Sync now»

Sesión de usuario, sin cuerpo. `202` con el mismo bloque `loved_sync` (ya en `syncing`). `409 lastfm_not_linked` si no
hay vínculo y `409 lastfm_auth_error` si el vínculo está en `auth_error` (R90; como el reintento de scrobbles). `429` con `Retry-After` si la última aceptada fue hace menos de 5 min (DM-9). `503` si la base no está. Con
`paused`, se acepta igual (es la forma de reintentar) y la respuesta sigue diciendo `paused`.

### 4.3 SSE

`lastfm.loved_sync.changed` `{ "state": "<state>" }`. El cliente instalado descarta eventos desconocidos
(`realtime_events.dart:209-210`), así que es aditivo seguro.

## 5. Cliente (`MeloraClient`)

Antes de tocar UI: `.claude/rules/ui-feedback.md` y `docs/architecture/ui-feedback-guide.md` (lista §3). Las dos shells.

Si cae la escucha del servidor, `on_reconnect` emite `account.link_changed` nulo y el cliente relee la tarjeta; C1 relee
también Liked Songs con `account.link_changed` nulo y con `hello` (D-318).

- **Tarjeta de Last.fm, fila «Your loved tracks in sync»:** deja de ser «Coming soon» (D-293.1). Subtítulo por estado
  (textos propios, revisables, §10 Q3):
  - `importing`: «Importing your loved tracks · 52 of 61» con progreso determinado (todo lo que ya no está `pending`,
    sobre `total`);
  - `syncing`: «Syncing…» con indicador de actividad que **no** se parece a pausa ni a error;
  - `up_to_date`: «Up to date · 61 loved tracks»;
  - `paused`: «Paused · Last.fm isn't responding» (`lastfm_unreachable`) / «Paused · Last.fm sent an incomplete list, retrying» (`lastfm_incomplete`), con icono además del color;
  - si `needs_pick > 0`, segunda línea «3 need your pick» que abre «Needs your pick» de Descargas;
  - si `not_found + failed > 0`, «4 couldn't be added» informativo (sin acción, sin lenguaje de error; los `failed` se
    reintentan solos cada semana).
- **«Sync now»:** al pulsar, en ≤ 100 ms el botón pasa a «Syncing…» deshabilitado (optimista). `202` ⇒ se queda así hasta
  que el estado deje de ser `syncing`. `429` ⇒ el botón se queda deshabilitado con «Available in N min» persistente
  (calculado de `sync_now_available_at`), sin revertir en silencio. Error de red ⇒ vuelve a habilitarse con marca de
  error persistente en la fila.
- **Accesibilidad:** cada cambio de estado se anuncia (región viva); estado nunca sólo por color; animaciones paradas con
  `disableAnimations` **y** `reduceMotion`.
- **Liked Songs:** sin cambios de UI (DM-12).

## 6. Piezas

Una pieza por encargo. `S*`/`C*` = implementación + pruebas unitarias (`tests/unit tests/architecture` en servidor). `I*`
= integración, aparte y después. Toda pieza con migración corre la batería de integración **entera**.

**M22b-1, servidor**

| Pieza | Contenido |
|---|---|
| S1 | Migración 0048 (§3) + registro en `USER_SCOPED_TABLES` + `TRUNCATE` del bootstrap; tuplas literales |
| S2 | Cupo por clases en `ytm_budget_store.py`: `try_reserve(klass)`, sellos de demanda, subcubo; la reserva de mixes del `worker` pasa a clase `mix` (cambio de M23b, mismo comportamiento sin demanda de loved) |
| S3 | `loved_item_store`: sembrar desde la instantánea con su clase, elegir siguiente lote (DM-8), recuentos, limpieza y reintento semanal de `failed` |
| S4 | Resolución de un ítem: R0 → R2 → R3 por `ResolutionService` (`loved_sync`, `source_reference`), traducción a `resolution_state`, backoff |
| S5 | Escritor del like (DM-5): transacción, comprobaciones, `track_like`, `love_sent`, aviso de biblioteca |
| S6 | Reconciliación DM-7 (`removed_locally_at`) y aplicación de picks resueltos |
| S7 | `LovedSyncRunner` + lifespan + advisory lock 13 + sellos de demanda + `lastfm.loved_sync.changed` |
| S8 | Purga al desvincular/borrar (`signal_purge.py`) |
| S9 | Bloque `loved_sync` del GET: derivación pura (§4.1, DM-14) y lectura |
| S10 | `POST …/loved-sync` con límite (§4.2) |

**M22b-1, integración** (después de las S): I1 permisos reales de los dos roles sobre 0048 (lo concedido y lo que no);
I2 runner contra base con instantánea sembrada (Alta, Media, sin candidatos, fallo, cupo agotado, like previo, unlike en
Melora, clave que desaparece, dos usuarios) y **ningún `track.love` en cola**; I3 cupo con dos procesos (suelo,
*work-conserving* y caducidad de los sellos); I4 HTTP GET/POST.

**M22b-1, cliente:** C1 modelo y parser de `loved_sync` + evento SSE; C2 fila de la tarjeta, estados, ambas shells; C3
«Sync now» optimista, 429 y error.

Después: revisión y auditoría sobre el diff, y paquete de prueba (`.claude/rules/milestone-gates.md`).

## 7. Criterios de aceptación (M22b-1)

1. Tras vincular, todos los loved con coincidencia Alta acaban en Liked Songs sin audio, con la fecha del love y en el
   orden del perfil de Last.fm. Un like previo conserva su fecha.
2. Las dudosas salen en «Needs your pick»; ninguna se asocia en silencio. Al elegir, la pista entra en Liked Songs.
3. Importar no genera ningún `track.love` (cola `lastfm_love_queue` vacía para esas pistas).
4. Quitar en Melora un like importado envía `unlove` y **no** vuelve en el siguiente barrido ni en el siguiente
   `loved_full`.
5. Con el cupo agotado o el disyuntor abierto, nada se pierde: los ítems quedan pendientes y la tarjeta dice
   `syncing`/`importing`, no error. Un ítem que falla no deja la tarjeta en `importing` para siempre ni bloquea los mixes.
6. Con mixes ocupando el cupo, la resolución de loved avanza a ≥ 30/h; sin loved, los mixes usan las 120/h.
7. «Sync now» responde en ≤ 100 ms, se limita a uno cada 5 min, trae un loved nuevo sin esperar 6 h y no se queda en
   «Syncing…» más de 10 min si Last.fm no responde.
8. La tarjeta nunca dice «up to date» con pendientes o con la lectura parada.
9. Desvincular borra el estado de M22b y deja los likes.
10. Un usuario no ve ni afecta el estado de otro (prueba de aislamiento en I2).
11. La pista sin asset se pinta bien en Liked Songs en móvil y escritorio, y su play hace lo mismo que el de cualquier
    pista sin asset (S0-3).

## 8. Guion S0 (contra la cuenta real del owner, antes de S4)

Lo lanza el orquestador. Consultas SQL **sólo `SELECT`** sobre la base del owner; las que tocan Last.fm las hace el owner
en su perfil, porque cambian su cuenta.

| # | Qué | Cómo | Decide |
|---|---|---|---|
| S0-1 | Cuántos de sus loved ya tienen pista | `SELECT` de `personalization_signal kind='loved'` contra `mix_candidate_resolution` resuelto y contra igualdad exacta del catálogo (forma de `readiness_store.py:56-57`) | Coste real de P8 / tiempo de importación |
| S0-2 | ¿Nombres de `getLovedTracks` = nombres de `lastfm_love_sent`? | Cruce por `track_id` de lo que M22 ya amó | DM-5 `DO UPDATE` de nombres (R4) |
| S0-3 | Pista sin asset en Liked Songs | Materializar una de prueba sin asset, darle like, abrir Liked Songs en emulador y en Windows, pulsar play | Criterio 11, DM-12 |
| S0-4 | Dos `loved_full` seguidos dan el mismo conjunto | Forzar dos pasadas y comparar claves | Base de M22b-2 (R1) |
| S0-5 | ¿Un re-love cambia la fecha? | El owner hace unlove y love de una pista en last.fm; comparar `date` en `getLovedTracks` antes y después | Q1 |
| S0-6 | ¿`track.getInfo` con `username` trae `userloved`? | Una llamada sobre un loved y otra sobre un no-loved | Confirmación de M22b-2 |
| S0-7 | Latencia de «Sync now» | Poner `next_due_at = now()` en `loved_incremental` y medir hasta que cambia `last_success_at` | Si el bucle del `worker` necesita despertarse antes; el plazo de 10 min de §4.1 |

## 9. M22b-2 (sólo invariantes)

- Sólo se quita un like con `like_outcome = 'imported'` y `removed_locally_at IS NULL` (D-314.2).
- Hace falta **dos** `loved_full` con éxito seguidos sin la clave, o confirmación de `track.getInfo` (si S0-6 lo
  permite). Como el barrido borra la fila de `personalization_signal` tras una pasada, la cuenta vive en
  `lastfm_loved_item` (columna nueva en **0049**, p. ej. `missing_since_pass`), no se deriva de la señal. Hasta entonces,
  el paso (4) de DM-8 **no** borra ítems con like aplicado.
- Quitar el like por la sincronización **no** envía `unlove` (ya no está loved) y borra la fila de `love_sent`.
- La importación inicial nunca quita nada (ADR-0012:226). Un ítem pendiente nunca cuenta como unlove (ADR-0012:224-230).
- «Sync now» pasa a adelantar también `loved_full`, con su propio límite.

Piezas, una línea cada una: migración 0049; contador de pasadas ausentes; confirmación por `track.getInfo` (si S0-6);
aplicador del unlove; tarjeta con «N removed»; integración de la regla de regresión ADR-0012:230.

## 10. Preguntas abiertas para el owner

- **Q1 (tras S0-5), decidida en D-315: sí, si es posterior.** Si un re-love en Last.fm trae fecha nueva, ¿se vuelve a importar una pista que quitaste en Melora
  y luego volviste a amar en Last.fm? Recomendada: **sí**, sólo si la fecha del love es posterior a la de quitarla (sería
  una acción tuya, más reciente). Si S0-5 dice que la fecha no cambia, se queda como D-314.3: nunca.
- **Q2.** Límite de «Sync now» de 5 min: propio, aceptado con el diseño (D-315).
- **Q3.** Textos de la tarjeta de §5: propios, revisables en el paquete de prueba.

Ninguna bloquea S1-S3; Q1 sólo afecta a S6.
