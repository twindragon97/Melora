# M23c · Artist, Genre y Radio mixes, «Go to radio» y «Save as playlist»

Fecha: 2026-11-05. Diseño del `system-architect`, sin código. Decisiones de arquitectura en **ADR-0038**. Estado:
**aprobada (D-323)**. Las respuestas a Q-1..Q-4 de §10 están en D-323 y prevalecen sobre el texto de las preguntas.

Entrada vinculante: **D-322** (OQ:4702-4718). Inventario: `docs/discovery/m23c-inventory.md` (`INV`). Precedentes:
`docs/discovery/m23c-spotify-research.md` (`SPR`). Extiende `docs/specifications/m23b-generation.md` (`G`), ADR-0014
(`A14`), ADR-0035/0036 (`A35`/`A36`) y ADR-0037 (`A37`). Prefijos `S:` = `MeloraServer/src/melora/`, `C:` = `MeloraClient/lib/`.

Marcas: `[OWNER D-322.n]` decisión del owner · `[SPR]` precedente investigado · `[PROPIO]` solución de Melora sin precedente,
dicha como propia · `[SUPOSICIÓN]` número inicial configurable, a medir · `[A MEDIR]` lo mide la pieza S0 · `[A VERIFICAR]`
lo comprueba la pieza que lo toque, sin re-derivarlo aquí.

---

## 0. Resumen de decisiones

| # | Decisión | Fuente |
|---|---|---|
| 1 | Tres tipos nuevos: `artist`, `genre`, `radio`. La **identidad** de un mix con semilla es `(user_id, kind, origin, seed_key)`, no el `slot` | ADR-0038 §1 |
| 2 | Título y semilla viven en la fila `mix` (`title`, `seed_kind`, `seed_key`, `seed_name`); `title` se escribe también para los tres tipos antiguos | ADR-0038 §1 |
| 3 | Radio con dos orígenes en la misma tabla: `system` (sugerida, Home) y `on_demand` («Go to radio»), persistida, no efímera | `[OWNER D-322.1]`, ADR-0038 §3 |
| 4 | «Save as playlist» es **una ruta de servidor** atómica, idempotente por `Idempotency-Key` guardada **en la propia playlist** (sin tabla genérica) | `[OWNER D-322.5]`, ADR-0038 §4 |
| 5 | Procedencia en columnas propias de `playlist` (`saved_from_mix_kind`, `saved_from_mix_title`), no en `origin` de 0042 | `[OWNER D-322.7]`, ADR-0038 §5 |
| 6 | Cable aditivo: `title`, `seed`, `origin`, `is_filling` en `MixSummary`; `generation` en el detalle; `saved_from_mix` en playlist | §5 |
| 7 | La regla «como mucho 1 pista común entre dos mixes» (G §3.2) pasa a valer **dentro de cada familia**; entre familias, tope propio | ADR-0038 §2 |
| 8 | Géneros: normalización existente + alias + exclusión por categorías + lista permitida de cabezas, y deduplicación por solape | `[OWNER D-322.3]`, §4.3 |
| 9 | Home: una fila por familia, orden fijo, filas vacías ocultas | `[OWNER D-322.4]`, §7 |
| 10 | Topes: máximo 6 por tipo `[OWNER D-322.2/3]`; **valor por defecto 3** para Artist y Genre, por presupuesto (§8). D-322 fija el máximo y que sea configurable, no el valor inicial: pregunta Q-1 | §8, §10 |

---

## 1. Alcance

**Entra:** estrategias `artist`, `genre`, `radio` (sugerida) en el generador de M23b; radio bajo demanda desde los menús de
pista, artista y álbum; «Save as playlist» en la cabecera de cualquier mix; Home con filas por familia en móvil y escritorio;
migración 0051.

**No entra:** radio por pista con `track.getSimilar` (descartado por A35.1); Autoplay al terminar (INV #26); «No me gusta» en
un mix (INV #27); Decade/Mood mixes (Spotify los tiene como tipos aparte `[SPR Q3]`: las etiquetas de década y ánimo se
descartan, no se convierten en mix); radio desde páginas **externas** sin entidad de catálogo (§7, Q-4); «Show all» o hub
*Made For You* (con un máximo de 6 por fila no hace falta, §7).

---

## 2. Modelo de datos: migración `0051_m23c_mixes`

`down_revision = "0050_loved_purge_function"`. Las comitidas (0047…0050) no se tocan. Tuplas literales con el nombre que
busca la prueba de arquitectura (`_MIX_KINDS` se **redefine** en 0051 con los seis valores). **Batería completa** con
`MELORA_DB_NAME=melora_ci` explícito (regla `server.md`).

### 2.1 `mix`: tipos, semilla, título, origen

```text
_MIX_KINDS         = ("daily", "discovery", "deep_cuts", "artist", "genre", "radio")
_MIX_SEED_KINDS    = ("artist", "tag")
_MIX_ORIGINS       = ("system", "on_demand")
_RADIO_ENTRY_KINDS = ("track", "album", "artist")
```

Columnas nuevas:

| Columna | Tipo | Regla |
|---|---|---|
| `title` | `text` NULL | Título visible, escrito por el servidor al publicar. NULL sólo en filas anteriores a 0051 hasta su siguiente publicación (§5.3 cubre el NULL). `char_length` 1..200 |
| `seed_kind` | `text` NULL | En `_MIX_SEED_KINDS`. `artist` en `artist`/`radio`; `tag` en `genre`; NULL en los tres antiguos |
| `seed_key` | `text` NULL | Clave normalizada: `artist_key` o `tag_key` con el normalizador existente (`normalize_name`, el de `lastfm_tag_cache.tag_key`) |
| `seed_name` | `text` NULL | Nombre para mostrar («AC/DC», «Power Metal»). Dato privado del usuario (almacén 4) |
| `origin` | `text NOT NULL DEFAULT 'system'` | En `_MIX_ORIGINS`. `on_demand` sólo en `radio` |
| `entry_kind` | `text` NULL | En `_RADIO_ENTRY_KINDS`; sólo `radio` + `on_demand`. Desde dónde se pidió |
| `entry_ref` | `uuid` NULL | `track_id`/`album_id`/`artist_id` del catálogo; **sin FK** (si se borra la entidad, la radio sigue con su semilla de artista) |
| `last_requested_at` | `timestamptz` NULL | Sólo `on_demand`: última vez que se pidió; ordena el desalojo (§4.5) |
| `display_order` | `smallint NOT NULL DEFAULT 0` | Orden de pintado dentro de la familia, reescrito al publicar la tanda. **No es único** |

Restricciones (sustituyen `uq_mix_user_kind_slot`; `ck_mix_kind` se recrea con la tupla nueva):

```text
ck_mix_kind                 kind IN _MIX_KINDS
ck_mix_seed_matches_kind    (kind IN ('daily','discovery','deep_cuts') AND seed_kind IS NULL AND seed_key IS NULL AND seed_name IS NULL)
                         OR (kind IN ('artist','radio') AND seed_kind = 'artist' AND seed_key IS NOT NULL AND seed_name IS NOT NULL)
                         OR (kind = 'genre' AND seed_kind = 'tag' AND seed_key IS NOT NULL AND seed_name IS NOT NULL)
ck_mix_slot_matches_kind    (kind = 'daily' AND slot BETWEEN 1 AND 6) OR (kind <> 'daily' AND slot = 0)     -- igual que 0047
ck_mix_origin               origin IN _MIX_ORIGINS AND (origin = 'system' OR kind = 'radio')
ck_mix_on_demand_fields     (origin = 'on_demand') = (entry_kind IS NOT NULL)
                            AND (origin = 'on_demand') = (last_requested_at IS NOT NULL)
                            AND (entry_kind IS NULL OR entry_kind IN _RADIO_ENTRY_KINDS)
uq_mix_user_kind_slot_unseeded   UNIQUE (user_id, kind, slot)               WHERE seed_key IS NULL      -- parcial
uq_mix_user_kind_seed            UNIQUE (user_id, kind, origin, seed_key)   WHERE seed_key IS NOT NULL  -- parcial
```

**Por qué la semilla es la identidad** (ADR-0038 §1): en Daily el `slot` es «el orden de hoy, no una identidad» (G §3.3),
pero «AC/DC Mix» tiene que seguir siendo el mismo mix (mismo id) mientras AC/DC siga entre las semillas: en Spotify cada
Artist Mix es «de un artista concreto» `[SPR Q2, O]`. El `origin` entra en el único porque una radio sugerida de AC/DC y una
pedida de AC/DC son dos filas distintas: la pedida sobrevive a que el sistema cambie de sugerencia.

**Un artista no se repite como semilla** `[OWNER D-322.2]`: lo garantiza `uq_mix_user_kind_seed` dentro de `artist`. Entre
`artist` y la radio sugerida la exclusión es de la estrategia (§4.1), no de la base.

`downgrade`: borra las filas con `kind` nuevo, quita columnas y recrea las restricciones de 0047 tal cual.

### 2.2 `playlist`: procedencia e idempotencia del guardado

```text
saved_from_mix_kind        text NULL      en _MIX_KINDS
saved_from_mix_title       text NULL      instantánea del título del mix, 1..200
save_request_key           uuid NULL      la Idempotency-Key del guardado
save_request_mix_id        uuid NULL      id del mix guardado, SIN FK (sólo para comparar reintentos)
save_request_generation    integer NULL   generación copiada
ck_playlist_saved_from_all_or_none    los cinco NULL o los cinco NOT NULL
ck_playlist_saved_from_not_imported   saved_from_mix_kind IS NULL OR origin_provider IS NULL
uq_playlist_user_save_request         UNIQUE (user_id, save_request_key) WHERE save_request_key IS NOT NULL   -- parcial, incluye borradas
```

**Sin FK a `mix`**: el id muere con la desvinculación (D-66) y con el desalojo de radios; la copia no tiene vínculo vivo
(A14 §11). `created_at` ya existe en `playlist` y cubre el `created_at` de A14:440.

**Por qué no el `origin` de 0042:** `ck_playlist_origin_all_or_none` exige `origin_external_id` e `imported_at`,
`ck_playlist_origin_provider` sólo admite `spotify`, y `PlaylistOrigin` del cliente deriva una URL
(`C:data/api/playlists_repository.dart:90-120`). Un mix no tiene URL ni id externo estable.

### 2.3 GRANT

- `api`: **nuevo** `INSERT` en `mix`, `UPDATE (last_requested_at, entry_kind, entry_ref, title)` en `mix` por columnas, y
  `UPDATE (demand, not_before)` en `mix_generation_state` por columnas, para «Go to radio» (§4.5); posible `INSERT` en
  `mix_generation_state` si un usuario vinculado puede no tener fila `[A VERIFICAR en S10]`. `SELECT, DELETE` en `mix`
  y `SELECT` en `mix_item` ya existen (G §6). Las columnas nuevas de `playlist` entran por los GRANT de M9
  `[A VERIFICAR en S1 que son de tabla y no de columna]`.
- worker: lo de 0047 sobre las columnas nuevas `[A VERIFICAR en S1 que los GRANT de tabla las cubren]`.
- Ningún rol gana nada sobre la caché compartida.

**Sin tablas nuevas con `user_id`**, así que el `TRUNCATE` de `test_owner_bootstrap.py` y `user_scoped_tables.py` no
cambian. Borrado de usuario y purga D-66: `mix` ya cae por CASCADE y por la purga de M23b `[A VERIFICAR en S1]`.

---

## 3. Configuración nueva

En `S:platform/config.py`, con el patrón de M23b. Valores `[SUPOSICIÓN]` salvo lo marcado.

| Clave | Valor inicial | Nota |
|---|---|---|
| `artist_mix_max` | **3** (rango 0..6) | `[OWNER D-322.2]` fija hasta 6 y configurable; el 3 es por presupuesto, Q-1 |
| `genre_mix_max` | **3** (rango 0..6) | `[OWNER D-322.3]`; la medición da 3-4 realistas (INV §6) |
| `radio_suggested_max` | 1 (rango 0..3) | Spotify bajó de ~8 a 1 `[SPR Q1, T-f]`; YouTube Music, una estantería `[T]` |
| `artist_mix_target_items`, `genre_mix_target_items` | 25 | Como el resto de M23b |
| `radio_suggested_target_items` | 25 | Por presupuesto (§8); Spotify ~50 `[SPR Q1]` |
| `radio_on_demand_target_items` | 50 | `[SPR Q1, T-f]` ~50 |
| `radio_on_demand_min_publish` | 5 | Mínimo para dejar de estar en «Building» (§4.5) |
| `radio_on_demand_max_per_user` | 10 | Desalojo por `last_requested_at` |
| `radio_on_demand_fresh_for` | 24 h | Pedir otra vez dentro: se reutiliza; fuera: se regenera (A14:379 da 24 h a radio) |
| `radio_on_demand_idle_ttl` | 30 d | Sin pedirse en ese tiempo, se borra |
| `radio_on_demand_requests_per_minute` | 10 por usuario | Límite de la ruta |
| `artist_mix_seed_share` | 40 % | Pistas del artista semilla; el resto, similares |
| `radio_seed_share` | 20 % | Radio premia lo desconocido (A14:348) |
| `genre_mix_known_share` | 50 % | Conocidas de artistas con la etiqueta; el resto, `tag.getTopTracks` |
| `genre_min_user_artists` | 2 | Una etiqueta de un solo artista es ese artista, no un género del usuario |
| `genre_max_artist_overlap` | 0,6 | Jaccard de semillas aportadoras entre dos etiquetas (§4.3) |
| `genre_max_track_overlap` | 0,4 | Fracción de pistas comunes entre dos Genre mix montados |
| `cross_family_max_shared` | 5 | Pistas comunes permitidas entre dos mixes de **familias distintas** (§4.6) |
| Regeneración | `artist` 7 d, `genre` 7 d, `radio` 24 h, +10 % jitter | A14:379, sin cambios |

Las listas de §4.3 no son configuración de entorno: viven en código, versionadas con `genre_vocabulary_version`.

---

## 4. Estrategias

Funciones puras de perfil + caché, como G §3 (DM-36: el generador no llama a Last.fm). Usan la regla común de G §3.2
(`Σ match · peso` con suelo 0,25, montaje por turnos, rotación de 2 generaciones, mínimo 12, objetivo por tipo) y el flujo de
resoluciones de G §4 sin cambios. Lo propio de cada una:

### 4.1 Selección de semillas

En cada tanda, sobre las 25 semillas de G §3.1, en este orden y sin repetir artista:

1. **Artist** toma las `artist_mix_max` de mayor `peso(a)` con grafo (≥ 5 similares en caché): Spotify elige «los que más
   escuchas» `[SPR Q2, O]`.
2. **Radio sugerida** toma `radio_suggested_max` de las semillas con más escuchas **recientes** (7 d; con el interruptor de
   historial apagado, el periodo `7day` de Last.fm) **que no sean semilla de un Artist mix**, con grafo, y distinta de la de la
   generación anterior si hay otra (como «Because you played X», G §3.9). En Spotify la sugerida sale de un artista escuchado
   hace poco `[SPR Q1, T-f]`; la exclusión frente a Artist es `[PROPIO]`: sin ella «AC/DC Mix» y «AC/DC Radio» serían casi
   iguales.
3. **Genre** no consume semillas de artista (§4.3).

Un mix con semilla cuya semilla **sale** de la selección no se borra al momento: se conserva hasta su `next_due_at` y entonces
se borra (su id da `404`), como el Daily sobrante (G §5). Así un mix no desaparece por una escucha suelta. `[PROPIO]`

### 4.2 Artist mix («<Artista> Mix»)

- **Material:** `artist_mix_seed_share` (40 %) del propio artista: conocidas por `familiaridad`, luego `artist.getTopTracks`
  por `rank`. El resto, de sus similares de un salto con suelo, por `match(semilla, a)` (sólo esa semilla, no `Σ`).
- **Tope por artista:** 10 la semilla (40 % de 25), 2 cada similar.
- **Readiness:** `expandability` + ≥ 1 semilla (A14:288).
- **Título:** `«<seed_name> Mix»`. Spotify: «Bicep Mix» `[SPR Q2, T]`.
- **Frente a Daily** `[SPR Q2, O]`: un artista y sus parecidos frente a un grupo de gustos.

### 4.3 Genre mix («<Género> Mix»)

**Candidatas:** `artist.getTopTags` de las 25 semillas (ya en caché, con `count`, R4). Puntuación `Σ count(s,t) · peso(s)`,
como el relleno (G §3.6). Filtro en este orden, `[PROPIO]` (Spotify usa probablemente una taxonomía cerrada `[SPR Q3,
inferencia]`; Melora parte de etiquetas libres). Todo en un módulo puro, `S:personalization/genre_vocabulary.py`:

1. **Normalizar** con el normalizador de `tag_key` que ya existe (no se inventa otro). Además `canonical_tag(tag_key)`:
   guiones y espacios a uno, y una **tabla de alias** que une variantes que la normalización no une («neue deutsche
   haerte» → la forma de «neue deutsche härte»). Las etiquetas con la misma forma canónica suman puntuación.
2. **Excluir por categoría** (medido en INV §6):
   - país y gentilicio (`german`, `swedish`, `finnish`, `australian`, `scottish`, `british`, `germany`, `sweden`, …);
   - década y año: `^\d0s$`, `^\d{4}s$`, `^\d{4}$`;
   - voz y formación: contiene `vocal`, `fronted`, `male`, `female`, `singer`;
   - uso o personal: `seen live`, `favorite(s)`, `favourite(s)`, `best`, `awesome`, `rickroll`, `love`, `my `;
   - ánimo (Spotify los hace Mood mix, `[SPR Q3, O]`): `chill`, `sad`, `happy`, `party`, `relax`.
3. **Exigir una cabeza de género**: si la etiqueta no contiene ninguna de la lista permitida (`metal`, `rock`, `punk`,
   `core`, `pop`, `jazz`, `blues`, `folk`, `soul`, `funk`, `hip hop`, `rap`, `electronic`, `techno`, `house`, `trance`,
   `ambient`, `industrial`, `gothic`, `grunge`, `indie`, `classical`, `reggae`, `country`, `r&b`, `disco`, `wave`, `emo`,
   `ska`, `dubstep`, `drum and bass`) ni está en la tabla de alias, **se descarta**. Esta lista es la red de seguridad: deja
   fuera «german» o «best act ever» aunque la lista de exclusión se olvide de ellas, y también «Progressive» a secas.
4. **Exigir** ≥ `genre_min_user_artists` (2) semillas con la etiqueta.
5. **Deduplicar subgéneros** casi iguales, en dos pasos:
   - **antes de montar:** dos etiquetas cuyos conjuntos de semillas aportadoras tengan Jaccard ≥ `genre_max_artist_overlap`
     (0,6): queda la de más puntuación. «Power metal» (13 artistas) se come a «symphonic power metal»;
   - **después de montar:** dos Genre mix con ≥ `genre_max_track_overlap` (0,4) de pistas comunes: queda el de más puntuación
     y el otro cede su sitio a la siguiente etiqueta.
6. Quedan las `genre_mix_max` primeras.

**Material:** `genre_mix_known_share` (50 %) de pistas conocidas de semillas con la etiqueta, por `familiaridad`; el resto de
`tag.getTopTracks` (caché `lastfm_tag_top_track`, ya existe), en el orden de Last.fm. Spotify mezcla lo escuchado con lo
nuevo `[SPR Q2/Q3, O]`; la proporción es `[PROPIO]`. Tope 2 por artista y deduplicación de G §3.2.

**Demanda de Last.fm:** `wanted_tags` (G §7.1) suma las etiquetas seleccionadas por Genre, **no sólo** con `needs_tag_fill`.
Es la primera vez que una etiqueta es material normal y no relleno (A36.12: «el Genre de M23c sigue aparte»): ADR-0038 §2.

**Readiness:** `tag_coverage` (dura, A14:289). **Título:** `«<Nombre> Mix»` con la variante más pesada en mayúscula inicial
por palabra («Power Metal Mix»), salvo las grafías fijadas en la tabla de alias («R&B»).

### 4.4 Radio sugerida

- **Semilla:** §4.1 paso 2. **Material** (A35.1, A14:290): `radio_seed_share` (20 %) del artista semilla, el resto de sus
  similares por `match`; dentro de cada artista, primero las **no conocidas** (A14:348: radio premia lo desconocido).
- **Readiness:** `expandability` + `explicit_preference` (A14:290).
- **Título:** `«<seed_name> Radio»`, revisable `[SPR Q1, inferencia]`. El «Melora radio · Slow Burn» del prototipo (M:1394,
  D:1160) **no** se usa, como en D-303.6 (nombres fijos, sin promesa de ánimo ni de hora).
- **Regeneración:** 24 h (A14:379). Como su identidad es la semilla y la semilla rota, **cada día es otra fila con otro id**,
  y la anterior se borra al caducar (§4.1). No es un defecto: un cliente con el id viejo recibe `404`.

### 4.5 Radio bajo demanda («Go to radio»)

**Persistida, no efímera** (ADR-0038 §3): una fila `mix` con `kind = radio`, `origin = on_demand`. Reutiliza `GET
/me/mixes/{id}`, `MixScreen`, «Download all» (`BulkSourceKind.MIX`), «Save as playlist», la purga de D-66 y la invalidación
por `personalization.invalidated`, sin tocar `_LISTEN_CONTEXT_KINDS` (0025:37). Una efímera obligaría a componer en el
`api`, que no tiene acceso a la caché (G §6) ni al generador.

**Semilla: siempre un artista** (A35.1 descartó `track.getSimilar`). Desde una pista → su artista principal; desde un álbum
→ el artista del álbum; desde un artista → él. Spotify siembra con la canción o el álbum `[SPR Q1, O]`: **Melora se aparta**
y lo dice. Para que la entrada se note `[PROPIO]`:
- **Pista:** la radio empieza por esa pista (posición 1), que ya está en catálogo y no gasta resolución.
- **Álbum:** empieza por la pista del álbum más escuchada por el usuario, o la primera si no hay.
- **Título:** **siempre `«<Artista> Radio»`** `[OWNER D-323.3]`, aunque se entre desde una pista o un álbum. Spotify
  titula según la entrada, pero aquí el material es siempre el del artista y el título no promete más de lo que hace.

**Ruta:** `POST /api/v1/me/radios`, cuerpo `{"entry_kind": "track"|"album"|"artist", "entry_id": "<uuid de catálogo>"}`.

| Situación | Código | Cuerpo |
|---|---|---|
| Entidad inexistente, o sin artista con nombre | `404` | `problem` |
| Ya existe `on_demand` del mismo `seed_key` con `generated_at` dentro de `radio_on_demand_fresh_for` | `200` | `{ "mix": <MixSummary> }`; actualiza `last_requested_at` (y `entry_*`/`title` si la entrada cambió) |
| Existe pero vieja | `202` | La misma fila, con demanda de regeneración |
| Nueva | `202` | `{ "mix": <MixSummary> }` con `item_count` 0 e `is_filling = true`; si se pasa de `radio_on_demand_max_per_user`, desaloja la de `last_requested_at` más antigua en la misma transacción |
| Sin vínculo de Last.fm | `409 conflict.radio_unavailable` | El cliente lo explica, sin navegar |
| Límite | `429` | `radio_on_demand_requests_per_minute` |

El `api` sólo **inserta o toca la fila y marca demanda** (`mix_generation_state.demand`, `not_before = now`); el worker la
compone. **Qué escribe en `demand`** `[A VERIFICAR en S10 contra la máquina de estados de M23b]`: `is_filling = true` en la
fila de la radio, y `demand = 'filling'` sólo si el usuario está en `none`. Nunca rebaja `initial` ni `regeneration`. No se
añade un valor nuevo a `_MIX_DEMANDS`. **Si el usuario no tiene fila en `mix_generation_state`** `[A VERIFICAR en S10]`, el
`api` necesitaría además `INSERT` en ella (§2.3); S10 comprueba si la fila existe siempre desde el vínculo y, si no, lo
resuelve antes de pedir el GRANT. **Idempotente por naturaleza** (ADR-0011 §4a): el único `(user_id, radio, on_demand, seed_key)` hace que dos toques
converjan en la misma fila; el segundo `INSERT` concurrente choca y la ruta relee. **Sin `Idempotency-Key`.** Si el worker no
encuentra grafo para la semilla tras sus turnos, deja la fila con 0 ítems e `is_filling = false`. El estado sale **de la
fila sola** (`item_count = 0 AND is_filling = false`), no de `last_outcome`, que es por usuario y no por mix. El cliente
muestra «Not enough music to build this radio yet» con marca persistente `[PROPIO]`.

**Prioridad en el worker** `[PROPIO]`: en el orden de turnos (DM-27) el usuario con una `on_demand` sin publicar va primero, y
dentro de su turno la radio va antes que los mixes periódicos. Gasta de la clase `mix` del tope (A37 §4): **no hay cubo
propio** (Q-2). La demanda de Last.fm de su semilla (`similar`, `top_tracks` de sus similares, duraciones) entra en
`wanted_artists` y `wanted_track_durations` por delante del resto.

**Publicación:** a `radio_on_demand_min_publish` (5) pistas, no a 12, y sigue llenando hasta 50 como un mix en `filling`
(G §5). Mientras `is_filling` e `item_count < 5`, el cliente pinta «Building your radio…».
**Arranque inmediato:** el primer paso del turno toma, sin red ni reserva, lo ya materializado (como Quick picks, DM-48): la
pista de entrada, pistas de catálogo del artista semilla y de sus similares en caché, y candidatos con
`mix_candidate_resolution = resolved`. Con catálogo local, la radio sale casi al instante; sin él, espera a Last.fm y a YouTube
Music.

**Latencia estimada** `[SUPOSICIÓN; A MEDIR en S0]`, con la clase `mix` de A37 §4 (común 90/h, ráfaga 15, 5 s entre
resoluciones) y Last.fm a 0,8 req/s en turnos de 5 llamadas, H = 60 %:

| Caso | Last.fm antes de resolver | Primeras 5 | 12 | 50 |
|---|---|---|---|---|
| Semilla con ≥ 5 pistas ya en catálogo | 0 | segundos (siguiente vuelta del worker) | ~1-2 min | ~45-60 min |
| Semilla entre las 25 (grafo y duraciones en caché), cubeta llena | 0 | ~1 min (≈ 8 resoluciones a 5 s) | ~2 min | ~45-60 min (≈ 85 resoluciones; la ráfaga se agota en 15 y luego 1,5/min) |
| Semilla fría (fuera de las 25) | `similar` + `top_tracks` de ~10 similares + ~8 duraciones ≈ 19 llamadas ≈ 4 turnos | ~3-5 min | ~6-8 min | > 1 h |
| Cubeta vacía (tras una tanda de mixes) | — | hasta ~10 min | | |

**Esto no es la radio instantánea de Spotify.** Es consecuencia directa de que toda resolución pase por la cubeta de fondo
(ADR-0014, A37) y de exigir duración de Last.fm (DM-62). Pregunta **Q-2** para el owner.

**Limpieza:** las `on_demand` no se regeneran solas: se regeneran al pedirlas otra vez estando viejas, y esa regeneración
también publica a `radio_on_demand_min_publish` (5), no al mínimo general de 12 (G §5). Se borran al pasar de
`radio_on_demand_max_per_user` o tras `radio_on_demand_idle_ttl`. No salen en `GET /me/mixes` (§5.1).

### 4.6 Solape entre mixes (enmienda de G §3.2)

G §3.2: «entre dos mixes de un usuario, como mucho 1 pista común». Con Artist mix eso lo deja sin material: el Daily del grupo
de AC/DC se asigna primero y se queda las mejores de AC/DC. Spotify no publica regla y sus mixes de artista y Daily mezclan lo
mismo `[SPR Q2, O]`. Nueva regla (ADR-0038 §2):

- **Dentro de una familia** (Daily+Discovery+Deep Cuts · Artist · Genre · Radio sugerida): como mucho 1 común, como hoy.
- **Entre familias:** como mucho `cross_family_max_shared` (5).
- **Radio `on_demand`:** sin regla de solape. La pide el usuario.
- **Orden de asignación:** Daily por `slot`, Discovery, Deep Cuts, Artist por `display_order`, Genre, Radio sugerida.
- La deduplicación por `track_key` antes de resolver **entre todos** los mixes de la tanda (A14:177) sigue: una pista en dos
  mixes cuesta una sola resolución.

### 4.7 Encaje con el publicador y la tanda de M23b

- `batch_plan.py` pasa de «un plan por `(kind, slot)`» a «un plan por **identidad**»: `(kind, slot)` para los antiguos y
  `(kind, origin, seed_key)` para los nuevos `[A VERIFICAR en S2 la forma actual de la clave en batch_plan y
  mix_publisher_store.py]`.
- El publicador crea la fila con la semilla en la primera publicación, escribe `title` y `display_order` (por peso de la
  semilla) en cada publicación, y borra al vencer las semillas salidas (§4.1).
- **Tanda:** los tipos nuevos van **detrás** de los antiguos en el reparto de resoluciones del turno, salvo la radio
  `on_demand`, que va delante (§4.5). Un usuario recién vinculado ve primero Daily y Discovery, como hoy.
- `title` de los antiguos lo escribe el servidor con los mismos textos que `mixCardTitle(kind, slot)`
  (`C:ui/strings/app_strings.dart:336-347`) `[A VERIFICAR en S2 los textos exactos]`, para que haya una sola fuente.
- Coalescencia (6 h), jitter, cursor y «mix sin cambios no se publica» (G §3.7): sin cambios.

---

## 5. Contrato de cable (aditivo)

### 5.1 `GET /api/v1/me/mixes`

Lista sólo `origin = system`. Orden del servidor: Daily por `slot`, Discovery, Deep Cuts, Artist, Genre, Radio; dentro de cada
familia por `display_order`. Cada elemento gana cuatro campos, **siempre presentes** (nunca opcionales por presencia):

```json
{ "id": "uuid", "kind": "artist", "slot": 0, "generated_at": "…", "item_count": 25,
  "artist_names": ["AC/DC", "Airbourne", "Rose Tattoo"], "artwork": [],
  "title": "AC/DC Mix",
  "seed": { "kind": "artist", "name": "AC/DC" },
  "origin": "system",
  "is_filling": false }
```

- `title`: string, o `null` sólo en filas antiguas aún no republicadas.
- `seed`: objeto, o `null` en los tres antiguos.
- `origin`: `"system"` | `"on_demand"`.
- `is_filling`: el booleano que ya existe en la fila; lo necesita «Building your radio…».

### 5.2 `GET /api/v1/me/mixes/{id}`

Lo mismo + `items` + **`generation`** (entero, la vigente), que usa el guardado (§6). Una `on_demand` se sirve aquí igual
que un mix. Abrirla **no** actualiza `last_requested_at`: un `GET` no tiene efectos (ADR-0011 §1).

### 5.3 Clientes instalados (lección «aditivo no basta si el parser discrimina»)

- **Discriminador actual:** el parser elige sólo por `kind` (`MixKind.tryParse`, `C:data/api/mixes_repository.dart:24-29`,
  usado en `:49`): un `kind` nuevo da `null` y ese mix se descarta. **No** hay elección por presencia de clave en mixes. Los
  campos nuevos se ignoran.
- **Cliente instalado + servidor nuevo:** no ve Artist, Genre ni Radio; ve Daily/Discovery/Deep Cuts como hoy. Correcto; una
  prueba con build vieja «no muestra» lo nuevo.
- **Cliente nuevo + servidor viejo:** `title` ausente → `mixCardTitle`; `seed`/`origin` ausentes → `null`/`system`;
  `POST /me/radios` y `/save` dan `404` → la acción muestra error persistente, no se oculta (`ui-feedback.md`).
- **Regla para el cliente nuevo:** el tipo se decide **sólo** por `kind`; `seed`, `title` y `origin` nunca deciden el tipo ni
  descartan la fila. Prueba con la forma real del servidor y con un `kind` futuro desconocido.
- **Playlists:** `saved_from_mix: { "kind": "genre", "title": "Power Metal Mix" } | null` es una clave **nueva y aparte**
  de `origin`. `PlaylistOrigin.tryParse` (`playlists_repository.dart:101-115`) no se toca, y una copia de mix nunca lleva
  `origin` (CHECK de §2.2), así que ninguna rama de «importada de Spotify» se activa `[A VERIFICAR en C1 que ninguna
  pantalla decide por `origin != null` algo que una copia no deba hacer]`.

---

## 6. Guardar como playlist

**Una ruta en el servidor**, no N llamadas del cliente (ADR-0038 §4): con 50 ítems serían 51 escrituras, ~40 % del límite de
120/min, sin atomicidad (copia a medias si se corta) y con la idempotencia repartida en 51 peticiones.

`POST /api/v1/me/mixes/{id}/save`

- Cabecera **`Idempotency-Key`**: UUID, **obligatoria** (`400` sin ella).
- Cuerpo: `{"generation": 7, "local_date": "2026-11-05"}`, muy por debajo de 8 KiB.
  - `generation`: la que el usuario está viendo (§5.2). Si ya no existe (limpieza `current − 2`, G §5) → `409
    conflict.mix_generation_gone`; el cliente recarga el mix y lo dice. Se copia **lo que se ve**, no lo que el worker
    publicó entre medias.
  - `local_date`: la fecha del dispositivo, para el nombre; el servidor no conoce la zona del usuario. Validada como fecha
    ±1 día de la del servidor.
- **Nombre** `[OWNER D-322.6]`: `«<title> · <Mon D>»` en inglés, mes abreviado y día sin cero («Discovery Mix · Nov 5»).
  Recortado a la longitud máxima de nombre de playlist `[A VERIFICAR en S8 la regla de M9]`. Renombrable con el `PATCH` que
  ya existe.
- **Transacción:** comprobar dueño del mix (ajeno o inexistente → `404` idéntico); crear `playlist` con las cinco columnas
  de §2.2 (`saved_from_mix_title = mix.title`); copiar en orden los `mix_item` de esa `generation` como `playlist_item` (con
  `track_id`; sin descarga, A14 §11). Respeta `MAX_PLAYLISTS_PER_USER` y `MAX_ITEMS_PER_PLAYLIST` con los códigos que ya
  existen. Cuenta como **una** escritura en el límite de 120/min.
- **Idempotencia** (ADR-0038 §4) `[OWNER D-322.5]`:

| Situación | Código | Cuerpo |
|---|---|---|
| Clave nueva | `201` | `{ "playlist": <PlaylistSummary> }` |
| Misma clave, mismo `mix_id` y `generation` (reintento) | `200` | La misma playlist, aunque se haya renombrado. Si se borró, `404` |
| Misma clave, otro mix o generación | `409 conflict.idempotency_key_reused` | |

  El cliente genera **una clave por pulsación** y la reutiliza en sus reintentos: cada pulsación intencionada crea otra copia
  y los reintentos no. **Carrera de dos reintentos simultáneos:** el segundo `INSERT` choca con
  `uq_playlist_user_save_request`; la ruta hace rollback, relee y devuelve `200`. Es la prueba de integración clave (I-S9).
- **Evento:** el mismo que emite crear playlist en M9 `[A VERIFICAR en S9 su nombre]`, para que la biblioteca se actualice en
  otros dispositivos.
- **Permiso:** `playlists.manage.own`, como crear playlist.
- **Desvinculación (D-66):** la copia **no** se purga: es dato de Melora (A14:406). `saved_from_mix_title` y el nombre
  pueden contener un artista o etiqueta salidos de las señales de Last.fm; el usuario lo ha guardado como suyo y puede
  renombrar. Lo confirma la auditoría (R-5).

**Cliente** `[OWNER D-322.5]`, `ui-feedback.md`: botón cuadrado tras Shuffle/Download all (`DetailScaffold`,
`C:features/detail/detail_scaffold.dart:278`), con la cadena que ya existe (`app_strings.dart:518`). Al pulsar: espera **en el
botón** en ≤ 100 ms, que no parezca pausa; con `201`/`200`, el botón confirma en el sitio y sale un aviso «Saved to Your
Library» con acción **«Open»**; con error, marca persistente en el botón y aviso con «Retry», que reutiliza la **misma**
clave. En vuelo no acepta otra pulsación. En la playlist guardada, nota discreta «Saved from <saved_from_mix_title>», **sin**
«Powered by Last.fm» `[OWNER D-322.7]`.

---

## 7. Home y «Go to radio»

`[OWNER D-322.4]`: una fila por familia; las vacías no se pintan. Orden fijo `[PROPIO]`: Spotify ordena con un modelo
personalizado y puede ocultar estanterías `[SPR Q4]`; con pocos mixes el orden fijo es una simplificación dicha como tal.
Nombres revisables `[SPR Q4]`:

| Orden | Fila | Contenido | Precedente |
|---|---|---|---|
| 1 | «Made for you» (la que ya existe, M:163, D:140) | Daily por slot, Discovery, Deep Cuts y la tarjeta de espera inicial | prototipo |
| 2 | «Artist mixes» | Artist por `display_order` | «Artist Mixes» `[SPR Q2, O]` |
| 3 | «Genre mixes» | Genre por `display_order` | «Genre Mixes» `[SPR Q3, O]` |
| 4 | «Recommended radios» | Radio sugerida | `[SPR Q1, T-f]`; YouTube Music `[T]` |

- **Móvil:** cada fila es el carrusel de «Made for you» (M:163-169). **Escritorio:** la rejilla de D:140-146, una por fila.
  Con un máximo de 6 no hace falta «Show all».
- La tarjeta «Melora radio» del prototipo (M:1394, D:1160) **pasa** de «Made for you» a la fila 4.
- Tarjeta: `title` del cable (o `mixCardTitle` si es `null`); `mixBadge` y `mixCoverGradientKey` (`C:ui/mix_card.dart:13-16`)
  ganan `artist`, `genre`, `radio`.
- Las filas nuevas van justo después de «Made for you» `[A VERIFICAR en C2 el orden actual de secciones de Home]`.
- Las `on_demand` **no** salen en Home (Spotify las deja en Recientes, que Melora no tiene: futuro).

**«Go to radio»** (ampliación aceptada en D-322.1, sin referente en HTML; etiqueta de Spotify `[SPR Q1, O]`): en el menú de
pista (`menuActionsFor`, `detail_scaffold.dart:1542` y `desktop_track_menu.dart:33`), en el de la página de artista y en el
de álbum, en móvil y escritorio. Sólo con entidad de **catálogo**: las filas externas (D-178) no lo llevan (Q-4). Al pulsar:
navega al `MixScreen` de la radio devuelta, que pinta «Building your radio…» mientras `is_filling` e `item_count < 5` (una
espera no parece fallo, `ui-feedback.md` §4) y se actualiza con `personalization.invalidated`. `409 radio_unavailable` →
aviso con el motivo, sin navegar.

---

## 8. Presupuesto

Valores por defecto (3 Artist, 3 Genre, 1 Radio sugerida, 25 pistas), cuenta del owner, H = 60 % `[MEDIDO en M23b, cota
baja]`, clase `mix` con el común de 90/h (A37 §4):

| Momento | Pistas nuevas | Resoluciones (`/H`) | Tiempo de cubeta |
|---|---|---|---|
| Primer llenado de los nuevos | 7 × 25 = 175, menos solapes | ~290 | **~3 h 15 min**, después de los antiguos |
| Con el máximo (6+6+1) | 13 × 25 = 325 | ~540 | **~6 h** |
| Regeneraciones (rotación G §3.7) | Radio 25/día; Artist y Genre 6 × 25 / 7 d | ~40 + ~35 al día | < 1 h/día |
| Una radio `on_demand` de 50 | 50 | ~85 | ~1 h, **compitiendo** con lo anterior |

- **Last.fm:** Artist no añade llamadas de grafo (sus semillas ya están en `wanted_artists`). Genre añade `tag.getTopTracks`
  de 3-6 etiquetas (TTL 7 d, ~4,5 KB cada una en `charts`). Duraciones: ~1 por candidato (G §7.1), ~300 en frío ≈ 6 min de
  cupo en ~60 turnos de señales.
- **Por eso el valor por defecto es 3 y no 6**, y los nuevos van detrás en la tanda. El owner puede subirlo (Q-1).
- **Varios usuarios:** la cubeta es de instancia y el primer llenado se multiplica. Sin mitigación nueva: riesgo R-2.

---

## 9. Piezas

Una pieza por encargo (`agent-boundaries.md`). Servidor y cliente separados; **toda prueba de integración es una pieza
aparte**, de `test-verifier`, después. Cada pieza de servidor ejecuta `tests/unit tests/architecture`; S1 y S2 además la
batería completa con `MELORA_DB_NAME=melora_ci`. Mutación obligatoria en las pruebas de lógica nueva, revertida antes de
informar.

**Servidor (`server-engineer`, en secuencia):**

| Pieza | Contenido | Depende |
|---|---|---|
| **S0** (orquestador, sin código de producción) | Script de medición sobre `melora` (en fichero, nunca `python -`): la selección de Genre de §4.3 con las 95 etiquetas reales, qué sale y qué se descarta y por qué; las semillas de Artist y de Radio; latencia de una radio `on_demand` fría. Ajusta listas y alias antes de S4 | — |
| **S1** | Migración 0051 (§2) + enums y modelos del dominio + prueba de arquitectura de tuplas | — |
| **S2** | `batch_plan` y `mix_publisher_store` por identidad con semilla; `title` y `display_order`; borrado de semillas salidas; orden de tanda; regla de solape por familia (§4.6). Sin estrategias nuevas | S1 |
| **S3** | `personalization/artist_mix.py` (§4.1-4.2) | S2 |
| **S4** | `personalization/genre_vocabulary.py` (normalización, alias, exclusiones, cabezas). Pura | S0 |
| **S5** | `personalization/genre_mix.py` (selección, Jaccard, solape posterior, material) + `wanted_tags` | S2, S4 |
| **S6** | `personalization/radio_mix.py`, radio sugerida (§4.4) | S2 |
| **S7** | Cable: `title`, `seed`, `origin`, `is_filling` en lista; `generation` en detalle; filtro `origin = system` (§5) | S1 |
| **S8** | Store + servicio de guardado (§6), con idempotencia por `save_request_key` | S1 |
| **S9** | Ruta `POST /me/mixes/{id}/save` + `saved_from_mix` en las respuestas de playlist | S8 |
| **S10** | `POST /me/radios`: entidad → semilla, convergencia, desalojo, límite (§4.5). Sólo `api` | S1 |
| **S11** | Worker: prioridad de `on_demand`, arranque desde catálogo, publicación a 5, limpieza a 30 d | S2, S6, S10 |

**Integración (`test-verifier`, una por encargo):** **I-S2** (dos semillas del mismo tipo; semilla que sale y se borra al
vencer; solape por familia) · **I-S5** (Genre con filas sembradas con la **forma real** de `lastfm_artist_tag`: país, década,
variantes) · **I-S9** (reintento → misma playlist; dos claves → dos copias; **dos reintentos concurrentes** → una; generación
purgada → 409; mix ajeno → 404 idéntico) · **I-S10** (dos `POST` concurrentes → una fila; desalojo al pasar del tope; B no ve
la radio de A) · **I-S11** (radio con catálogo local publica sin reservar cubeta).

**Cliente (`flutter-client-engineer`, en secuencia; puede solaparse con servidor):**

| Pieza | Contenido |
|---|---|
| **C1** | Cable: `MixKind` + `artist`/`genre`/`radio`; `title`, `seed`, `origin`, `isFilling`, `generation`; `saved_from_mix` en playlist; pruebas con la forma real y con un `kind` futuro desconocido |
| **C2** | Home móvil: filas por familia, ocultar vacías, tarjeta con `title`, insignias y degradados nuevos |
| **C3** | Home escritorio: lo mismo con rejilla |
| **C4** | «Save as playlist» en `MixScreen` (§6), con su feedback y la clave por pulsación |
| **C5** | Nota «Saved from …» en la playlist (móvil y escritorio) |
| **C6** | «Go to radio» en menús de pista (móvil y escritorio) + navegación + «Building your radio…» |
| **C7** | «Go to radio» en artista y álbum (móvil y escritorio) |

**Cierre:** `code-reviewer` y `security-auditor` sobre el diff completo **antes** del paquete de prueba (milestone-gates);
re-revisión de cualquier arreglo posterior. API y worker se reconstruyen juntos antes de probar.

---

## 10. Riesgos y preguntas

**Riesgos**

- **R-1 Radio bajo demanda lenta en frío** (§4.5): minutos, no segundos. Mitigado por el arranque desde catálogo y la
  publicación a 5; no resuelto. Q-2.
- **R-2 Presupuesto de instancia** (§8): con el máximo, ~6 h de primer llenado; varios usuarios lo multiplican.
- **R-3 Etiquetas:** un Genre mix con título raro es un fallo visible. La lista de cabezas es la red; S0 mide antes de S4.
- **R-4 Solape entre familias:** relajar G §3.2 deja que Artist y Daily compartan hasta 5 pistas. Configurable.
- **R-5 Privacidad de la procedencia:** `saved_from_mix_title` y el nombre de la copia pueden llevar un artista o etiqueta
  derivados de señales de Last.fm y sobreviven a la desvinculación (A14:406 lo trata como dato de Melora). Auditoría.
- **R-6 Nuevo permiso del `api`:** `INSERT` en `mix` y `UPDATE` por columnas en `mix` y `mix_generation_state` para `POST
  /me/radios`. Hasta ahora sólo el worker escribía mixes (G §6). Auditoría.
- **R-7 Clientes instalados** no ven nada nuevo: correcto, pero confunde si se prueba con build vieja.
- **R-8** `entry_ref` sin FK: una radio cuya pista de entrada se borra conserva el título. Aceptado.

**Preguntas para el owner** (no bloquean S1-S9 ni C1-C5; Q-2 y Q-3 sí condicionan S10, S11, C6 y C7)

- **Q-1. Valor inicial de Artist y Genre.** D-322 dice «hasta 6, configurable». Recomendado: **3 por defecto** (presupuesto,
  §8; la medición da 3-4 géneros reales), subible a 6. Alternativa: 6 desde el principio, con ~6 h de primer llenado.
- **Q-2. Radio bajo demanda no instantánea.** Sobre un artista sin catálogo local, «Go to radio» tarda minutos en tener 5
  pistas. (A, recomendada) aceptarlo con «Building your radio…» y arranque desde catálogo; (B) subcubo propio para
  `on_demand` en la cubeta, como loved en A37 §4: más rápido, quita ritmo a los mixes; (C) resolver por el camino
  **interactivo** de búsqueda: más rápido aún, gasta cupo interactivo de YouTube Music y necesita otro ADR.
- **Q-3. Radio de pista y álbum = radio del artista.** El material es el del artista (A35.1); la pista o el álbum sólo ponen
  la primera canción y el título («<Canción> Radio»). ¿Vale así, o mejor titular siempre «<Artista> Radio» para no prometer
  lo que no hace?
- **Q-4. Páginas externas.** «Go to radio» sólo en entidades de catálogo. ¿Se acepta que no salga en filas de búsqueda ni en
  páginas de YouTube Music sin catálogo, o se quiere también ahí (semilla por nombre, más trabajo)?
