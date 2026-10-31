# M23a · Señales de personalización, readiness y presupuesto de Last.fm

Fecha: 2026-10-31. Estado: **para aprobación del owner**. Origen: D-13, D-14, D-303. Diseño base: ADR-0014 y ADR-0012, con las
enmiendas de ADR-0035 (Propuesta; esta spec presupone su aceptación). Datos reales: `docs/research/lastfm-official/mediciones-m23.md`,
que manda sobre la documentación. Forma de referencia: `m22-scrobbling.md`.

**Marcas.** `[MEDIDO Rn]` mediciones-m23 · `[OFICIAL]` páginas de Last.fm · `[OWNER D-n]` vinculante · `[A14 §n]`, `[A12 §n]`, `[A35 n]`
ADR-0014, ADR-0012, ADR-0035 · `[DM-n]` decisión propia de esta spec, revisable · `[A MEDIR]` sin medir, con comportamiento seguro por
defecto · `[SUPOSICIÓN]` presupuesto interno de Melora, no un límite de Last.fm · `[a verificar en X]` dato no leído al escribir: la
pieza X lo comprueba al empezar y, si contradice la spec, para y avisa.

## 0. Decisiones de esta spec

| Id | Decisión | Motivo |
|---|---|---|
| **DM-1** | `readiness` viaja en una clave `personalization`, siempre presente, dentro de `GET …/lastfm` | Una relectura sirve a Home y a la tarjeta, y `lastfm_status_response.dart:13-32` ignora claves extra y decide sólo por `state`. Mismo motivo que M22 DM-1 |
| **DM-2** | Motor `ready` sin mix se publica en M23a como `warming` con `reason_code = generation_not_available` | `initial_generation_pending` [A14 §4.3] afirmaría que hay una generación en cola, y en M23a no existe. **M23b lo retira** y pasa a `initial_generation_pending` |
| **DM-3** | `state = ready` **no puede salir** del servidor en M23a. La función que publica el estado lo exige con una prueba | `lastfm_controller.dart:534-562` enseña **los mixes maqueta** con `ready`. Si llegara, un dato falso parecería una función real |
| **DM-4** | Los comprobantes del owner son una orden de servidor con recuentos y desglose (§10), sin pantallas nuevas | D-303.10 fija «sólo el estado» y mismo texto para `insufficient` y `warming`, así que la interfaz no cambia. Pregunta P1 abierta |
| **DM-5** | Una lectura va por **GET sin firma ni `sk`**, tal como se midió, por un camino nuevo de `LastFmClient`. S0 mide además un POST sin firma `[A MEDIR]`: si funciona, se usa POST y desaparece el cambio de registros del §5.2 | `_call` hace POST firmado (`lastfm_client.py:280-289`) precisamente para que la URL no lleve la clave a los registros de httpx. GET es lo único medido, y reintroduce ese riesgo |
| **DM-6** | Las lecturas tienen su propia tabla de errores | `_error_from_code` manda todo lo que no es escritura a la tabla de auth (`lastfm_client.py:368-370`), que no conoce estos casos |
| **DM-7** | Un error, una respuesta malformada o un fallo de red **nunca** se guarda como vacío. Un vacío sobre datos previos sólo reemplaza a la segunda vez | Cubre el perfil privado `[A MEDIR]` y una caída que parezca «el usuario no tiene nada» |
| **DM-8** | Pesos de artista por `max(Last.fm, Melora)`, no por suma | Melora ya scrobblea: la misma escucha está en los dos lados y sumar la contaría doble. A14 §2 dice «sin duplicarse» pero no el cómo |
| **DM-9** | Las señales de Last.fm caben en una sola tabla `personalization_signal` con `kind` | Es el almacén 1 de A14 §3: un solo `DELETE` por usuario, un solo recuento de bytes |
| **DM-10** | `user.getTopTags` no se lee, `track.getSimilar` no se implementa y `mbid` no tiene columna | `[MEDIDO R6, R1, R3]`, [A35 1-3] |
| **DM-11** | Nuevo prerrequisito duro: al menos una fila de señal de Last.fm | D-14: lo local sólo enriquece. Sin esto, un perfil privado con muchos likes llegaría a `ready` sólo con datos locales |
| **DM-12** | Barrido inicial: hasta completar las 10 semillas, el usuario evalúa en cada turno en vez de cada 6 h | Con 5 llamadas cada 6 h, 20 llamadas tardarían un día en dar el primer estado real. Enmienda A14 §4.4 [A35 7] |
| **DM-13** | Equidad: turno de 5 llamadas al usuario servido hace más tiempo (`last_turn_at`), con `SKIP LOCKED` | Coste unitario y cuanto fijo: es DRR de pesos iguales, sin tabla de déficit. Persistente y sin cron |
| **DM-14** | Reparto 20/80 con cubetas **en el proceso del worker**. La tasa AIMD vive en `lastfm_instance_state`. `api` no reserva cubeta | `api` sólo hace auth y Now Playing, y ya tiene su intervalo. Una reserva en base por petición no se justifica con un solo worker [A35 6] |
| **DM-15** | Prioridad entre clases por umbral de fichas: P2 ≥ 1, P3 ≥ 2, P4 ≥ 3, P5 ≥ 4 | Bucles independientes, prioridad estricta y sin coordinador |
| **DM-16** | Interruptor en `GET/PUT /api/v1/me/personalization/settings`, tabla propia que **sobrevive a desvincular** | Es preferencia de Melora, no dato de Last.fm. El servidor no tiene preferencias por usuario hoy |
| **DM-17** | «Historial» significa sólo la tabla `listen`. Likes y artistas seguidos siguen contando con el interruptor apagado | Lectura literal de D-303.5. Pregunta P2 abierta |
| **DM-18** | Error 6 en `artist.*` con parámetros no vacíos es «artista desconocido»; en `user.*`, «usuario desconocido». Se decide por código y método, no por el texto | `[MEDIDO R5]`. El texto no está medido, y el significado oficial es «parámetros inválidos»: por eso se valida antes de llamar y se vigila el recuento (§6) |
| **DM-19** | `autocorrect=1` sólo en `artist.*`; la semilla del perfil no se reescribe y la caché guarda `@attr.artist` como nombre | Cierra A14 abierto 8 de la forma más simple. Su efecto real, `[A MEDIR]` en S0 |
| **DM-20** | Sólo página 1 de `getRecentTracks` (`limit=200`, desde hace 30 días), más su `total` | `temporal_recency` lee el `total`, y el objetivo son 20 eventos. M23b decide si `discovery` necesita más |
| **DM-21** | La prioridad por actividad [A14 §3.2.6] se aplaza a M23b | En una instancia doméstica no hay competencia que ordenar, y no se ha comprobado de dónde sacar la actividad |

## 1. Alcance

**Entra** `[OWNER D-303.1]`: lecturas de señales de Last.fm; proyección por usuario y caché compartida; `readiness` real hasta el cliente; `Use my history` en servidor; 20/80 y AIMD; loved **sólo como señal**; borrado al desvincular y al eliminar el usuario.

**No entra:**
- **Mixes visibles, tablas `mix`/`mix_item`, candidatos diferidos, resoluciones contra YouTube Music, tope `ytm_background_resolutions_per_hour`, retirada de `mock_mixes`, Home real, Quick picks:** M23b.
- **`personalization.invalidated`:** sin mixes no hay nada que invalidar; llega con M23b.
- **Guardar como playlist, Artist, Genre, Radio:** M23c. Las lecturas `artist.getTopTracks` y `tag.*` tampoco: se usan por primera vez en M23b/M23c.
- **M22b:** loved no se convierte en like, ni se resuelve contra el catálogo, ni crea `pending_resolution`.
- **Álbumes guardados y saltos:** A14 §2 los lista como señal local, pero `readiness` no los usa y los saltos no tienen tabla. Se reconsideran con el perfil de M23b.
- **Atribución nueva:** ningún dato de Last.fm llega a la interfaz.

**Invariantes:** generar señales no descarga ni resuelve nada; no hay llamadas a Last.fm en la carga de pantalla; ninguna señal de un usuario influye en otro.

## 2. Contratos

Rutas bajo sesión, errores en el `problem` existente.

### 2.1 `GET /api/v1/me/integrations/lastfm`: cambia, de forma aditiva

Discriminador sin cambios: `state`. Clave nueva **siempre presente en todos los estados**. Las respuestas de `POST /link`, `/link/confirm` y `/scrobbles/retry` también, porque salen de `state_body` `[a verificar en S12]`.

```json
"personalization": { "state": "warming", "reason_code": "generation_not_available", "evaluated_at": "2026-10-31T10:00:00Z" }
```

| Vínculo | Motor | `state` | `reason_code` |
|---|---|---|---|
| Sin vínculo, pendiente o instancia sin configurar | n/a | `insufficient` | `not_linked` |
| `linked` o `auth_error`, sin fila de readiness aún | n/a | `insufficient` | `insufficient_signals` |
| Ídem | `insufficient` | `insufficient` | `insufficient_signals` |
| Ídem | `warming` | `warming` | `warming` |
| Ídem | `ready` | `warming` | `generation_not_available` `[DM-2]` |

`evaluated_at` es `null` sin fila de readiness. **Nunca lleva dimensiones ni recuentos** `[OWNER D-303.10]`: el desglose es del administrador.

### 2.2 `GET` y `PUT /api/v1/me/personalization/settings`: nuevas

```json
{ "use_listening_history": true }
```

`PUT` con el mismo cuerpo devuelve lo guardado; un cuerpo sin el campo o con otro tipo da `422`. Sin fila, `true`, el valor del prototipo (`preferences_controller.dart:29`). Gana la última escritura. Funciona también sin Last.fm vinculado, y entonces no tiene efecto `[D-14]`. Si hay fila de readiness, el `PUT` pone `next_eval_at = now()`.

### 2.3 Tiempo real

`personalization.status_changed`, durable y por usuario [ADR-0009 §8], con `data: {"state", "reason_code"}`. Sólo se emite cuando cambia el par publicado. Camino como M22: `NOTIFY melora_personalization` con `{user_id, state, reason_code}`, un único emisor, tras confirmar, y `api` lo reenvía. El cliente relee `GET …/lastfm`; un evento perdido lo arregla la relectura al reconectar `[a verificar en S13]`.

### 2.4 Compatibilidad

La app instalada ignora la clave y sigue en `insufficient`. Una app nueva contra servidor viejo: ausente o desconocido da `insufficient`, sin lanzar. **API y worker se reconstruyen juntos antes de cualquier prueba.**

## 3. Qué se lee, cada cuánto y con qué clase

Todo sin sesión [A12 §6], con el `user` de `lastfm_link.lastfm_username`. `next_due_at` lleva *jitter* de hasta +10 %.

| Señal (`signal`) | Método y parámetros | Clase | Refresco [A14 §3.2] | Se guarda |
|---|---|---|---|---|
| `top_artists_1month`, `top_artists_overall` | `user.getTopArtists`, `limit=200` | P4 | 24 h, 7 d | nombre, clave, `playcount`, `rank` |
| `top_tracks_1month`, `top_tracks_overall` | `user.getTopTracks`, `limit=200` | P4 | 24 h, 7 d | ídem con título |
| `recent` | `user.getRecentTracks`, `from=ahora-30d`, `limit=200`, página 1 `[DM-20]` | P4 | 6 h | agregados y `total` |
| `loved_incremental` | `user.getLovedTracks`, `limit=200`, página 1 | P3 | 6 h | alta de nuevos |
| `loved_full` | Ídem, todas las páginas, una o más por turno | P5 | 7 d | conjunto completo, detecta quitados |
| Por artista, caché compartida | `artist.getSimilar`, `limit=20`, `autocorrect=1` | P4 | 30 d; vacío o desconocido, 7 d | `similar_key`, nombre, `match` |
| Por artista, caché compartida | `artist.getTopTags`, `autocorrect=1` | P4 | 30 d; vacío o desconocido, 7 d | 10 etiquetas con `count` `[MEDIDO R4]` |

**Notas:**
- **No se usan** `user.getTopTags` `[MEDIDO R6]`, `track.getSimilar` `[MEDIDO R1]`, ni el `mbid` de ningún método `[MEDIDO R1, R3, R6]`. La identidad es `(normalize_name(artista), normalize_title(título))` de `catalog/normalization.py`, con `NORMALIZER_VERSION`.
- **`top_tracks_*`** no entra en `readiness`: es material que M23b usará para saber qué se conoce. Se lee ya porque es señal de A14 §2; si hay que recortar M23a, es lo primero que cae, sin tocar la aceptación salvo el recuento de `show`.
- **`limit=200` aunque se midieran más** `[MEDIDO R6]`: el `_MAX_BODY_BYTES` de 1 MB (`lastfm_client.py:42`) y la documentación piden paginar. `from` no se midió; si S0 lo desmiente, se filtra en cliente.
- **Lista de semillas:** las 10 de mayor `playcount` en `top_artist`; el peso completo de §7.2 llega con el perfil de M23b (decisión en `docs/quality/m23a-review-audit.md`). En `insufficient` sólo se sondean ésas; en `warming` o `ready` hasta `seed_set_size` = 25 [A14 §4.3, §6.1]. Se piden sólo si faltan o vencieron en la caché.
- **Sin cabeceras de caché** `[MEDIDO R7]`: los plazos los decide Melora, dentro del tope de D-64.

**Coste** `[SUPOSICIÓN]`: 7 lecturas de usuario + 50 de semillas, unas 60 llamadas por usuario en frío, ~75 s a 0,8 req/s. Caliente: unas pocas al día más lo que venza del grafo.

## 4. Migración 0046

`down_revision = "0045_lastfm_scrobbling"`. ≤0045 no se edita. Valor literal en tuplas, con los nombres que se indican, para la prueba de arquitectura.

**`personalization_signal`** (almacén 1, privado `[A14 §3]`)

| Columna | Tipo |
|---|---|
| `user_id` | `uuid`, FK `app_user` `CASCADE` |
| `kind` | `text`, `_SIGNAL_KINDS = ("top_artist","top_track","loved","recent_artist","recent_track")` |
| `period` | `text` NOT NULL DEFAULT `''`, `_SIGNAL_PERIODS = ("","1month","overall")` |
| `artist_key` | `text` NOT NULL |
| `title_key` | `text` NOT NULL DEFAULT `''` |
| `artist_name` | `text` NOT NULL |
| `title` | `text` NULL |
| `playcount` | `integer` NULL, `>= 0` |
| `rank` | `integer` NULL |
| `event_at` | `timestamptz` NULL (`loved`: fecha de amado; `recent_*`: última escucha) |
| `seen_pass` | `bigint` NOT NULL DEFAULT 0 (barrido de `loved_full`) |
| `normalizer_version` | `integer` NOT NULL |

PK `(user_id, kind, period, artist_key, title_key)`. `CHECK`: `kind` y `period` en sus tuplas; `(kind IN ('top_artist','recent_artist')) = (title_key = '')`; `(kind IN ('top_artist','top_track')) = (period <> '')`. Nada de `mbid`, imágenes ni URL. **El nombre se guarda** porque la clave normalizada pierde caracteres y `artist.getSimilar` necesita el nombre; cuenta para D-64.

**`lastfm_signal_sync`** (por usuario): PK `(user_id, signal)`, FK `CASCADE`; `signal` en `_LASTFM_SIGNALS`; `next_due_at` NOT NULL; `last_success_at` NULL; `last_outcome` NULL en `_SIGNAL_OUTCOMES = ("ok","empty","unknown_user","unreadable","transient","malformed")`; `consecutive_failures integer DEFAULT 0`; `consecutive_empty integer DEFAULT 0`; `failing_since` NULL; `observed_total integer` NULL; `page_cursor integer` NULL; `current_pass bigint DEFAULT 0`.

**`personalization_readiness`** (almacén 3): PK `user_id`, FK `CASCADE`; `engine_state` y `published_state` en `_PERSONALIZATION_STATES = ("insufficient","warming","ready")`; `reason_code` en `_PERSONALIZATION_REASONS = ("not_linked","insufficient_signals","warming","generation_not_available","initial_generation_pending","ready")`; `coverage numeric`; `dimensions jsonb NOT NULL` (desglose [A14 §4.4]); `below_threshold_evals integer DEFAULT 0`; `initial_sweep_done_at` NULL; `last_turn_at` NULL; `next_eval_at` NOT NULL; `evaluated_at` NULL.

**`personalization_settings`:** PK `user_id`, FK `CASCADE`; `use_listening_history boolean NOT NULL DEFAULT true`; `updated_at`.

**Caché compartida, sin `user_id`** (almacén 2): `lastfm_artist_cache` PK `artist_key`; `artist_name`; `normalizer_version`; `similar_status`, `tags_status` NULL en `_ARTIST_CACHE_STATUSES = ("ok","empty","unknown")`; `similar_next_due_at`, `tags_next_due_at` NULL; `last_used_at`. `lastfm_similar_artist` PK `(artist_key, similar_key)`; `similar_name`; `match double precision`, `CHECK (match BETWEEN 0 AND 1)` `[MEDIDO R2]`. `lastfm_artist_tag` PK `(artist_key, tag_key)`; `tag_name`; `weight integer >= 0`. Las dos con FK a `lastfm_artist_cache` `CASCADE`.

**`lastfm_cache_usage`:** PK `category` en `_CACHE_CATEGORIES = ("loved","profile","graph","charts")`; `bytes bigint`; `measured_at`.

**`lastfm_instance_state`, columnas nuevas:** `rate_per_second double precision NOT NULL DEFAULT 1.0`, `CHECK (> 0)`; `success_streak integer NOT NULL DEFAULT 0`. El `downgrade` las suelta y deja la fila única.

**GRANT.**
- `api`: `SELECT, DELETE` en `personalization_signal` y `lastfm_signal_sync`; `SELECT, UPDATE, DELETE` en `personalization_readiness`; `SELECT, INSERT, UPDATE` en `personalization_settings`. Ninguno sobre la caché compartida: `api` no la lee.
- worker: `SELECT, INSERT, UPDATE, DELETE` en señales, sync, readiness y las cuatro compartidas; `SELECT` en settings.
- worker, `SELECT (lastfm_username)` en `lastfm_link`: tiene `lastfm_username_key`, en minúsculas (0045:67), y que `user` no distinga mayúsculas no está medido. También `status` y `status_changed_at` si aún no los tiene `[a verificar en S1]`.
- worker, `SELECT` en `listen`, `track_like`, `followed_artist`, `followed_external_artist`, `track`, `artist` `[a verificar en S1]` lo que falte, y sólo eso.
- El `downgrade` revoca lo de columnas y suelta las tablas.

**Puntos de contacto:** `S:data/user_scoped_tables.py` (las cuatro por `user_id`; comentario de que las compartidas no entran); `tests/integration/test_owner_bootstrap.py:111` (`TRUNCATE`: las cuatro de usuario); `S:identity/user_deletion.py:99` (nombrarlas; las borra el `CASCADE`). **Batería completa con `MELORA_DB_NAME=melora_ci` explícito.**

## 5. Presupuesto, reparto y lectura

### 5.1 Reparto 20/80 y AIMD `[DM-14, DM-15, A35 6]`

`LastFmPacer` en el worker, único para todos sus bucles, con una petición cada vez (`asyncio.Lock`). Sin espera: si no hay ficha, el bucle cede el turno y no ocupa nada.

| Cubeta | Se llena a | Capacidad | Quién gasta |
|---|---|---|---|
| Interactiva | `0,2 · r` | 2 | P0 y P1 del worker (sondeo de vinculación, love), y si se vacía usan la de fondo |
| Fondo | `0,8 · r` | 4 | P2 ≥ 1 ficha, P3 ≥ 2, P4 ≥ 3, P5 ≥ 4. **Nunca** la interactiva |

- **`r` se lee de `lastfm_instance_state`** con la lectura de puerta que ya se hace antes de cada llamada. Las cubetas arrancan vacías al reiniciar. Sustituye al intervalo de 1 s de M22 (`scrobble_sender.py:338`).
- **Cambio visible frente a M22:** con `r = 1`, el envío sostenido de scrobbles baja de 1 req/s a 0,8 req/s. Es el 20/80 pedido por D-67, no una regresión; un lote lleva 50.
- **AIMD** `[SUPOSICIÓN, config]`: arranque 1,0 req/s (el valor de M22); cada 300 éxitos consecutivos, +0,05, hasta 2,0; ante un 29 de **cualquier proceso**, `r = max(0,2, r·0,5)` y racha a 0, en la misma escritura del `GateStore`. Un éxito suma a `success_streak` en lote cada 20 llamadas, sólo desde el worker.
- **`api`** mantiene sus límites de M22, y sus 29 cuentan. Por eso el 20 % de `api` no se reserva, sino que queda de hueco: el fondo no pasa de `0,8 · r`. Un `api` muy activo puede superar su parte nominal: Now Playing admite 0,5 req/s frente a los 0,2 de `r = 1`. Se acepta, porque sigue por debajo de *several calls per second* (riesgo §13).
- **Disyuntor sin cambios** (M22 §4): abierto, no sale nada de P2-P5, y la sonda pasa sin ficha. Parada: nada.
- **Una sola puerta:** prueba de arquitectura de que las lecturas sólo se llaman desde el módulo de señales, a través del pacer.

**Equidad en P4/P5** `[DM-13]`: el turno es del usuario `linked` con trabajo vencido y `last_turn_at` más antiguo (`NULLS FIRST`, `FOR UPDATE SKIP LOCKED`), hasta `signal_calls_per_turn` = 5 llamadas. Se mantiene el reparto ~1/N y es *work-conserving*. P3 y P5 se atienden en el mismo turno, con sus umbrales. Sin ficha, el turno acaba y el `last_turn_at` se actualiza igual.

**Arranque** `[DM-13]`: al inicio de un turno se crean las filas de `lastfm_signal_sync` que falten (`ON CONFLICT DO NOTHING`). Un usuario **ya vinculado** (el owner) no necesita migración de datos, y el reparto por turnos evita la estampida.

### 5.2 Camino de lectura `[DM-5, DM-6]`

`LastFmClient.read(method, params)`: GET (o POST sin firma, según S0), `api_key`, `format=json`, sin `sk` ni `api_sig`; lectura 15 s y total 30 s; tope de 1 MB. El método entra en una lista cerrada de lecturas. Se comprueba `error` en el cuerpo **antes que el código HTTP** `[MEDIDO R5]`, como ya hace `_checked_body`. Parámetros vacíos no salen (DM-18). **Prueba obligatoria:** con un `caplog` a nivel DEBUG, ninguna traza contiene `api_key` ni usuario; con GET hace falta bajar el `logger` de `httpx` a `WARNING`, porque hoy nada lo configura. Los errores no llevan URL ni parámetros.

### 5.3 Forma de los parsers

Claves tolerantes con **fixtures de forma real**, de S0. `playcount`, `rank`, `total`, `match`, `count` y `uts` pueden venir como cadena decimal. Un solo resultado puede venir como objeto en vez de lista `[a verificar en S0]`. Se ignoran el `@attr.nowplaying` y las filas sin fecha en `recent`. `match` fuera de 0..1, o filas sin nombre: se descarta esa fila y se cuenta. Sin la lista esperada: `malformed`.

## 6. Errores y estados raros

Por respuesta, sobre `lastfm_signal_sync` o la caché. **Ninguno cambia `lastfm_link`, ni desvincula, ni da `auth_error`.**

| Respuesta | Resultado | Datos | Siguiente |
|---|---|---|---|
| Lista con filas | `ok` | Reemplaza; `consecutive_empty = 0` | Refresco normal |
| Vacía, 200, sin datos previos | `empty` | Nada | Refresco normal |
| Vacía, 200, con datos previos, primera vez | `empty` | **Conserva** `[DM-7]` | 24 h, `consecutive_empty = 1` |
| Vacía, otra vez | `empty` | Reemplaza | Normal |
| `user.*` con error 6 (HTTP 404 o 200) `[MEDIDO R5]` | `unknown_user` | Conserva; `failing_since` si no estaba | 24 h. Tras `relink_grace_period` = 7 d seguidos, se purgan señales y queda `insufficient_signals`. El vínculo sigue |
| `artist.*` con error 6 (HTTP 200) | caché `unknown` | Sin filas | 7 d |
| `artist.*` vacío, 200 | caché `empty` | Sin filas | 7 d. Sin filas, no cuenta en dimensiones |
| `artist.*` vacío o desconocido, con filas `ok` previas, primera vez (CF6) | caché `empty`/`unknown` | **Conserva** | 24 h; el segundo borra y deja 7 d. Readiness cuenta por filas (≥ 5 similares, ≥ 3 etiquetas), sin mirar el estado. Se pide con el nombre canónico de la caché |
| 17 `[A MEDIR]`, otros enteros, 4, 9, 13 | `unreadable` | Conserva | 24 h, registro con el código. Sin parada: una lectura sin firma no prueba nada de la firma |
| 29 | `transient` | Conserva | Disyuntor y AIMD (§5.1). No suma fallo a este usuario |
| 26, 10 | `transient` | Conserva | Parada de instancia, como M22 |
| 8, 11, 16, red, 5xx, no JSON, > 1 MB | `transient` o `malformed` | Conserva | `min(6 h, 60 s·2^(n-1))` con *jitter* |

**Perfil privado `[A MEDIR]`:** sin medir qué devuelve. Lo seguro por defecto es lo de arriba, salga como salga: si es error, `unreadable`; si es vacío, conserva y luego reemplaza. Nunca se reintenta con `sk`. Sin ninguna señal, DM-11 lo deja en `insufficient`, y la orden del §10 lo enseña.

**`user.getTopTags` vacío** nunca sirve para decir que un usuario existe `[MEDIDO R5]`: no se llama.

**Vigilancia del error 6:** un contador en memoria de errores 6 seguidos en `artist.*`; a 50, `logger.error` agregado sin nombres. Si fuera un fallo nuestro de parámetros, se vería ahí y no como un catálogo de desconocidos.

**Sin carrera con la desvinculación.** Todo trabajo captura `lastfm_username_key` al empezar. La escritura abre transacción, toma `lastfm_link` `FOR SHARE` y exige que el vínculo siga `linked` con esa clave. Si no, **descarta** la respuesta. Es la misma defensa que `scrobble_enqueue`, y serializa con el `FOR UPDATE` de `unlink`.

**`auth_error`** (M22): se detienen sus turnos. Conserva señales y `published_state`. A los `relink_grace_period` desde `status_changed_at` se purgan señales, sync y readiness [A14 §8.3]. Revincular la misma cuenta antes conserva todo.

## 7. Readiness

### 7.1 Definición

Seis dimensiones, pesos, objetivos y umbrales **de A14 §4.1, sin cambios**. Calculadas por una función pura, con histéresis de 5 puntos y dos evaluaciones seguidas para bajar, también por prerrequisito. **Prerrequisitos duros:** `expandability ≥ 0,30`; `distinct_seed_artists ≥ 5`; 4 de 6 dimensiones > 0; **y al menos una fila de señal de Last.fm** `[DM-11]`.

### 7.2 Entradas `[DM-8, SUPOSICIÓN]`

Local `listen` se ignora si `use_listening_history = false` `[OWNER D-303.5]`. Se calcula en memoria, sin copiarla.

```text
peso(a) = max(playcount overall, playcount 1month, escuchas Last.fm 30 d, listens locales)
          + nº de loved o likes de a (por clave, unidos)
          + 3 si a es seguido
```

| Dimensión | Cálculo |
|---|---|
| `artist_breadth` | Artistas con `peso ≥ 3`, seguidos, o con ≥ 1 loved o like |
| `affinity_depth` | Suma de los 5 pesos mayores |
| `explicit_preference` | `loved ∪ likes` por `(artist_key, title_key)` |
| `temporal_recency` | `max(total de recent, listens locales en 30 d)` |
| `expandability` | Fracción de las 10 semillas con ≥ 5 similares en caché. Sin sondear, vacía o desconocida: 0 |
| `tag_coverage` | Fracción de las 10 semillas con ≥ 3 etiquetas en caché. **Ya no usa `user.getTopTags`** |

### 7.3 Cuándo

`next_eval_at`: 6 h [A14 §4.4]. Inmediata en estos casos: primer turno tras vincular; cada turno **hasta `initial_sweep_done_at`** `[DM-12]` (cuando las 10 semillas estén sondeadas o no queden: se fija una vez); fin del primer `loved_full`; `PUT settings`; orden `evaluate` (§10). Cada evaluación actualiza `last_used_at` de las semillas. Publicar: §2.1, `[DM-2, DM-3]`. Si cambia el par, `NOTIFY`.

### 7.4 Qué implica la cuenta medida del owner `[MEDIDO R6]`

| Dimensión | Lo medido | Conclusión |
|---|---|---|
| `artist_breadth` (objetivo 15) | 21 artistas en `overall` | **`[A MEDIR]`**: cuántos tienen ≥ 3 escuchas o un loved |
| `affinity_depth` (25) | 487 escuchas | Muy probable al máximo |
| `explicit_preference` (10) | 61 loved | Al máximo |
| `temporal_recency` (20) | 16 pistas en `1month`, `total` de escuchas sin medir | **`[A MEDIR]`** |
| `expandability`, `tag_coverage` | R2 sano en artistas grandes | **`[A MEDIR]`**: depende de sus 10 semillas y de `artist.getTopTags` |

No se promete `ready`. **Si la cuenta se queda en `warming`, es un resultado correcto**, no un fallo: A14 lo prevé como calibración pendiente. La orden del §10 dice qué dimensión falta.

## 8. El interruptor `Use my history` `[OWNER D-303.5, DM-16, DM-17]`

- **Apagado:** el motor no lee `listen`. Sigue Last.fm y, según P2, los likes y los seguidos.
- **Efecto medible:** sólo en artistas o periodos en que Melora iba por delante de Last.fm. Como los scrobbles ya llegaron a Last.fm, **apagarlo no borra su rastro allí, y `readiness` puede no moverse**. No detiene el scrobbling (D-293.14).
- **No borra nada:** `listen` no es de esta función.
- **Cliente:** sale de `PreferencesController`, que vive en memoria, a un proveedor propio contra §2.2. Mientras carga, el control se ve atenuado sin parecer un fallo. Responde en ≤ 100 ms; si el `PUT` falla, vuelve atrás de forma visible con aviso (`.claude/rules/ui-feedback.md`; léase `docs/architecture/ui-feedback-guide.md` antes de tocar). Otra sesión ve el cambio al reabrir Ajustes.

## 9. Borrado y aislamiento

**Desvincular** (`link_store.unlink`, `link_store.py:476`) y **revincular otra cuenta** (`_discard_data_of_previous_account`): en la misma transacción, con el vínculo `FOR UPDATE`, `DELETE` de `personalization_signal`, `lastfm_signal_sync`, `personalization_readiness` del usuario. Después del *commit*, `personalization.status_changed {insufficient, not_linked}` y el `account.link_changed` existente. **Se conservan:** `personalization_settings`, la caché compartida, likes y demás [A12 §10.7-8]. El registro lleva sólo recuentos.

**Eliminar el usuario:** `CASCADE` en la transacción de borrado, también settings [D-24]. La caché compartida no se toca.

**Purga de instancia** [A12 §10, ToS 9.3]: `melora lastfm purge-data --yes`, nueva porque ésta es la primera copia de datos leídos. Borra las tablas de §4, salvo settings; y `lastfm_link`, pendientes, cola y outbox. Auditada, con recuentos. Las credenciales están en el entorno: la orden lo recuerda, no las toca.

**Tope D-64** `[A14 §3.1]`: cada hora, `lastfm_cache_usage` se rellena con `sum(pg_column_size(t))` por categoría (`kind = 'loved'`, el resto de señales, grafo). A 40 MB en total: se desaloja grafo por `last_used_at` antiguo. Por categoría sobre su cuota o a 50 MB: no se persiste nada nuevo de ella y se deja de pedir. Nunca baja `readiness` por sí solo, porque las semillas activas se tocan en cada evaluación.

**Aislamiento, con pruebas:**
1. Dos usuarios: las señales, el desglose y el estado de A no cambian al alterar los de B.
2. Las tablas compartidas no tienen `user_id` (prueba de arquitectura sobre la migración).
3. `GET` y `PUT` sólo con el usuario de la sesión. El `NOTIFY` llega sólo a sus conexiones.
4. Registros: sin nombres de artista, pista, etiqueta ni usuario de Last.fm.
5. `api` no puede leer la caché: no tiene `GRANT`.

## 10. Orden de comprobación `[DM-4]`

`melora personalization show --user <login>`, de sólo lectura, para quien ya administra el servidor. Sólo recuentos, nunca nombres:

```text
user: joel  link: linked  use_listening_history: true
engine: warming  published: warming / warming  coverage: 58.0  evaluated: 2026-10-31T10:02Z  initial_sweep: done
dimensions:  artist_breadth 14/15 ...  expandability 0.80/0.60 ...  prerequisites: ok
signals:     top_artist overall 21 · 1month 9 ...  loved 61  recent total 42
sync:        recent ok 3 min ago  loved_full ok ...  top_artists_overall unreadable (code 17)
seeds:       10 selected, 8 with >=5 similar, 7 with >=3 tags
```

`melora personalization evaluate --user <login>` pone `next_eval_at = now()`. Módulo y comandos `[a verificar en S15]`: junto a `melora lastfm clear-stop`.

## 11. Configuración (`platform/config.py`)

Todo presupuesto interno, **no límites de Last.fm**: arranque 1,0, fijado en la migración; `lastfm_rate_max` 2,0, `lastfm_rate_floor` 0,2, `lastfm_rate_increase` 0,05, `lastfm_rate_increase_after` 300, `lastfm_rate_decrease_factor` 0,5, `lastfm_interactive_share` 0,2, capacidades 2 y 4, `signal_calls_per_turn` 5, `signal_idle_seconds` 5, plazos de §3, `seed_probe_count` 10, `seed_set_size` 25, y los de readiness y `relink_grace_period` de A14 §12.

## 12. Piezas

**D-304:** S16 y S16i pasan a M23b. P1 y P2 del §15 se deciden con la opción A.

**S0 hecho, medido en `mediciones-m23.md` R8. Manda sobre el resto de esta spec:**
- **DM-5 se resuelve con POST:** POST sin firma ni `sk` funciona, así que las lecturas van por POST y **desaparece el cambio de registros del §5.2**.
- **DM-19 confirmado:** `autocorrect=1` en `artist.*` corrige; con 0, un nombre mal escrito da vacío sin error.
- **Parsers:** el artista anidado es `{url,name,mbid}` o `{mbid,#text}` según el método, `streamable` es cadena u objeto, los números llegan como cadena y `count` como entero. `artist.getTopTags` ignora `limit`. Sin objeto suelto en lo medido, pero el parser acepta los dos.
- **Perfil privado:** sigue `[A MEDIR]`, con el comportamiento seguro de DM-7.

Una por encargo. `server-engineer` implementa con pruebas unitarias; `test-verifier` escribe la integración después. Unitarias = `tests/unit tests/architecture`. Toda mutación se revierte antes de informar, y la prueba se entrega con su rojo pegado.

| Id | Pieza | Quién | Depende de |
|---|---|---|---|
| **S0** | Guion para el owner, sólo lecturas, que guarda **forma sin valores** de cada método real; `from`, `autocorrect`, objeto suelto; **POST sin firma en lecturas**; y qué devuelve con el perfil privado, si él lo activa un momento | server-engineer + owner | — |
| **S1** | Migración 0046, tuplas, registros, `TRUNCATE`; batería completa | server-engineer | — |
| **S2** | `LastFmClient.read`, mapa de errores de lectura, sin secretos en registros | server-engineer | S0 |
| **S3** | Parsers puros con *fixtures* de S0 | server-engineer | S0, S2 |
| **S4** | `LastFmPacer`: cubetas, umbrales, AIMD | server-engineer | S1 |
| **S5** | Pasar scrobbles, love y sondeo por el pacer; los 29 de `api` bajan `r` | server-engineer | S4 |
| **S5i** | Integración: P2 vence a P4, 29 reduce y se recupera, disyuntor | test-verifier | S5 |
| **S6** | `SignalStore`: reemplazo, vacío doble, barrido de loved, guardia `FOR SHARE` | server-engineer | S1, S3 |
| **S6i** | Integración: carrera con `unlink`, descarte, vacío, `seen_pass` | test-verifier | S6 |
| **S7** | Bucle de turnos: selección justa, plazos, filas que faltan, errores del §6 | server-engineer | S4, S6 |
| **S7i** | Integración: dos usuarios se alternan, usuario ya vinculado arranca, error 6 | test-verifier | S7 |
| **S8** | Grafo compartido: semillas, similares, etiquetas, plazos | server-engineer | S7 |
| **S8i** | Integración: sin `user_id`, desconocido y vacío no se repiten | test-verifier | S8 |
| **S9** | Función pura de readiness, con tabla de casos | server-engineer | — |
| **S10** | Evaluador: entradas, interruptor, histéresis, barrido inicial, publicar, `NOTIFY` | server-engineer | S8, S9 |
| **S10i** | Integración: cruces, `max` sin doble cuenta, DM-11, **nunca `ready`** | test-verifier | S10 |
| **S11** | Rutas `settings` | server-engineer | S1 |
| **S12** | Clave `personalization` en `state_body` | server-engineer | S10 |
| **S13** | Reenvío SSE de `personalization.status_changed` | server-engineer | S10 |
| **S11i** | Integración de S11-S13, aislamiento por usuario | test-verifier | S13 |
| **S14** | Borrado: unlink, otra cuenta, gracia de `auth_error` y `unknown_user` | server-engineer | S6 |
| **S14i** | Integración: se borra lo personal, sobrevive lo compartido y settings; eliminar usuario | test-verifier | S14 |
| **S15** | Órdenes `show` y `evaluate` | server-engineer | S10 |
| **C1** | Parser: `personalization` a `readiness`, sin `:24-25` fijo; evento nuevo. Prueba de que con `warming` no aparece ningún mix. `forcedReadiness` (`ui_flags_controller.dart:30`) forzado a `ready` enseñaría la maqueta: comprobar que no esté activo fuera de pruebas `[a verificar en C1]` | flutter-client-engineer | S12, S13 |
| **C2** | `Use my history` contra servidor | flutter-client-engineer | S11 |
| **S16** | Contabilidad D-64, LRU, `purge-data` | server-engineer | S8 |
| **S16i** | Integración de S16 | test-verifier | S16 |
| **R** | Revisión y auditoría sobre el diff completo, con re-cierre tras arreglos | code-reviewer, security-auditor | todo |
| **O** | Reconstruir `api` y `worker`, paquete de prueba | orquestador | R |

**Orden:** S0 → S1 → S2 → S3 → S4 → S5 → S6 → S7 → S8 → S9 → S10; luego S11-S15; C1 y C2 pueden solaparse con servidor; S16 al final. S1 y S9 pueden ir sin S0. **S16** no toca la aceptación del owner y una cuenta de 21 artistas no la ejercita: puede pasar a M23b si M23a se alarga, a costa de que hasta entonces las copias de Last.fm no se midan contra D-64, y ADR-0012 §10 siga sin su orden de purga.

## 13. Riesgos

- **Sin mixes, el owner no ve casi nada en la app.** Es lo acordado (D-303.1), y por eso existe §10. Ver P1.
- **Calibración a ciegas:** umbrales, pesos y plazos son hipótesis [A14 §12]. Una cuenta de 21 artistas pone a prueba A14; D-303 pide medir, no forzar.
- **`api` sin reserva propia:** con muchos usuarios a la vez, el 20/80 es aproximado. Revisar si aparece un 29 pese a todo, o si hay más de un worker: entonces, cubetas en base.
- **Corte de `track.getSimilar`:** ya no afecta. Una degradación de `artist.getSimilar` sí: `expandability` caería a 0 y todos quedarían en `insufficient`. Sin relleno, es honesto, y A14 ya lo describe.
- **`mbid` fuera:** dos artistas homónimos comparten clave. Se acepta como en A14 §2.
- **`bad guy`** es de 2019 y da vacío en `track.getSimilar` `[MEDIDO R1]`: no hay corte fiable, otra razón para no usarlo.
- **ToS 2.3, 4.1:** dudas de lectura ya anotadas en `m23-lastfm-reads.md` §3, no cambian en M23a.

## 14. Aceptación

**Lo que comprueba el owner.** Con `api` y `worker` reconstruidos. Comandos en PowerShell; el servicio de `docker compose`, `[a verificar en O]`.

| # | Qué hace | Qué debe ver |
|---|---|---|
| A1 | Con su cuenta vinculada, sin tocar nada, espera 10 min y ejecuta `show` | `signals` cuadra a ojo con su perfil: unos 21 artistas en `overall` y 61 loved, más lo que haya escuchado después de la medición. `sync` en `ok`. `dimensions` con números. `engine` en `insufficient`, `warming` o `ready`; **`published` nunca `ready`** |
| A2 | Abre Home | **Ningún mix**, ni maqueta ni real. La tarjeta «Personalization warming up» sigue como hoy, con el mismo texto en `insufficient` y `warming` `[OWNER D-303.10]`. Con `auth_error` sale «Personalise your Home», anterior a M23a. Scrobbling y Me gusta siguen funcionando |
| A3 | Ajustes → Privacy: apaga `Use my history for recommendations`. Cierra y vuelve a abrir la app, o reinstálala, o entra en otro dispositivo | Sigue apagado. `show` dice `false` |
| A4 | Con la red cortada, pulsa el interruptor | El control vuelve atrás de forma visible, con aviso |
| A5 | Desvincula Last.fm | Home pasa a «Personalise your Home» sin reiniciar. `show`: `not_linked`, señales a 0 |
| A6 | Vuelve a vincular la misma cuenta | Vuelve la tarjeta. En 10 min, `show` recupera las señales. Su interruptor sigue como lo dejó |
| A7 | Ejecuta `evaluate` | `evaluated` cambia al poco, sin más llamadas si nada venció |

**Lo que mide el orquestador y le entrega en el paquete:**
- Batería completa en verde: `tests/unit`, `tests/architecture`, integración con `melora_ci`, `flutter test` y `analyze`.
- Ninguna ruta de pantalla llama a Last.fm: prueba de arquitectura.
- 29 simulado: `r` baja a la mitad, se abre el disyuntor, scrobbles sin perder.
- Aislamiento de §9 en verde.
- Respuesta real de una cuenta con cero señales y de un usuario desconocido.
- Revisión y auditoría cerradas sobre el diff que se entrega.

## 15. Preguntas para el owner

**P1. ¿Bastan la orden de servidor y el informe para aprobar M23a?** `[DM-4]`
- **A (recomendada):** sí. Sin pantallas nuevas, porque D-303.10 pidió sólo el estado, y Spotify tampoco enseña nada así. A cambio, M23a se aprueba mirando sobre todo una salida de consola.
- **B:** además, una línea en la tarjeta de Last.fm: «Signals updated 3 min ago». Lo ve en la app, y la pieza es pequeña; es una desviación del prototipo y sigue sin decir nada de mixes.
- **C:** además, el desglose completo en la pantalla de Last.fm (A14, abierto 4). Más transparente, pero empuja a scrobblear por desbloquear algo.

**P2. Con `Use my history` apagado, ¿dejan de contar también los likes y los seguidos?** `[DM-17]`
- **A (recomendada):** no, sólo `listen`. Es la palabra de D-303.5, y un like es una preferencia dicha, no historial.
- **B:** sí, todo lo de Melora. Es más simple de explicar: «sólo Last.fm». Pero el texto del interruptor dice *history*, y dejaría de significar lo que dice.

**P3. ¿Activa un momento la privacidad de su perfil de Last.fm para S0?** Es lo único que convierte el `[A MEDIR]` del perfil privado en dato.
- **A (recomendada):** sí, unos minutos, y la vuelve a quitar. El guion sólo lee.
- **B:** no. Se queda el comportamiento seguro por defecto del §6, sin confirmar.
