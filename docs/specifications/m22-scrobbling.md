# M22 · Scrobbling, Now Playing y Me gusta hacia Last.fm

Fecha: 2026-10-30. Estado: **para aprobación del owner**. Origen: D-292, D-293, D-294, D-295. Diseño: ADR-0034, que aún está
en Propuesta; esta spec presupone su aceptación con las respuestas de D-295 y **no** repite su razonamiento. Detalle del
protocolo: `docs/research/lastfm-official/guia-implementacion-m22.md` («guía»). Datos reales: `mediciones-m22.md`. Textos del
prototipo: `docs/discovery/m22-scrobbling-inventory.md`.

**Marcas.** `[MEDIDO Mn]` mediciones-m22 · `[OFICIAL]` páginas de Last.fm, vía guía · `[OWNER D-n]` vinculante · `[ADR §n]`
ADR-0034 · `[DM-n]` decisión propia de esta spec, revisable · `[a verificar en X]` dato no leído al escribir: la pieza X lo
comprueba al empezar y, si contradice la spec, para y avisa.

## 0. Decisiones de esta spec

Lo del owner y lo del ADR no se reabre. Esto es lo que añade la spec:

| Id | Decisión | Motivo |
|---|---|---|
| **DM-1** | Los recuentos van **dentro de `GET …/lastfm`**, en una clave `scrobbling` siempre presente | Una relectura sirve para tarjeta, línea y hoja, y `lastfm_status_response.dart:13-31` ignora claves extra y decide sólo por `state` |
| **DM-2** | «Recently scrobbled» es una **ruta aparte**, con los elementos de `/me/history` | Componer filas cuesta varias consultas (`history.py:92-120`) y §1.1 la lee Home y Perfil; así reutiliza `TrackListItemResponse.fromJson` |
| **DM-3** | Now Playing: `POST /api/v1/me/now-playing`, `204` en todo lo descartado | El cliente dice que algo empezó, no habla de Last.fm. No hay nada que el cliente pueda hacer con otra respuesta |
| **DM-4** | El reintento manual exige `linked`, pone `attempts = 0` y **hereda cualquier pausa vigente** | Con `auth_error` no saldría nada, y un reintento no debe colarse en la pausa del código 5 |
| **DM-5** | Al encolar, `next_attempt_at` también hereda la pausa | Tapa el defecto 1 del §13: una escucha sin conexión más antigua pasaría a ser la «más antigua» y rompería la pausa |
| **DM-6** | Puerta: predicado, sonda con reserva y resultados no previstos de la sonda, §4 | Cierra el hueco (a) |
| **DM-7** | Esperas: `NOT_SENT` 60 s fijos; 11/16, 8 y `MAYBE_DELIVERED` en love, `min(1 h, 60 s·2^(attempts-1))` con *jitter* de hasta +20 %; 4, 1 h fija | El ADR pide *backoff* sin valores. `NOT_SENT` no suma intentos, luego no tiene exponente |
| **DM-8** | `ignored_code` se guarda (`integer`, `CHECK` sin 5); `error_code` **sólo se registra**, sin columna | Cierra el hueco (b). Sin consumidor para el error en la fila y D-293.16 lo manda a registros |
| **DM-9** | «N discarded» cuenta los `dropped` dentro de retención **salvo `account_changed`**, que queda en los registros | **D-296, del owner**, corrige la versión inicial: la tarjeta de la cuenta nueva no habla de escuchas de la anterior (D-295.2, «empezar de cero») |
| **DM-10** | Hoja de desvincular: `undelivered = pending + sending + unconfirmed` | Es lo que el `DELETE` de `unlink` hace perder sin haberse confirmado. `accepted`, `ignored` y `dropped` no son pérdida nueva |
| **DM-11** | Evento nuevo `lastfm.scrobbling_changed`, con `data: {}` | `notify_link_changed` rechaza estados fuera de su lista (`link_notify.py:35-36`), y el recuento no es un cambio de vínculo |
| **DM-12** | Turno por usuario sólo sin filas `sending`; el lote se cierra también en la primera fila con `next_attempt_at` futuro | Un lote en vuelo por usuario conserva el orden, que `SKIP LOCKED` por sí solo no garantiza |
| **DM-13** | La sonda del 13 sin resultado concluyente (ni bien ni 13): lote `pending`, sin intento, *backoff* de `NOT_SENT` | El ADR sólo define los dos resultados claros |
| **DM-14** | Cola de love: detalle de §6 (nombres nulos en `unlove`, decisión final al reclamar, borrado de `sent` sólo si la versión coincide) | El ADR remite la máquina a la spec |
| **DM-15** | `unlink` y los caminos de revincular toman primero `lastfm_link` `FOR UPDATE` | Leer `undelivered` con la fila bloqueada, para que el recuento coincida con lo borrado. El `DELETE` ya serializa con el `FOR SHARE` de encolar |
| **DM-16** | Orden `melora lastfm clear-stop`; `stop_reason` ∈ `suspended`, `invalid_key`, `bad_signature` | El ADR dejó el nombre a la spec |
| **DM-17** | Parser: claves exactas de lo medido; `accepted`, `ignored` y `code` admiten entero o cadena decimal ASCII | Tolerar la forma numérica no arriesga nada; una clave rara cae a `unconfirmed`, que es seguro |
| **DM-18** | Textos de cliente en inglés, §9; la línea de `unconfirmed` sin «Retry» en `auth_error`; hoja existente para el aviso de reintento | Idioma de la app (DM-7 de M21) y reutilizar componentes |
| **DM-19** | Now Playing sólo sale del cliente con estado conocido `linked`; lo desconocido no envía | Guía §3.5.5: quien no tiene Last.fm no cuenta sus inicios |
| **DM-20** | `ListenOutcome` gana `listen_id: UUID \| None = None`, relleno sólo en `recorded` | El outbox se indexa por `listen_id` y hoy no llega a la ruta (`models.py:75-78`); el `INSERT` ya hace `RETURNING id` (`listen_store.py:37`) |
| **DM-21** | Purga cada 60 s, 500 filas por lote, con un registro agregado por estado. Las métricas de `0012:192-197` quedan fuera | Vigila `unconfirmed` (ADR, Validación) sin añadir infraestructura |
| **DM-22** | «Automatic scrobbling»: verde del prototipo con `linked`, atenuada sin «Coming soon» en el resto. Las otras dos siguen con «Coming soon» en todos los estados | M:1500 y D-293.1 |

## 1. Alcance

**Entra** `[OWNER D-293]`: scrobbling por outbox; Now Playing; like ⇒ `track.love` y unlike ⇒ `track.unlove`; la línea de estado, «Recently scrobbled», ventajas y subtítulo en la tarjeta; recuento en la hoja de desvincular; `auth_error` por error 9 (inferencia hasta M14); puerta mínima (disyuntor del 29, parada, ritmo fijo); migración 0045.

**No entra:**
- **M22b:** Last.fm → Melora, importación, diff, Needs your pick, `pending_resolution` (guía §8). `lastfm_love_sent` es la única base que se deja. «Your loved tracks in sync» sigue en «Coming soon».
- **M23:** mixes, lecturas `user.*`, clases P3-P5, reparto 20/80 y AIMD `[OWNER D-295.1]`.
- **M24b:** estado en Administración; hasta entonces un 26 se levanta por CLI.
- `chosenByUser` y `albumArtist` no se envían `[OWNER D-293.10, D-294.2]`; `autocorrect`, tampoco. Sin envío final al desvincular `[OWNER D-293.11]`. Sin interruptor `[OWNER D-293.14]`. Sin imágenes de Last.fm `[OWNER D-294.8]`. `cb` se queda `[OWNER D-294.3]`.
- **Fuera para siempre en este diseño:** usar `user.getRecentTracks` para resolver un `unconfirmed` (guía §3.4).

## 2. Contratos

Rutas bajo sesión, errores en el `problem` existente con `code`. Ninguna respuesta lleva `sk`, `api_sig` ni el secreto.

### 2.1 `GET /api/v1/me/integrations/lastfm`: cambia, de forma aditiva

Discriminador sin cambios: `state` (M21 DM-1). **El cliente nunca elige variante por presencia de clave**; la clave nueva está siempre, y es `null` salvo con `linked` y `auth_error`.

```json
{
  "state": "linked",
  "username": "joel_rocks",
  "linked_at": "2026-10-30T10:00:00Z",
  "pending": null,
  "last_failure": null,
  "instance": { "state": "configured", "missing_settings": null },
  "manage_apps_url": "https://www.last.fm/settings/applications",
  "scrobbling": { "unconfirmed": 3, "discarded": 1, "undelivered": 5 }
}
```

```json
{ "state": "not_linked", "username": null, "linked_at": null, "pending": null, "last_failure": null,
  "instance": { "state": "configured", "missing_settings": null },
  "manage_apps_url": "https://www.last.fm/settings/applications", "scrobbling": null }
```

| Campo | Filas contadas |
|---|---|
| `unconfirmed` | `state = 'unconfirmed'`, también si ya venció la ventana y la purga no ha pasado |
| `discarded` | `state = 'dropped' AND drop_reason <> 'account_changed' AND resolved_at > now() - retención` `[OWNER D-294.7, D-296]` |
| `undelivered` | `state IN ('pending','sending','unconfirmed')` `[DM-10]` |

`ignored` no se cuenta nunca `[OWNER D-293.16]`; los loves abandonados, tampoco `[OWNER D-295.3]`. Las respuestas de `POST /link`, `/link/confirm` y `/scrobbles/retry` llevan la misma forma, porque salen de `state_body` (`lastfm_link.py:45`).

### 2.2 `GET /api/v1/me/integrations/lastfm/scrobbles/recent`: nueva

```json
{
  "items": [
    {
      "listen_id": "0d8d…",
      "played_at": "2026-10-30T09:58:12Z",
      "row": { "item_id": "0d8d…", "position": 1, "track": { "id": "…", "title": "…", "artists": [], "album": null,
               "duration_ms": 210000, "isrc": null, "variant": {}, "variant_key": "…", "availability": "…", "artwork": null },
               "user_state": { "is_liked": false, "in_library": false, "added_at": null }, "availability": "…",
               "audio": null, "playback_state": "idle", "download_progress": null, "acquisition_job": false,
               "pick_ref": null, "failure": null, "available_actions": [] }
    }
  ]
}
```

- Sin `next_cursor`: como mucho 3, las últimas `accepted` por `timestamp_utc DESC, id DESC` `[OWNER D-293.8, D-294.6]`. Sin vínculo, o sin ninguna, `{"items": []}` y `200`.
- `row` es `TrackListItem` compuesto como en `history.py:176-189`, con `item_id = listen_id`. Por `listen_id → listen.track_id`, siguiendo `merged_into_id` `[ADR §3]`. La fila es la del usuario que mira; una pista sin audio sale con su `availability`, igual que en el historial.
- Sin datos de Last.fm, así que sin atribución añadida (guía §3.8).

### 2.3 `POST /api/v1/me/integrations/lastfm/scrobbles/retry`: nueva

Sin cuerpo. **Único** camino `unconfirmed → pending` `[OWNER D-293.3]`. En una transacción: `FOR SHARE` del vínculo; dentro de ventana a `pending` con `attempts = 0`, `claimed_at = NULL` y `next_attempt_at` según DM-4 y DM-5; fuera de ventana a `dropped(unconfirmed_expired)`. Responde `200` con §2.1. Repetirlo con 0 filas también da `200`.

| HTTP | `code` | Cuándo |
|---|---|---|
| 409 | `lastfm_not_linked` | sin fila de vínculo |
| 409 | `lastfm_auth_error` | vínculo en `auth_error` `[DM-4]` |
| 429 | `rate_limited` | más de 6/min por usuario, con `Retry-After`, como `START_RATE_LIMIT_PER_MINUTE` |

### 2.4 `POST /api/v1/me/now-playing`: nueva

```json
{ "track_id": "3f2a…" }
```

Modelo `extra = "forbid"`. Respuesta **`204` sin cuerpo** en todos estos casos, sin esperar a Last.fm `[OWNER D-293.2, DM-3]`: enviado al conjunto de hilos, sin vínculo, `auth_error`, pista no visible (`is_track_visible_to_user`), puerta cerrada (§4), intervalo por usuario de 2 s, conjunto de hilos lleno. `401` y `422` los normales; `503` sólo si la base no responde. **Ningún 429**: nada lo reintentaría. No escribe en ninguna tabla ni registra el nombre ni el id de la pista `[ADR §2]`. Cualquier fallo de Last.fm se descarta; sólo 26 y 29 actúan sobre la puerta `[ADR §6]`.

### 2.5 Rutas existentes, sin cambio de forma

`POST /me/listens`, `PUT` y `DELETE` de like, y `DELETE …/lastfm/link`: los mismos códigos y cuerpos; sólo ganan efectos en la misma transacción (§8).

### 2.6 Tiempo real

| Evento | Datos | Cuándo |
|---|---|---|
| `lastfm.scrobbling_changed` **(nuevo)** | `{}` | Tras confirmar cualquier cambio a `accepted`, `unconfirmed` o `dropped`, o un reintento. Como mucho uno por lote aplicado y por turno de purga y usuario, sólo a los streams del dueño |
| `account.link_changed` `{provider, state: "auth_error"}` | Ya en contrato | Lo emite el worker al marcar `auth_error`; `auth_error` ya está admitido (`link_notify.py:29`) |

Camino worker ⇒ api: canal `NOTIFY` propio `melora_lastfm_scrobbling`, con `{"user_id"}`, como `melora_account_links` (`link_notify.py:26`). **`stream_queue.py:69`:** el tipo nuevo entra en la tupla de efímeros; si no, con la cola llena pediría una foto de descargas. El cliente relee §2.1 y §2.2 al recibirlo, con `hello` o al volver a primer plano.

### 2.7 Compatibilidad con la app instalada

| Cambio | App instalada | Base |
|---|---|---|
| Clave `scrobbling` en §2.1 | La ignora | `lastfm_status_response.dart:13-31`, **leído**: `state` decide, y no se consulta por presencia |
| Evento nuevo | Lo descarta | `realtime_events.dart:248-249`, **leído** |
| `account.link_changed` con `auth_error` | Relee y pinta la tarjeta, que ya tiene ese estado | `realtime_events.dart:232-236`, sin validar `state` |
| Rutas nuevas | No las llama. No enviará Now Playing y no verá la línea: se aceptan como carencia hasta actualizar | — |
| App nueva contra servidor antiguo | `404` en §2.2 y §2.4 se tratan como «sin datos», sin error visible | `scrobbling: null` ⇒ sin línea `[DM-1]` |

Sin capacidad nueva en `server_features`.

## 3. Migración 0045

`down_revision = "0044_lastfm_link"`. 0044 no se edita; el comentario de la 0045 declara que deja de valer el de `0044:155-158`.

**`scrobble_outbox`** `[ADR §3]`

| Columna | Tipo |
|---|---|
| `id` | `uuid` PK |
| `user_id` | `uuid` NOT NULL, FK `app_user` `CASCADE` |
| `listen_id` | `uuid` NOT NULL, `UNIQUE`, **sin FK** |
| `artist`, `track` | `text` NULL |
| `album` | `text` NULL |
| `duration_s` | `integer` NULL, `> 0` |
| `timestamp_utc` | `timestamptz` NOT NULL |
| `state` | `text` NOT NULL DEFAULT `'pending'` |
| `attempts` | `integer` NOT NULL DEFAULT 0, `>= 0` |
| `next_attempt_at` | `timestamptz` NOT NULL DEFAULT `now()` |
| `claimed_at`, `resolved_at` | `timestamptz` NULL |
| `ignored_code` | `integer` NULL |
| `drop_reason` | `text` NULL |
| `created_at` | `timestamptz` NOT NULL DEFAULT `now()` |

Tuplas literales, con el nombre que busca la prueba de arquitectura: `_SCROBBLE_OUTBOX_STATES = ("pending","sending","accepted","ignored","unconfirmed","dropped")`, `_SCROBBLE_DROP_REASONS = ("rejected","expired","retries_exhausted","unconfirmed_expired","account_changed")`.

`CHECK`:
- estado y motivo en sus tuplas;
- `(state = 'dropped') = (drop_reason IS NOT NULL)`;
- `(state = 'ignored') = (ignored_code IS NOT NULL)`, y `ignored_code >= 1 AND ignored_code <> 5` `[DM-8]`: **un 5 en esa columna es una confusión con `error` 5**, y debe fallar;
- `(state = 'sending') = (claimed_at IS NOT NULL)`;
- `(state IN ('accepted','ignored','dropped')) = (resolved_at IS NOT NULL)`;
- `state IN ('pending','sending','unconfirmed')` ⇒ `artist`, `track` no nulos; terminal ⇒ `artist`, `track`, `album`, `duration_s` nulos.

Índices: `UNIQUE (listen_id)`; `(user_id, timestamp_utc, id) WHERE state = 'pending'`; `(claimed_at) WHERE state = 'sending'`; `(timestamp_utc) WHERE state IN ('pending','unconfirmed')`; `(resolved_at) WHERE resolved_at IS NOT NULL`; `(user_id, timestamp_utc DESC, id DESC) WHERE state = 'accepted'`; `(user_id, state)`.

**`lastfm_love_queue`** `[ADR §7, DM-14]`: PK `(user_id, track_id)`; FK `app_user` y `track`, las dos `CASCADE`; `action` (`_LOVE_ACTIONS = ("love","unlove")`); `artist`, `track` `text` NULL; `state` (`_LOVE_QUEUE_STATES = ("pending","sending")`); `attempts`; `next_attempt_at`; `claimed_at` NULL; `version bigint NOT NULL DEFAULT 1`; `created_at`. `CHECK (action = 'love') = (artist IS NOT NULL AND track IS NOT NULL)` y `(state = 'sending') = (claimed_at IS NOT NULL)`. Índices `(next_attempt_at) WHERE state = 'pending'`, `(claimed_at) WHERE state = 'sending'`.

**`lastfm_love_sent`** `[ADR §7]`: PK `(user_id, track_id)`; las mismas FK; `artist`, `track` NOT NULL; `sent_at` NOT NULL.

**`lastfm_instance_state`** `[ADR §2]`: `id smallint` PK DEFAULT 1, `CHECK (id = 1)`; `stopped_at`, `stop_reason` NULL (`_LASTFM_STOP_REASONS = ("suspended","invalid_key","bad_signature")`), `CHECK ((stopped_at IS NULL) = (stop_reason IS NULL))`; `rate_limited_until` NULL; `consecutive_rate_limits integer NOT NULL DEFAULT 0`. **La migración hace el `INSERT` de la única fila**; `UPDATE` sobre 0 filas sería un fallo silencioso.

**GRANT** `[ADR §1]`: exactamente la tabla del ADR, con los roles por `validate_role_name`. `downgrade`: `REVOKE SELECT (session_key_ciphertext, session_key_key_version, lastfm_username_key, linked_at)` y `REVOKE UPDATE (status, status_changed_at)` sobre `lastfm_link`, luego soltar las tablas. `SELECT … FOR SHARE` exige `UPDATE` en alguna columna; el worker lo tiene en dos.

**Puntos de contacto:**
- `tests/integration/test_owner_bootstrap.py:111`: añadir al `TRUNCATE` `lastfm_love_sent, lastfm_love_queue, scrobble_outbox`. `lastfm_instance_state` **no** va, porque no cuelga de `app_user` y borrar su fila rompería la puerta; las pruebas que la tocan la restablecen con `UPDATE`.
- `S:data/user_scoped_tables.py:74-75`: las tres tablas de usuario, por `user_id`.
- `S:identity/user_deletion.py:99`: nombrar las tablas en el comentario del registro; las purga el `CASCADE`.
- **Batería de integración completa**, con `MELORA_DB_NAME=melora_ci` explícito (`.claude/rules/server.md`).

## 4. Puerta y disyuntor

Base `[ADR §2]`. Módulo `lastfm/gate.py`. Lectura antes de cada llamada, escritura sólo ante 26, 29, 10 y 13.

**Hueco (a), cerrado `[DM-6]`.** Predicado único, sin mirar el reloj:

```text
parada       := stopped_at IS NOT NULL
disyuntor    := rate_limited_until IS NOT NULL   -- aunque ya haya vencido
```

**Mientras `rate_limited_until` no sea `NULL`, la puerta sigue cerrada, también ya vencido el plazo: sólo la sonda del worker la pone a `NULL`.** Vencer no reabre: sólo da derecho a sondear.

| Llamante | `parada` | `disyuntor` |
|---|---|---|
| Worker, envíos | No llama | No llama, no reclama. `pending` sin intento |
| Worker, sonda | No | Sólo si `rate_limited_until <= now()` |
| `api`, Now Playing | Descarta | Descarta |
| `api` o worker, auth | Falla como hoy (`lastfm_instance_rejected`) | **Pasa** `[ADR §2]` |

**Sonda con reserva.** Para que dos procesos no sondeen a la vez: `UPDATE … SET rate_limited_until = now() + <espera actual> WHERE rate_limited_until <= now() RETURNING …`. Sólo quien recibe fila llama a `auth.getToken`. Un fallo a mitad deja el plazo movido y se reintenta sola.

| Resultado de la sonda | Efecto |
|---|---|
| `ok` | `rate_limited_until = NULL`, `consecutive_rate_limits = 0` |
| 29 | `consecutive_rate_limits + 1`, espera doble |
| 26, 10 | Parada; y el disyuntor queda como estaba |
| Cualquier otro (`NOT_SENT`, 5xx, 8, 11…) | Sigue cerrado; la espera no se dobla ni el contador sube |

**Un 29 fuera de la sonda** (`api` o worker): `consecutive_rate_limits + 1`, `rate_limited_until = GREATEST(existente, now() + espera)`. La espera es `min(1 h, 60 s·2^(n-1))` con *jitter* de hasta +20 % `[ADR §2]`. Una llamada de auth con éxito **no** cierra el disyuntor.

**Parada.** 26: `suspended`, sólo se levanta con `melora lastfm clear-stop` `[DM-16]`, que escribe lo que levanta y sólo actúa con esa razón. 10: `invalid_key`; 13 con sonda en 13: `bad_signature`; el arranque de `api` y worker limpia esas dos, y la primera llamada las repone si sigue mal. Si el worker no corre, un disyuntor abierto deja Now Playing callado: se acepta, y la cola ya está parada de todos modos.

**Ritmo** `[ADR §2]`: worker, una petición cada vez, intervalo mínimo 1 s. Sin coordinar con `api`.

**Configuración** (`platform/config.py`) `[a verificar en S3 los nombres de entorno]`: `scrobble_enqueue_window_days` 14, `scrobble_terminal_retention_days` 14, `scrobble_max_attempts` 10 `[OWNER D-293.6]`; intervalo del worker 1 s, base 60 s y tope 3600 s del disyuntor, intervalo de Now Playing 2 s, hilos de Now Playing 4, recuperación de `sending` 120 s. **Todas son presupuesto interno, no límites de Last.fm** `[OFICIAL, ausente]`. Sin la validación `retención ≥ ventana` `[ADR §3]`.

## 5. Máquina de estados del outbox

Nace `pending` sólo con `recorded` y las condiciones de `[ADR §4]`. Nada más crea filas.

| De | A | Quién | Cuándo y efecto |
|---|---|---|---|
| — | `pending` | Ruta `/me/listens` | Misma transacción que la escucha. `next_attempt_at` según DM-5 |
| `pending` | `sending` | Worker, reclamar | Turno del usuario (más abajo). `claimed_at = now()` |
| `pending` | `dropped(expired)` | Worker, reclamar o purga | `now - timestamp_utc > ventana` |
| `pending` | `dropped(account_changed)` | `link_store`, revincular | Otra cuenta `[OWNER D-293.7]` |
| `sending` | `accepted` | Worker, aplicar | Casada, `ignored_code` 0. Vacía nombres, `resolved_at` |
| `sending` | `ignored(ignored_code)` | Worker, aplicar | Casada, `ignored_code` 1-4 o desconocido. Vacía nombres; un registro con el código, nunca con el nombre `[OWNER D-293.16]` |
| `sending` | `pending` sin intento | Worker, aplicar | Casada, `ignored_code` 5, y **todas** las `pending` del usuario pasan a `next_attempt_at` = siguiente 00:00 UTC `[OWNER D-294.5]` |
| `sending` | `pending` sin intento | Worker, aplicar | `NOT_SENT` (+60 s); `error_code` 9, 29, 26, 10 o 13 con sonda en 13; 13 con sonda inconcluyente `[DM-13]`; 4 (pausa de 1 h en todas las `pending` del usuario) |
| `sending` | `pending`, intento +1 | Worker, aplicar | `error_code` 11, 16, con *backoff* |
| `sending` | `dropped(retries_exhausted)` | Worker, aplicar | 11 o 16 con `attempts` = 10 `[OWNER D-293.6]` |
| `sending` | `dropped(rejected)` | Worker, aplicar | `error_code` 2, 3, 5, 6, 7, 15, 27, otro entero, HTTP 400; 13 con sonda bien |
| `sending` | `unconfirmed` | Worker, aplicar | `MAYBE_DELIVERED`; `error_code` 8 `[OWNER D-294.4]`; `error` no entero; `ok` ilegible; excepción del parser; fila no casada; `@attr` incoherente (lote entero) |
| `sending` | `unconfirmed` | Worker, barrido | `claimed_at` de hace más de 120 s; **en cada turno**, no sólo al arrancar `[ADR §5]` |
| `sending` | `dropped(account_changed)` | `link_store`, revincular | Otra cuenta. Lo que aplique después el lote en vuelo toca 0 filas |
| `unconfirmed` | `pending` | **Sólo** `POST …/scrobbles/retry` | §2.3 |
| `unconfirmed` | `dropped(unconfirmed_expired)` | Purga o reintento | Fuera de ventana |
| `unconfirmed` | `dropped(account_changed)` | `link_store`, revincular | Otra cuenta `[OWNER D-295.2]` |
| `accepted`, `ignored` | borrada | `link_store`, revincular | Otra cuenta `[OWNER D-295.2]` |
| `accepted`, `ignored`, `dropped` | borrada | Purga | `resolved_at` vencida; se conservan las 3 últimas `accepted` por usuario `[OWNER D-294.6]` |
| cualquiera | borrada | `unlink` o `CASCADE` | §8 |

**Aplicar** sólo actúa `WHERE id = ANY(:ids) AND state = 'sending' AND claimed_at = :claim`; 0 filas no es error.

**Turno de usuario** (`[ADR §2, §5]`, DM-12). Cursor sobre `user_id`, un lote por turno. Tiene turno si: su vínculo está `linked`; sin filas `sending`; y su `pending` más antigua, por `timestamp_utc, id`, tiene `next_attempt_at <= now`. Reclamar: `FOR UPDATE SKIP LOCKED` en ese orden, hasta 50; se cierra en la primera colisión de segundo o `next_attempt_at` futuro. Se lee `linked_at` y `sk` cifrada; se descifra sólo fuera de la transacción. El `UPDATE` a `auth_error` lleva la guarda de `[ADR §1]` y anuncia `account.link_changed`.

**Fila ⇔ respuesta** `[ADR §5]`: se casa por la **cadena** `timestamp`. `duration[i]` es `duration_s` truncado, y se omite si es nulo; opcionales vacíos no se envían.

## 6. Máquina de la cola de love

Cada fila es la última intención por `(user_id, track_id)`. No hay estados terminales: lo terminado se borra.

| De | A | Quién | Cuándo y efecto |
|---|---|---|---|
| — o cualquiera | `pending` | Ruta de like | `put_like` cambió de verdad y hay vínculo (también `auth_error`). `action='love'`, nombres actuales. *Upsert*: `attempts = 0`, `version + 1`, `claimed_at = NULL`, `created_at = now()` |
| — o cualquiera | `pending` | Ruta de unlike | `delete_like` cambió y hay fila en `lastfm_love_sent` **o** en la cola. `action='unlove'`, nombres `NULL`. Mismo *upsert*. Sin ninguna de las dos, no se encola `[OWNER D-294.1]` |
| `pending` | `sending` | Worker, reclamar | Vínculo `linked`, puerta abierta. `love`: *upsert* en `lastfm_love_sent` con los nombres, **en la misma transacción** `[ADR §7]`. `unlove`: se leen de ahí los nombres |
| `pending` | borrada | Worker, reclamar | `unlove` sin fila en `lastfm_love_sent`: sin llamada. Es lo que hace que like y unlike seguidos no salgan |
| `pending` | borrada, registro | Worker, reclamar o purga | Ventana de 14 días desde `created_at` |
| `sending` | borrada | Worker, aplicar | 200 sin `error`, **sólo si `version` es la reclamada**. Con `unlove`, borra también `sent`. Si la versión cambió, no borra nada: un *upsert* ya dejó la fila en `pending` |
| `sending` | `pending` sin intento | Worker, aplicar | `NOT_SENT`; `error_code` 9, 4, 29, 26, 10; 13 con sonda en 13 o inconcluyente |
| `sending` | `pending`, intento +1 | Worker, aplicar | `MAYBE_DELIVERED`, 8, 11, 16, `error` no entero `[ADR §6]`. Con el 10.º, borrada y registro; `sent` se queda porque pudo llegar |
| `sending` | borrada, registro | Worker, aplicar | Rechazo definitivo: 2, 3, 5, 6, 7, 15, 27, otro entero, 400, 13 con sonda bien. Con `love`, borra `sent` |
| `sending` | `pending`, intento +1 | Worker, barrido | `claimed_at` de hace más de 120 s: `[MEDIDO M9, M10, M11]` repetir es inocuo |
| cualquiera | borrada | `link_store` | Desvincular o revincular con otra cuenta, con `lastfm_love_sent` `[ADR §7]`. Misma cuenta: se conservan |

Toda escritura de aplicar lleva `AND version = :reclamada`. **Límite que se acepta:** un love de re-like rechazado borra un `sent` de un love anterior que sí llegó; el fallo es un corazón de más, nunca un borrado. Un turno del usuario procesa un love como mucho, tras su lote de scrobbles; ninguna llamada en la transacción. `put_like` y `delete_like` pasan a devolver si cambió: `put_like` conserva `liked_at` (`library.py:494`) y añade un booleano; firma `[a verificar en S11]` contra `like_store.py:80-110`.

## 7. Errores y parser

### 7.1 Hueco (b): dos nombres, siempre `[DM-8]`

| Nombre | De dónde | Tipo | Vive en | 5 significa |
|---|---|---|---|---|
| **`ignored_code`** | `scrobbles.scrobble[].ignoredMessage.code`, dentro de un `ok` | cadena en el cable `[MEDIDO M2]`, `int` en Melora | Parser; columna `scrobble_outbox.ignored_code` | **Límite diario**: `pending`, pausa hasta el día UTC siguiente `[OWNER D-294.5]` |
| **`error_code`** | `{"error": N}` del cuerpo | número `[MEDIDO M1]` | Excepción del cliente y registro; **sin columna** | **Formato inválido**: `dropped(rejected)` `[ADR §6]` |

En código, ningún identificador se llama `code` a secas, y ninguna función los recibe por el mismo parámetro. Las pruebas P-5 y P-6 exigen los dos 5 con sus reacciones opuestas. El `CHECK` de §3 es la red de seguridad.

Entrega y mapa de errores: `[ADR §6]`, sin copiarlos aquí. El registro lleva `error_code` o `ignored_code`, y nunca `sk`, `api_sig`, cuerpo ni nombres.

### 7.2 Algoritmo de `track.scrobble`

Entrada: cuerpo decodificado y lista de cadenas `timestamp` enviadas. Se lee el cuerpo también con no 200 `[MEDIDO M1]`.

1. Clave `error`: entero ⇒ `error_code`. No entero ⇒ `unconfirmed` `[ADR §6]`.
2. Sin `scrobbles`, o `@attr` o `scrobble` ausentes ⇒ `unconfirmed`. `scrobble` objeto ⇒ lista de uno `[MEDIDO M2, M6]`.
3. `@attr.accepted` e `ignored` enteros o cadena decimal `[DM-17]`, y `accepted + ignored = enviadas`, y ambos iguales al recuento de entradas con `code` 0 y distinto de 0. Si no ⇒ **todo el lote `unconfirmed`** `[ADR §5.4]`. Sin atajo para `ignored = 0`.
4. Cada entrada: `timestamp` debe ser cadena; `ignored_code` sale de `ignoredMessage.code`. **Decide el código**; `#text` se ignora `[MEDIDO M2]`. Un `ignored_code` ausente o no numérico deja el recuento de `@attr` sin cuadrar, así que gana el paso 3: todo el lote `unconfirmed`. Este paso sólo se aplica si `@attr` cuadra.
5. Por fila enviada: exactamente una entrada con su `timestamp` ⇒ reacción de §5. Ninguna o varias ⇒ `unconfirmed`. Entrada sobrante ⇒ sólo un recuento en el registro.
6. **Nunca** por posición `[MEDIDO M5]`, ni por nombre: `corrected` se ignora `[OWNER D-293.15]`.
7. Cualquier excepción ⇒ `unconfirmed`, nunca reintento.

### 7.3 *Fixtures*

**Procedencia, sin maquillar:** el guion de medir imprime formas, no el cuerpo, así que **éstos son JSON reconstruidos de `mediciones-m22.md`**, con estructura, tipos y claves medidos. Inventados, y sólo ellos: el valor de cada `timestamp` y el texto de `message`. En M5, el `code` `"1"` de la 4 se deduce de M2, misma causa, y el resto de claves, de M3; la igualdad de `timestamp` entrada a entrada es `[INFERENCIA]`, según `[ADR, Contexto 2]`. No sirven de referencia `tests/unit/test_measure_lastfm.py:35`, con `"Artist ignored"`, porque lo medido es un `#text` vacío. Sin secretos.

**M2, una pista filtrada, objeto:**

```json
{"scrobbles":{"@attr":{"ignored":1,"accepted":0},"scrobble":{
  "artist":{"corrected":"0","#text":"Unknown Artist"},
  "album":{"corrected":"0"},
  "track":{"corrected":"0","#text":"Canción de prueba 0"},
  "ignoredMessage":{"code":"1","#text":""},
  "albumArtist":{"corrected":"0","#text":""},
  "timestamp":"1761800000"}}}
```

**M5, lote mixto: enviadas 3, 4, 5; devueltas 3, 5, 4:**

```json
{"scrobbles":{"@attr":{"ignored":1,"accepted":2},"scrobble":[
  {"artist":{"corrected":"0","#text":"Melora Prueba Ñandú"},"album":{"corrected":"0"},
   "track":{"corrected":"0","#text":"Canción de prueba 3"},
   "ignoredMessage":{"code":"0","#text":""},"albumArtist":{"corrected":"0","#text":""},"timestamp":"1761800003"},
  {"artist":{"corrected":"0","#text":"Melora Prueba Ñandú"},"album":{"corrected":"0"},
   "track":{"corrected":"0","#text":"Canción de prueba 5"},
   "ignoredMessage":{"code":"0","#text":""},"albumArtist":{"corrected":"0","#text":""},"timestamp":"1761800005"},
  {"artist":{"corrected":"0","#text":"Unknown Artist"},"album":{"corrected":"0"},
   "track":{"corrected":"0","#text":"Canción de prueba 4"},
   "ignoredMessage":{"code":"1","#text":""},"albumArtist":{"corrected":"0","#text":""},"timestamp":"1761800004"}]}}
```

Con enviadas `1761800003, 1761800004, 1761800005`, se espera: 3 `accepted`, 4 `ignored(1)`, 5 `accepted`.

**M8, `track.updateNowPlaying`** (no se analiza; basta `200` sin `error`):

```json
{"nowplaying":{"artist":{"corrected":"0","#text":"Melora Prueba Ñandú"},"track":{"corrected":"0","#text":"Canción de prueba 7"},
  "album":{"corrected":"0","#text":""},"albumArtist":{"corrected":"0","#text":""},"ignoredMessage":{"code":"0","#text":""}}}
```

**M1, error, HTTP 400 sin `Retry-After`:**

```json
{"message":"texto de Last.fm, no conservado por el guion","error":6}
```

**`track.love` y `track.unlove`, HTTP 200** `[MEDIDO M9, M10, M11]`:

```json
{}
```

Éxito es 200 sin clave `error`; nada más se analiza `[ADR §8]`.

## 8. Encolar, revincular y desvincular

Reglas `[ADR §4, «Revincular y desvincular»]`. Esta spec fija:

- **Encolar:** `record_listen` devuelve `listen_id` `[DM-20]`; una función de `lastfm/` llamada desde `listens.py:160-162`. `FOR SHARE` del vínculo la primera vez por petición, y su resultado vale para todo el lote, porque el bloqueo dura hasta el `COMMIT`. Nombres: `[OWNER D-293.15]`, álbum como `track_row.py:541-551`; `duration_s` desde `listen.duration_ms`, truncado `[ADR §1]`. La fila de escucha nunca falla por el outbox: un fallo de la base hace caer la transacción, como hoy, y la cola del cliente reenvía.
- **Revincular:** en los dos caminos (`api` y el `attend_pending` del worker), con el `FOR UPDATE` de DM-15 antes del `_DELETE_AUTH_ERROR_LINK` (`link_store.py:81`).
- **Desvincular** (`link_store.py:328-336`): `FOR UPDATE` del vínculo, y en la misma transacción borra las tres tablas del usuario. La hoja usa `undelivered`, leído al abrirla, §9.4.
- **Borrar usuario:** `CASCADE`. Un lote en vuelo actualiza 0 filas.

## 9. Cliente

Antes de tocar nada, `docs/architecture/ui-feedback-guide.md`. **Una misma pantalla** en móvil y escritorio (D-20). Prototipo: `M:655-682`, `M:1492-1504`. La fidelidad se comprueba contra el HTML.

### 9.1 Tarjeta

| Elemento | `linked` | `auth_error` | Otros estados |
|---|---|---|---|
| Título | `Connected as <user>` (ya está) | Ya está | Ya está |
| Subtítulo | **`Melora sends every play to your profile.`** `[OWNER D-293.13, M:1495]`, sustituye a `lastFmConnectedSub` | Ya está | Ya está |
| `Automatic scrobbling` | Verde `#35D6A4` y punto `rgba(53,214,164,.9)`, sin etiqueta `[DM-22]` | Atenuada, sin etiqueta | Atenuada, sin etiqueta |
| `Recommendations on Home` | Atenuada, `Coming soon`. **Desde M23b (2026-11-03):** como `Automatic scrobbling`, verde con el vínculo `linked` | Atenuada, sin etiqueta (desde M23b) | Atenuada, sin etiqueta (desde M23b) |
| `Your loved tracks in sync` | Atenuada, `Coming soon` `[OWNER D-293.1]` | Igual | Igual |
| Línea sin confirmar | Con `unconfirmed > 0` | Sin `Retry` `[DM-18]` | No |
| Línea descartados | Con `discarded > 0`, sin cerrar `[OWNER D-294.7]` | Igual | No |
| Recently scrobbled | Con `items` | Con `items` | No |

`_Perk` (`lastfm_screen.dart:647-650`) hoy siempre pinta `Coming soon`, y necesita saber por ventaja si está disponible y activa.

### 9.2 Línea de estado `[OWNER D-293.5, D-293.3]`

| Caso | Texto en la línea | Accesibilidad |
|---|---|---|
| `unconfirmed = 1` | `1 scrobble unconfirmed · Retry` | Icono de aviso más texto: no sólo color |
| `unconfirmed = N` | `N scrobbles unconfirmed · Retry` | `Retry`, botón con su etiqueta |
| `discarded = N` | `N discarded` | Etiqueta `N scrobbles discarded` |

Dentro de la tarjeta, bajo los avisos y encima de las ventajas. Sin mención a `pending`: lo normal no se enseña.

### 9.3 Aviso de reintento

Pulsar `Retry` abre la hoja existente `showMeloraSheet`, porque D-293.3 obliga al aviso:

- Título: `Retry N scrobbles?` (`Retry 1 scrobble?`)
- Cuerpo: `They may already be on Last.fm. Retrying could duplicate them, and Melora can't remove duplicates.`
- Acciones: `Retry anyway`, `Cancel`.

### 9.4 Hoja de desvincular

Texto de D-66 sin tocar y, **sólo con `undelivered > 0`**, una frase más al final del `subtitle`:

`N scrobbles not yet confirmed by Last.fm will be discarded.` (`1 scrobble … `)

Sale sólo hablando de escuchas `[OWNER D-295.3]`. Al pulsar `Disconnect`: el control pasa a su estado ocupado, se relee §2.1 con un límite de 2 s y se abre la hoja. Si la lectura falla, se usa el último valor conocido; sin ninguno, `Any scrobbles not yet confirmed by Last.fm will be discarded.` `[DM-18]`.

### 9.5 Recently scrobbled

Título `Recently scrobbled` (`M:930`), en el estilo de `M:675`. Filas `TrackRow` con álbum, de `TrackListItemResponse.fromJson`, reproducibles `[OWNER D-293.8]`. Oculta sin elementos. `Scrobble` (`domain/lastfm.dart:182-194`) y su `artworkId` **se retiran**: son del modelo de datos de Last.fm, que ya no se usa. C4 comprueba antes que nada fuera de la pantalla los importe.

### 9.6 Now Playing

En `_markStartedIfPlaying` (`listen_accumulator.dart:195-203`), en el paso a `startedAt` no nulo, **una vez por `playbackId`**. Sólo con `isPrivate == false`, el usuario coincide, y `linkState == linked` `[OWNER D-293.2, DM-19]`. `POST` sin esperar ni reintentar, por un proveedor sumidero como `listenSinkProvider`. Pausa y reanudar no vuelven a enviar; repetir con `playbackId` nuevo, sí `[a verificar en C1]`. Sin efecto visible; un fallo no se ve. `[a verificar en C1]` que el `lastFmControllerProvider` esté cargado con la app en marcha, y qué hace el interceptor del cliente HTTP con un 401: un refresco y una repetición internos no se consideran un reintento de producto, pero la pieza lo dice en su informe.

### 9.7 Estados y feedback

| Estado o acción | Respuesta | Regla |
|---|---|---|
| Cargando recuentos y recientes | Nada: sin esqueleto ni sección vacía | R6 |
| Fallo al leer recientes o §2.1 ya cargada | Se queda lo último; sin ello, se oculta la sección. En la tarjeta, `Couldn't load scrobbling status · Try again` | R4 |
| `404` en §2.2 | Como vacío, sin aviso | §2.7 |
| Pulsar `Retry` | La hoja abre al instante | R1 |
| `Retry anyway` | `Retry` pasa a `Retrying…`, deshabilitado. **No es optimista**: el recuento lo trae la respuesta | R1, R7 |
| Reintento correcto | La línea baja a 0 y desaparece. Anuncio `N scrobbles queued to retry` | §1.3, R10 |
| Reintento fallido | La línea sigue y añade `Couldn't retry. Try again.` persistente en la tarjeta | R3, R4 |
| `409 lastfm_auth_error` o `lastfm_not_linked` | Relee §2.1 y la tarjeta cambia | §2.3 |
| Llega `auth_error` | Tarjeta de M21; anuncio de ese cambio | R10 |
| Cambio de recuentos por SSE | Línea sin animación llamativa; anuncio sólo si sube `unconfirmed` o `discarded` | R10, R11 |
| Movimiento reducido | Sin animación; quietas y con su texto, con `disableAnimations` **y** `reduceMotion` | R11 |

Un envío en curso nunca se ve: no hay «sending» que se confunda con un fallo (R7).

### 9.8 Desviaciones del prototipo

Para enseñar en el paquete y anotar en la guía §3 bis:

1. Línea de estado: no existe en el HTML `[OWNER D-293.5]`.
2. Dos ventajas con `Coming soon`, y una en verde; el prototipo enciende las tres `[OWNER D-293.1]`.
3. Aviso de reintento y la frase de la hoja de desvincular: no existen en el HTML.
4. «Recently scrobbled» se oculta sin datos; el prototipo siempre tiene sus 3 de ejemplo `[OWNER D-293.8]`.
5. `Melora sends every play…` no es literal (saltadas, privadas): se acepta `[OWNER D-293.13]`.

## 10. Pruebas

Sin red. Last.fm con `httpx.MockTransport`; cliente con repositorio falso y **filas con `fromJson`** y la forma real de §2. **Cada prueba exige verla en rojo con su mutación, pegar la salida y revertir antes de informar**, y comprobar `git diff` limpio de `src`/`lib`. Sin `git stash`. «Unitarias» = `tests/unit tests/architecture`.

| Id | Pieza | Qué | Mutación |
|---|---|---|---|
| U-T | S2 | `_call` con `sk`; `NOT_SENT` para `ConnectError` y TLS, `MAYBE_DELIVERED` para el resto, 200 ilegible y clase no prevista | `ReadTimeout` como `NOT_SENT` |
| U-F | S2 | Firma: vector oficial, `artist[10]`, no-ASCII, `format` fuera; `sk` fuera de `repr`, logs y excepciones | No ordenar los parámetros |
| P-1 | S2 | *Fixture* M2 ⇒ una entrada `ignored_code` 1 | Exigir `scrobble` lista |
| P-2 | S2 | *Fixture* M5, tal cual ⇒ 3 `accepted`, 4 `ignored(1)`, 5 `accepted` | **Casar por posición** |
| P-3 | S2 | `@attr` incoherente ⇒ lote `unconfirmed`, también con `ignored = 0` | Atajo «`ignored = 0`, todas `accepted`» |
| P-4 | S2 | Entrada sobrante, fila sin entrada, `timestamp` repetido o no cadena, `code` ausente o raro, excepción ⇒ `unconfirmed` | La fila no casada a `accepted` |
| P-5 | S2 | `ignored_code` 5 ⇒ resultado «límite diario» | Tratar 5 como desconocido |
| P-6 | S2 | `error_code` 5 ⇒ `REJECTED`; `ignored_code` desconocido 99 ⇒ `ignored` | Mismo mapa para los dos |
| P-7 | S2 | *Fixtures* M1, M8 y `{}` | Exigir `error` en 200 |
| M-1 | S3 | `upgrade`/`downgrade`; rol worker lee `sk` y marca `auth_error`; denegados `UPDATE lastfm_username`, `SELECT track_like`, `SELECT listen`; fila única sembrada; `CHECK` rechaza `ignored_code` 5; **batería completa** | Quitar el `INSERT` de la fila |
| G-1 | S4 | 29 abre; **vencido el plazo, `api` sigue viendo cerrado y Now Playing descarta**; sonda `ok` cierra; 29 dobla; otro resultado no dobla | Predicado con `rate_limited_until > now()` |
| G-2 | S4 | Dos sondas a la vez: una sola con la reserva; auth pasa con 29 y no con 26; 26 tras reinicio sigue; 10 y 13 se limpian al arrancar; `clear-stop` | Limpiar el 26 al arrancar |
| A-1 | S4 | Sólo `providers/lastfm_client.py` conoce el host; toda llamada pasa por la puerta | Host en otro módulo |
| E-1 | S5 | Encola sólo `recorded`; `started_at` borde; ventana; `auth_error` sí; sin vínculo no; dos vueltas dos filas; nombres copiados | Encolar también en `duplicate` |
| E-2 | S5 | *Upsert* no toca `linked_at`; hereda pausa (DM-5) | Quitar la herencia |
| B-1 | S6 | Tabla de §5 fila a fila contra doble con los *fixtures* | Cualquier transición a `pending` por `MAYBE_DELIVERED` |
| B-2 | S6 | **Ninguna ruta de código pasa de `unconfirmed` a `pending` salvo el POST** | Barrido que reenvíe |
| B-3 | S6 | Colisión de segundo: lote cerrado, segunda fila en el siguiente turno; `sending` bloquea el turno | Enviar ambos |
| B-4 | S6 | `ignored_code` 5: pausa todas las `pending`, sin intento, hasta 00:00 UTC, con ritmo y equidad | No pausar las demás |
| V-1 | S7 | Purga: `resolved_at`; conserva 3 `accepted` por usuario; `expired` y `unconfirmed_expired` | Sin `ROW_NUMBER` |
| R-1 | S8 | 9: `auth_error`, sin más envíos, otro usuario sigue; lote en vuelo no marca un vínculo nuevo | Quitar `linked_at` de la guarda |
| R-2 | S8 | Revincular otra cuenta: `dropped(account_changed)`, `accepted` e `ignored` borradas, cola y `sent` vacías; misma cuenta se entrega | Comparar sin `_key` |
| D-1 | S9 | Desvincular borra todo; recuento coincide; lote en vuelo no reinserta; encolar serializa con el `FOR UPDATE` | Quitar `FOR SHARE` |
| N-1 | S10 | `204` en cada descarte; sin escribir ninguna fila; `caplog` sin id ni nombre; salto rápido 2 s; hilos llenos descartan; fallo no reintenta | Registrar el nombre |
| L-1 | S11 | Tabla de §6; like y unlike seguidos sin llamada; `unlove` sin `sent` sin llamada; nombres de `sent`; cambio durante la llamada queda `pending` | Enviar `unlove` sin fila |
| L-2 | S11 | `put_like` repetido no encola; 8 y `MAYBE_DELIVERED` reintentan; 6 borra; 10.º intento borra | Encolar sin «cambió» |
| C-1 | S12 | §2.1 cada `state`; `scrobbling` siempre presente, `null` donde toca; `discarded` con retención; `ignored` fuera | Contar `ignored` |
| C-2 | S12 | §2.2 con forma de `TrackListItem`, 3 máx., fusionada sigue a la superviviente, sin vínculo `[]`, aislamiento entre usuarios | Sin `user_id` en el `WHERE` |
| C-3 | S12 | §2.3: dentro y fuera de ventana, `auth_error` `409`, pausa respetada, 429 | Sin comprobar ventana |
| S-1 | S13 | Evento sólo al dueño; efímero con cola llena sin pedir foto | Fuera de la tupla de `stream_queue` |
| CU-1 | C1 | Primer `playing` un aviso; pausa ninguno; repetir uno; **privada cero**; sin vínculo cero | Quitar `isPrivate` |
| CU-2 | C2 | Parser con `scrobbling` nulo, ausente, tipos raros; **servidor sin la clave no rompe**; ventajas por estado | Discriminar por presencia |
| W-1 | C3 | Línea: singular y plural; sin `Retry` en `auth_error`; aviso; ocupado ≤ 100 ms; fallo con marca; anuncio; móvil y escritorio; movimiento reducido | Reintentar sin aviso |
| W-2 | C4 | Recientes ocultos y con 3; fila reproducible; `404` sin error; forma real con `fromJson` | Mostrar con vacío |
| W-3 | C5 | Hoja con N, sin frase con 0, y genérica con la lectura caída | Mostrar «0 scrobbles» |
| CU-3 | C6 | `lastfm.scrobbling_changed` y `hello` releen | No releer en `hello` |

## 11. Piezas

Una por encargo. S1 ya está hecha (`44dce3c4`). Prioridad interna: producción, luego unitarias, y siempre primero el informe. Requisito previo de todo: ADR-0034 aceptada y aplicadas sus enmiendas de §9.

| Pieza | Agente | Qué | Depende |
|---|---|---|---|
| S2 | `server-engineer` | `_call` con `sk`, entrega, cuatro métodos, parser §7, U-T, U-F, P-* | S1 |
| S3 | `server-engineer` | Migración §3, tuplas, `USER_SCOPED_TABLES`, `TRUNCATE`, configuración; M-1; **batería entera** | ADR |
| S4 | `server-engineer` | Puerta §4, CLI, G-*, A-1 | S2, S3 |
| S5 | `server-engineer` | Encolar §8, `listen_id` en `ListenOutcome`, E-* | S3 |
| T-a | `test-verifier` | Integración de S3 y S5 | S5 |
| S6 | `server-engineer` | Turno y aplicar §5, B-* | S2, S4, S5 |
| T-b | `test-verifier` | Dos workers, caída con `sending`, B-2 contra base real | S6 |
| S7 | `server-engineer` | Purga, V-1 | S6 |
| S8 | `server-engineer` | 9 ⇒ `auth_error`, revincular, R-* | S6 |
| S9 | `server-engineer` | Desvincular, D-1 | S5 |
| T-c | `test-verifier` | Integración de S8 y S9 | S9 |
| S10 | `server-engineer` | Now Playing, N-1 | S2, S4 |
| S11 | `server-engineer` | Cola de love §6, L-* | S4 |
| T-d | `test-verifier` | Integración de S11 | S11 |
| S12 | `server-engineer` | §2.1, §2.2, §2.3, C-* | S6, S9 |
| S13 | `server-engineer` | Evento §2.6, S-1 | S12 |
| C1 | `flutter-client-engineer` | Now Playing, CU-1 | contrato |
| C2 | `flutter-client-engineer` | Modelo y parser, ventajas y subtítulo, CU-2 | contrato |
| C3 | `flutter-client-engineer` | Línea y aviso, W-1 | C2 |
| C4 | `flutter-client-engineer` | Recently scrobbled, W-2 | C2 |
| C5 | `flutter-client-engineer` | Hoja, W-3 | C2 |
| C6 | `flutter-client-engineer` | Refresco, CU-3 | C3, C4 |
| R / A | `code-reviewer` / `security-auditor` | Diff entero, en paralelo, antes del paquete. Foco: `sk` en registros, transiciones a `pending`, fuga de lo privado, 0045. Re-cierre de lo posterior | todo |

S6, S7 y S8 reciben un *hook* `on_changed` (patrón `OnChanged` de M21) sin emitir nada; S13 lo conecta al evento de §2.6. Servidor en serie; cliente en serie y solapable con servidor (`model-policy.md`, regla 7). `test-verifier` no se solapa con servidor. Antes del paquete: reconstruir `api` y `worker`. Al cerrar: `improvements.md` con el interruptor (D-293.14) y `cb` (D-294.3).

## 12. Aceptación del owner

Red real sólo aquí. En **móvil y escritorio**, salvo donde se diga. Como cada escucha real queda en tu perfil para siempre, M14 se hace la última.

1. **Scrobble.** Vinculado, reproducir más de 30 s y la mitad: la pista aparece en tu perfil con la hora de inicio y en «Recently scrobbled», sin reiniciar. El subtítulo y las ventajas coinciden con §9.1.
2. **M13, nombres reales.** Con varias de tus pistas reales: comprueba que **título y artista** salen como en Melora y que Last.fm los reconoce. Fíjate en títulos con calificador («Remastered»). Se revisan aquí D-293.15 y D-294.2.
3. **Sin contar.** Saltar antes de tiempo, o una pista de menos de 30 s: nada en el perfil. Repetir una pista que cuenta: dos scrobbles (D-293.9).
4. **Sesión privada.** Activa: ni Now Playing ni scrobble. Activarla con el aviso ya enviado: el «escuchando ahora» no se retira (D-293.2).
5. **Now Playing.** Al empezar: «escuchando ahora» en tu perfil. Pausar y reanudar no reenvía. Saltos rápidos: el perfil puede quedarse con la anterior hasta la siguiente; se aceptó.
6. **Sin conexión.** Escuchar sin red; al volver, llegan en orden. Con una escucha anterior a vincular: no llega.
7. **Like.** Con Me gusta nuevo: corazón en tu perfil; quitarlo, se va. Quitar un Me gusta **anterior a vincular**: no cambia nada en Last.fm (D-294.1). En sesión privada, también se envía (D-293.12).
8. **Línea de estado (desviación).** Con el paquete se incluye cómo forzarla en local: `N scrobbles unconfirmed · Retry`, el aviso de que podría duplicar, y `Retry anyway`. Luego `N discarded`, sin botón de cerrar.
9. **Desvincular.** Con envíos pendientes: la hoja dice cuántos; se descartan. Sin pendientes: sin frase, texto de D-66.
10. **Revincular con la misma cuenta y con otra** (si tienes otra): la misma entrega lo pendiente; la otra no, y «Recently scrobbled» se vacía. Tu historial de Melora no cambia (D-295.2).
11. **Movimiento reducido** y lector de pantalla: anuncia y no anima.
12. **M14, siempre la última, porque obliga a revincular.** En `https://www.last.fm/settings/applications` revocar Melora. Reproducir más de 30 s. **Se apunta qué pasa** y se contrasta con los registros:
    - Tarjeta en `Last.fm access was revoked or expired` ⇒ el registro dirá `error_code` 9: **«9 ⇒ `auth_error`» pasa de inferencia a medido** y `[ADR §6]` no cambia.
    - Si dice 4, o `ok`, u otro: `[ADR §6, tabla M14]` dice qué cambia. Con `ok` u otro, hay que preguntarte qué hacer.
    - Luego `Reconnect`: lo pendiente se entrega (misma cuenta).

## 13. Asunciones y preguntas

**Asunciones:** las `[DM-n]` del §0, todas revisables, y cada `[a verificar]` de su pieza.

**Preguntas abiertas:** ninguna bloqueante.

**Defectos o huecos del ADR que esta spec cierra o señala:**
1. La regla de turno por fila más antigua de `[ADR §5]` no resiste una escucha sin conexión anterior que llegue durante una pausa. Cerrado con DM-5 y DM-4.
2. `[ADR §4]` no dice que `ListenOutcome` no lleva el id de la escucha (`models.py:75-78`). Cerrado con DM-20; toca `playback` de forma aditiva.
3. `[ADR §2]` no dice que `lastfm_instance_state` debe sembrarse ni su trato en el `TRUNCATE`. Cerrado en §3.
4. `[ADR §6]` sólo da dos resultados de la sonda del 13. Cerrado con DM-13.
5. `[ADR]` no dice si `account_changed` cuenta en «N descartados». Cerrado con D-296: no cuenta.
6. `[ADR §4]` da el `FOR SHARE`, pero `unlink` hoy no bloquea (`link_store.py:328-336`). Cerrado con DM-15.
