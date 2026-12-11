# ADR-0037: Sincronización de loved Last.fm → Melora (M22b)

- Status: Accepted (2026-11-04, D-315)
- Date: 2026-11-04
- Enmienda: ADR-0012 §5 (proceso, eventos, estado anti-bucles, conflicto), ADR-0014 §3.3.1-§3.3.2 (reparto del tope de
  YouTube Music por clases), ADR-0034 (escritores de `lastfm_love_sent`) y ADR-0035 (lectores de `personalization_signal`
  y `lastfm_signal_sync`). Lo que no se menciona sigue vigente. Relación con ADR-0024 y ADR-0036 en §7.
- Enmendado el 2026-12-11 (D-459): §9, motivo de pausa `lastfm_pro_required` y paso de reconciliación en el runner.
- Origen: `docs/specifications/m22b-discovery.md`, `docs/specifications/m22b-loved-sync.md`, D-44, D-314.

## Context

D-44 pide que los loved de Last.fm entren en Liked Songs; D-314 lo concreta (P1-P8 con la recomendada) y parte la
entrega: M22b-1 importa, M22b-2 propaga el unlove. Desde ADR-0012 han aparecido piezas que lo cambian: M23a ya lee y
guarda la instantánea de loved (`personalization_signal`, 0046), M20 ya resuelve con «Needs your pick» desde el `api`
(`PlaylistImportRunner`, `ResolutionService`), M22 ya envía love/unlove con `lastfm_love_sent` (0045) y M23b ya tiene un
tope de instancia de YouTube Music en PostgreSQL, pero **sin clases** (`ytm_budget_store.py`, 0047). Hay que decidir
dónde corre la resolución, qué permisos gana cada rol, dónde vive el estado por clave y cómo se reparte el tope.

## Decision

### 1. Proceso: el runner vive en `api`

`LovedSyncRunner` en el *lifespan* del `api`, advisory lock de sesión classid **13**, mismo patrón que
`PlaylistImportRunner` (classid 12). La lectura de Last.fm sigue en el `worker` (M23a), que al vincular siembra todas
las señales ya vencidas (`signal_turn_store.py:27-31`); el `api` no llama a Last.fm en M22b-1.

**Por qué no el `worker`:** D-44 exige «Needs your pick» para la banda Media. Eso sólo lo hace `ResolutionService`, que
el `worker` no construye, y su camino de resolución de M23b descarta la banda Media por diseño (ADR-0036). Llevarlo al
`worker` exige montar allí `ResolutionService`, la materialización y escritura en `match_resolution`, `track` y
`track_like` (hoy sólo `SELECT (user_id, track_id)`, 0046:69), en el proceso que guarda las `sk`. En el `api`, lo que se
amplía es lectura de datos de Last.fm del propio usuario y escritura en una tabla que el `api` ya consulta.

### 2. Escritura del like sin bucle

El like se escribe por el store, nunca por la ruta HTTP: no pasa por `enqueue_love` y no sale `track.love`. En la misma
transacción se hace *upsert* de `lastfm_love_sent` con los nombres que lista Last.fm, para que un unlike posterior en
Melora envíe `unlove` por el camino de D-294.1. `liked_at` = fecha del love (`now()` si falta); un like previo conserva su
fecha (ADR-0024).

### 3. Permisos de 0048 (verificados contra 0045:264, 0046:288-305, 0047:343-354)

`melora_app` gana:

| Tabla | Concesión | Para |
|---|---|---|
| `lastfm_loved_item`, `lastfm_loved_sync` (nuevas) | `SELECT, INSERT, UPDATE, DELETE` | Estado, purga |
| `personalization_signal` | `SELECT (kind, artist_key, title_key, artist_name, title, event_at, normalizer_version)` | Leer la instantánea (hoy sólo `user_id`) |
| `lastfm_signal_sync` | `SELECT (signal, next_due_at, last_success_at, last_outcome, consecutive_failures, failing_since)`, `UPDATE (next_due_at)` | Estado de la tarjeta, pausa, «Sync now» |
| `lastfm_love_sent` | `INSERT`, `UPDATE (artist, track, sent_at)` | *Upsert* (hoy `SELECT, DELETE`) |
| `mix_candidate_resolution` | `SELECT (artist_key, title_key, normalizer_version, outcome, track_id)` | R0 |
| `lastfm_cache_usage` | `SELECT (category, bytes)` | Pausa por cuota D-64 |
| `ytm_background_budget` | `SELECT, UPDATE` | Reservar del tope común |

`melora_worker`: nada nuevo. Su `SELECT, UPDATE` sobre `ytm_background_budget` (0047:354) cubre las columnas nuevas.
`match_resolution` no cambia: `request_kind = 'loved_sync'` ya está en su CHECK (0011:78) y el `api` ya tiene lo que usa
M20 (0043). Ningún rol gana nada sobre `lastfm_link.session_key`. El downgrade revoca cada concesión de columna sobre
tablas anteriores de forma explícita.

### 4. Tope de YouTube Music: clases con suelo, dentro de las 120/h

La fila única `ytm_background_budget` gana un subcubo y dos sellos de demanda:
`loved_tokens`, `loved_refilled_at`, `loved_incremental_demand_until`, `loved_bulk_demand_until`.

- El cubo común se rellena a 75 % del tope (90/h) y el subcubo de loved a `loved_bulk_resolution_min_share` (25 %,
  30/h). La suma es el tope de ADR-0014; no hay presupuesto propio de loved (ADR-0012:243).
- `loved_incremental` y `loved_bulk` gastan primero del subcubo y luego del común. `mix` gasta del común, y del
  subcubo sólo si ningún sello de demanda de loved está vigente. `mix` no reserva mientras haya demanda de
  `loved_incremental` (orden 1.º de ADR-0014:165).
- Un sello sólo se renueva si su clase tiene ítems **reservables ya** (pendientes con su backoff vencido), y caduca a
  los 2 min sin renovar: ni un runner caído ni un ítem atascado bloquean los mixes. Un fallo definitivo de resolución
  saca el ítem de la cola (estado `failed`, reintentado tras la siguiente pasada completa).
- **Clase:** `loved_bulk` mientras el usuario no haya terminado su importación inicial de M22b; `loved_incremental`
  después. No depende de cuándo leyó M23a: en el despliegue, los loved ya leídos entran como `loved_bulk`.
- Espaciado mínimo y disyuntor siguen siendo de instancia, para todas las clases. Todo en una sentencia atómica por
  reserva, como hoy.
- **Capacidades (2026-11-04, revisión de S2):** común **15** y subcubo **5**. La ráfaga de la instancia sigue en 20, y el
  peor caso por hora en 140, como en ADR-0036:22 y en `m23b-generation.md`. Donde esos dos documentos dicen «capacidad
  20» se refieren, desde M22b, a la ráfaga de la instancia y no a un cubo. ADR-0036 no se edita, porque está aceptado.

**Lo que se cambia de propiedad:** se garantiza el suelo (≥ 30/h para loved con demanda) y el reparto es
*work-conserving* en los dos sentidos. Se descarta un umbral sobre un único cubo (`mix` reserva sólo si quedan más de
un 25 % de fichas) porque no garantiza ritmo bajo contención: gana quien sondea primero. El DRR por usuario dentro de
cada clase se implementa como un ítem por usuario y vuelta (spec DM-8), suficiente para el volumen actual.

### 5. Memoria del conflicto: `lastfm_loved_item`

Tabla privada por `(user_id, artist_key, title_key)` con `resolution_class`, `resolution_state`
(`pending_resolution`/`needs_pick`/`no_match`/`failed`/`resolved`), `resolution_id`, `track_id`, `like_outcome`
(`imported`/`already_liked`), `removed_locally_at`, `transient_failures`, `not_before` y nombres/fecha tal como los
lista Last.fm. Columnas exactas en la spec §3.1. Más `lastfm_loved_sync` por usuario (`initial_completed_at`,
`sync_now_at`, `last_resolution_at`).

- Sustituye el estado `(user_id, identidad_canónica)` con `local_state`/`last_known_remote_state`/`revision` de
  ADR-0012:235-238, que exigía identidad canónica (no la hay mientras está pendiente) y una fecha de unlove que Last.fm
  no da.
- **Manda Melora** (D-314.3) en lugar de «gana el más reciente» (ADR-0012:238): un ítem aplica su like una sola vez;
  un unlike en Melora se detecta por ausencia en `track_like` y se marca, nunca se deshace.
- `lastfm_love_sent` no sirve como estado remoto porque se borra al entregar un `unlove` (R3).
- Se borra al desvincular y al borrar el usuario (`USER_SCOPED_TABLES`); los likes aplicados se quedan.

### 6. Eventos: aviso, no datos

`lastfm.loved_sync.progress`/`completed` con resumen (ADR-0012:258-263) se sustituyen por
`lastfm.loved_sync.changed {state}` y un bloque `loved_sync` en `GET /me/integrations/lastfm`, como
`playlist_import.changed` de M20. Se mantiene la regla: con pendientes, nunca se comunica «al día»; tampoco con la
lectura parada.

El mismo evento refresca Liked Songs si está abierta (D-318): no hay aviso de tiempo real de likes en Melora y el
escritor del like no emite ninguno propio.

### 7. Relación con otros ADR

- **ADR-0012 §5:** vigente salvo lo enmendado en §1, §5 y §6. La regla de seguridad del diff (sólo una pasada completa
  y exitosa produce borrados; un pendiente nunca cuenta como unlove) se endurece para M22b-2: hacen falta **dos**
  pasadas completas seguidas o confirmación por `track.getInfo` (D-314.2), sólo sobre likes `imported`. El contador va
  en `lastfm_loved_item` (0049), no se deriva de `personalization_signal`, cuyo barrido borra la fila tras una pasada.
  El escalonado de la importación inicial (ADR-0012:215-220) lo da la lectura de M23a más el cupo; no hay job aparte.
- **ADR-0034:** `lastfm_love_sent` pasa a tener dos escritores: el `worker` al entregar (0045) y el `api` al importar.
- **ADR-0035:** `personalization_signal` y `lastfm_signal_sync` pasan a tener un lector más (`api`, por columnas). Los
  ritmos de lectura no cambian; «Sync now» sólo adelanta `next_due_at` de `loved_incremental`.
- **ADR-0036:** la reserva de mixes pasa a ser de clase `mix`; sin demanda de loved su comportamiento no cambia.
- **ADR-0024:** destino `track_like` sin columna de origen; el origen va en `lastfm_loved_item.like_outcome`.

### 8. Enmienda D-316 (2026-11-04): duración antes de YouTube Music

Sin duración el comparador nunca da Alta (`scoring.py:202-203,268-272`), así que, como en los mixes (D-310), un loved
espera a tener duración en la caché compartida `lastfm_track_duration` antes de reservar. Si Last.fm no la tiene, el
ítem va igual a YouTube Music y acaba en «Needs your pick». Diseño: `docs/specifications/m22b-s4-resolution.md`.

- **Enmienda de §3.** El `worker` deja de ser «nada nuevo»: gana la demanda de duraciones de claves loved (hoy sólo
  las pide con demanda de mixes, `signal_turn_store.py:43-46`). La lista sale de los ítems pendientes que esperan
  duración, no de toda la instantánea: así sólo se pregunta a Last.fm por lo que de verdad llega a YouTube Music
  (diseño en `m22b-s4-resolution.md` §9). Permisos de la migración 0049:
  - `melora_worker`: `SELECT (user_id, artist_key, title_key, artist_name, title, normalizer_version,
    resolution_class, resolution_state, first_seen_at, awaiting_duration_since) ON lastfm_loved_item` (sin
    `not_before`: desde D-317 el worker no lo lee; A10 de la auditoría de S4);
  - columna nueva `lastfm_loved_item.awaiting_duration_since`: pasadas 24 h esperando duración, el ítem se busca sin
    ella y acaba en «Needs your pick» (D-317);
  - `melora_app`: `SELECT (artist_key, title_key, normalizer_version, duration_s, expires_at) ON
    lastfm_track_duration`, las columnas que lee `candidate_memory_store.durations`.
- **Migración nueva**, no 0048: 0048 ya está revisada y auditada (S1). La nueva toma 0049 y la de M22b-2 pasa a 0050.
- La materialización de loved va como actor de sistema, sin el tope diario de resultados de búsqueda del usuario
  (D-316 Q2), con acciones de auditoría propias.

### 9. Enmienda D-459 (2026-12-11): Last.fm exige Pro

Cuando la clave de la instancia necesita Last.fm Pro (estado «Pro requerido» de la enmienda 2026-12-11 de ADR-0034
§2), el worker deja de leer, también `user.getLovedTracks`, así que la sincronización de loved no avanza. Plan:
`docs/plans/lastfm-pro-required-notice.md`.

- **Enmienda de §6: motivo de pausa nuevo.** El bloque `loved_sync` de `GET /me/integrations/lastfm` puede llevar
  `state = "paused"` con `paused_reason = "lastfm_pro_required"` (`REASON_LASTFM_PRO_REQUIRED`,
  `loved_sync_status.py:24`). Es aditivo: `paused_reason` es un campo abierto y el cliente instalado lo muestra como
  pausa genérica. Con el aviso puesto el usuario ve que la pausa es del servidor, no suya.
- **Orden de los motivos de pausa** (`_paused_reason`, `loved_sync_status.py:124-141`), de más a menos prioritario:
  1. sesión del usuario rota (`auth_error`) ⇒ `lastfm_unreachable`;
  2. **«Pro requerido» ⇒ `lastfm_pro_required`**;
  3. fallos de lectura (último resultado ilegible o fallando demasiado tiempo) ⇒ `lastfm_unreachable`;
  4. última lectura completa `malformed` tras la importación inicial ⇒ `lastfm_incomplete`.

  Pro va **antes** de los fallos de lectura porque es lo que los provoca: las lecturas que fallaron con el 33 dejan un
  historial de fallos que, si mandara, escondería el motivo real. Va **después** de la sesión rota porque esa es del
  usuario y la tiene que arreglar él aunque la instancia recupere Pro.
- **Enmienda de §1: un paso más en el runner.** `LovedSyncRunner.run_turn`, bajo el mismo cerrojo 13 y antes de la
  fase A, ejecuta la reconciliación de likes hacia Last.fm (Melora → Last.fm, sólo encola) cuando hay marca pendiente
  y la clave no está en «Pro requerido». Su diseño, la consulta y la derogación de D-294.1 están en la enmienda
  2026-12-11 de ADR-0034 §7; aquí sólo consta que corre en este runner y en `api`. No cambia la dirección
  Last.fm → Melora de este ADR, ni sus permisos.

## Consequences

- El `api` lee datos de Last.fm del usuario y escribe en el tope de YouTube Music: más superficie que hoy, acotada por
  columnas. La auditoría de seguridad lo revisa.
- El `worker` cambia una línea de comportamiento (clase `mix`) en código de M23b, aprobado: se prueba que sin loved da
  las mismas 120/h.
- Un unlove en Last.fm tarda hasta ~14 días en verse (M22b-2), aceptado en D-314.2.
- Residuo: un unlike en Melora hecho antes de que el runner procese la clave puede reimportarse una vez (spec DM-7).
- Abierto: si un re-love en Last.fm limpia la marca de «quitado aquí» depende de S0-5 (spec §10 Q1).
