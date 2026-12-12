# ADR-0038: Mixes con semilla, radio bajo demanda y «Save as playlist» (M23c)

- Status: Accepted (D-323, 2026-11-05). Q-3: la radio se titula siempre «<Artista> Radio».
- Date: 2026-11-05
- Enmienda: ADR-0014 §7.3/§11 (solape entre mixes; idempotencia del guardado), ADR-0011 §4b (mecanismo de
  `Idempotency-Key` para este caso), ADR-0036 punto 12 (etiquetas como material), `m23b-generation.md` §3.2 y §6 (clave de
  `mix`). Lo que no se menciona sigue vigente.
- Enmendado el 2026-12-12 (D-462/D-463/D-464): duración de la resolución y radio sin Last.fm vinculado; ver final.
- Origen: D-322, `docs/specifications/m23c-mixes.md` (detalle, números y piezas), `docs/discovery/m23c-inventory.md`,
  `docs/discovery/m23c-spotify-research.md`.

## Context

D-322 pide Artist mix (hasta 6), Genre mix (hasta 6, sólo géneros), Radio de dos formas (sugerida en Home y «Go to radio»
desde pista, artista y álbum), Home con una fila por familia y «Save as playlist» que crea copia en cada pulsación pero no en
los reintentos, con nombre «<título> · <fecha>» y nota «Saved from <mix>».

El modelo de M23b no lo admite: `mix` tiene `UNIQUE (user_id, kind, slot)` con `slot = 0` fuera de Daily (0047:119-123), no
guarda semilla ni título, y sólo el worker escribe mixes. La regla de «como mucho 1 pista común entre dos mixes» (m23b §3.2)
deja sin material a un Artist mix. No hay ruta de guardado, y la tabla genérica de `Idempotency-Key` de ADR-0011 §4b nunca se
construyó (aplazada en ADR-0023 §4; ninguna migración la crea). La procedencia de 0042 (`origin_*`) está atada a Spotify.

## Decision

### 1. La identidad de un mix con semilla es su semilla

`mix` gana `title`, `seed_kind`, `seed_key`, `seed_name`, `origin` (`system` | `on_demand`), `entry_kind`, `entry_ref`,
`last_requested_at` y `display_order` (migración 0051; 0047 no se edita). `UNIQUE (user_id, kind, slot)` se sustituye por dos
únicos parciales: por `slot` cuando `seed_key IS NULL` (Daily, Discovery, Deep Cuts, sin cambio de comportamiento) y por
`(user_id, kind, origin, seed_key)` cuando no. `slot` queda en 0 para los tipos nuevos y el orden de pintado va en
`display_order`, no único.

**Por qué:** «AC/DC Mix» debe ser el mismo mix (mismo id, misma página abierta, mismo «Download all») mientras AC/DC sea
semilla; en Daily, en cambio, el slot es sólo el orden de hoy (m23b §3.3). Un único sobre la semilla además garantiza en la
base que un artista no se repite como semilla de dos Artist mix (D-322.2). `title` lo escribe el servidor para **todos** los
tipos, para que haya una sola fuente de títulos.

**Descartado:** varios slots por tipo (`slot 1..6` para Artist/Genre). La identidad cambiaría cuando cambia el orden de los
artistas, y «AC/DC Mix» podría pasar a ser «Metallica Mix» con el mismo id.

### 2. Solape por familias y etiquetas como material

- La regla de «como mucho 1 pista común» vale **dentro de cada familia** (Daily+Discovery+Deep Cuts, Artist, Genre, Radio
  sugerida). Entre familias, como mucho `cross_family_max_shared` (5). La radio bajo demanda no tiene regla. La deduplicación
  por `track_key` antes de resolver sigue siendo global a la tanda (ADR-0014:177): no cuesta resoluciones de más.
- `tag.getTopTracks` deja de ser sólo relleno: es material normal del Genre mix (ADR-0036 punto 12 lo dejaba aparte). La
  selección de etiquetas usa el normalizador existente, una tabla de alias, exclusión por categorías y una lista permitida
  de cabezas de género, en un módulo puro y versionado. Es solución propia: Spotify parece usar una taxonomía cerrada.

### 3. Radio bajo demanda: persistida, compuesta por el worker

«Go to radio» es `POST /me/radios`, que **inserta o reutiliza** una fila `mix` (`kind = radio`, `origin = on_demand`) y
marca demanda; el worker la compone con prioridad dentro de la clase `mix` del tope de YouTube Music (ADR-0037 §4), sin
cubo propio. Publica a 5 pistas, empieza por lo ya materializado en catálogo y sigue llenando hasta 50. Converge por el único
de la semilla (ADR-0011 §4a): sin `Idempotency-Key`. Tope de radios por usuario con desalojo por `last_requested_at`.

La semilla es **siempre un artista**: desde pista o álbum se toma su artista (ADR-0035 punto 1 descartó `track.getSimilar`).
La pista de entrada abre la radio y da el título. Melora se aparta aquí de Spotify, que siembra por canción.

**Por qué persistida:** reutiliza el detalle de mix, `MixScreen`, «Download all», el guardado, la purga D-66 y la
invalidación en tiempo real, y el `api` no puede componer (no tiene acceso a la caché compartida ni al generador, m23b §6).

**Consecuencia aceptada, pendiente del owner (spec Q-2):** no es instantánea. Con una semilla fría tarda minutos en tener 5
pistas, porque toda resolución pasa por la cubeta de fondo y exige duración de Last.fm (DM-62). (enmendado 2026-12-12, ver final)

**Permiso nuevo:** el `api` gana `INSERT` en `mix` y `UPDATE` por columnas en `mix` (`last_requested_at`, `entry_kind`,
`entry_ref`, `title`) y en `mix_generation_state` (`demand`, `not_before`). Hasta ahora sólo el worker escribía mixes.

**Descartado:** radio efímera calculada en la petición (necesitaría generador y caché en el `api`, y no podría guardarse ni
descargarse con el mismo motor); cubo propio en el tope (lo decide el owner en Q-2).

### 4. «Save as playlist»: una ruta, idempotencia guardada en la playlist

`POST /me/mixes/{id}/save` con `Idempotency-Key` obligatoria y cuerpo `{generation, local_date}`. Una transacción crea la
playlist y copia los ítems de **esa** generación. La clave se guarda en la propia `playlist` (`save_request_key`, con
`save_request_mix_id` y `save_request_generation`), con `UNIQUE (user_id, save_request_key)` parcial. Misma clave y mismo
mix y generación → `200` con la misma playlist; misma clave con otro contenido → `409 conflict.idempotency_key_reused`.

**Por qué no N llamadas del cliente:** 51 escrituras para 50 ítems, sin atomicidad, contra un límite de 120/min.

**Por qué no la tabla genérica de ADR-0011 §4b:** no existe y construirla (con su retención) para un único endpoint es más
de lo que el requisito necesita. Guardar la clave en la entidad creada da la misma garantía (los reintentos convergen,
también en paralelo, por el único) sin TTL ni tabla. **Desviación de ADR-0011 §4b**, acotada a esta ruta: se mantienen la
cabecera, la semántica y el `409`; cambia dónde se guarda la clave y que no caduca a las 24 h. Si llega una segunda creación
que necesite clave, se reconsidera la tabla.

**Enmienda de ADR-0014 §11** (D-322.5): «no puede producir dos playlists» pasa a valer para los reintentos; cada pulsación
intencionada, con su propia clave, crea otra copia.

### 5. Procedencia en columnas propias

`playlist` gana `saved_from_mix_kind` y `saved_from_mix_title` (instantánea, sin FK a `mix`), todo o nada con las columnas
de idempotencia, y excluyentes con `origin_provider`. En el cable va como `saved_from_mix`, una clave nueva y separada de
`origin`. No se reutiliza `origin_*` de 0042 porque sus CHECK exigen un id externo y `spotify`, y el cliente deriva de ahí
una URL. Cubre el `created_from_mix_kind` de ADR-0014:440. La copia no se purga al desvincular Last.fm (ADR-0014:406), aunque
su título pueda llevar un nombre salido de las señales: pendiente de confirmación por la auditoría.

### 6. Cable aditivo

`MixSummary` gana `title`, `seed`, `origin` e `is_filling`, siempre presentes; el detalle gana `generation`;
`GET /me/mixes` lista sólo `origin = system`. Los clientes instalados eligen el tipo sólo por `kind` y descartan los
desconocidos (`mixes_repository.dart:24-29`), así que no ven lo nuevo y no se rompen. El cliente nuevo tampoco puede decidir
el tipo por presencia de clave.

## Consequences

- Migración 0051 con tuplas literales redefinidas (`_MIX_KINDS` con seis valores) y batería completa.
- `batch_plan` y el publicador pasan a trabajar por identidad (slot o semilla); un mix con semilla salida se borra al vencer,
  no al momento.
- Primer llenado de los tipos nuevos: ~3 h con los valores por defecto (3/3/1) y ~6 h con el máximo, sobre la cubeta
  común. Por eso el valor por defecto es 3 (D-322 fija el máximo, no el inicial: spec Q-1).
- El `api` escribe en `mix` por primera vez: superficie nueva para la auditoría.
- Revisar con la auditoría: privacidad de `saved_from_mix_title` tras D-66 y el permiso nuevo del `api`.

## Alternatives considered

Las descartadas de cada punto están en su sección. Además: hub *Made For You* con «Show all» (Spotify), descartado porque D-322.4
pide filas en Home y el máximo de 6 por fila cabe sin él.

## Enmienda 2026-12-12 (D-462/D-463/D-464)

Contexto y decisiones en ADR-0002 E.11-E.12; diseño en `docs/plans/listenbrainz-graph-provider.md` §1.2, §1.6 y §1.9.

- **§3, duración (DM-62):** la resolución ya no exige duración **de Last.fm**. Usa la del proveedor que aportó el
  candidato y, si falta, la de otro proveedor **legible**. Last.fm sin Pro no es legible, así que sus duraciones guardadas
  no cuentan mientras falte Pro. En ListenBrainz la duración sale de `top-recordings` y de `metadata/recording`, y si falta,
  de MusicBrainz `recording/<mbid>`. `NULL` sigue siendo «el proveedor no la tiene» y sin fila, «sin consultar». Motivo:
  con la instancia en «Pro requerido», exigir la duración de Last.fm dejaba sin resolver todo candidato.
- **§3, radio sin Last.fm vinculado (D-463, ADR-0002 E.8):** `POST /me/radios` y la radio sugerida dejan de exigir
  `lastfm_link = linked`; la guarda de concurrencia de la publicación pasa a `app_user FOR SHARE`.
- **§3, «la purga D-66»:** desvincular Last.fm ya no borra mixes ni radios. La purga de instancia de Last.fm los sigue
  borrando y se regeneran con lo que funcione. §5 no cambia: la copia guardada no se purga.
