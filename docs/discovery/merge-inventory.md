# Inventario: merge de duplicados del catálogo («M24» sin letra)

Descubrimiento pedido por **D-362** (2026-11-13). Read-only. Etiquetas: **[obs]** observado en fichero,
**[inf]** inferido, **[desc]** desconocido. **[BLOQ]** = cambia datos, permisos, navegación o comportamiento.

No cubierto aquí, y pedido por D-362: **contar los duplicados que hay hoy** en la base `melora` y **cómo lo
resuelve Spotify**. Las recomendaciones de §5 son **propuestas propias**, sin esa investigación detrás.

Aviso de nomenclatura: «M24a» en `0011_matching.py:245` y `0014_resolution_track.py:35,49` se escribió antes de
partir M24; se refiere a **este** milestone (correcciones), no a M24a «administración de usuarios».

## 1. Lo decidido

| Fuente | Qué fija |
|---|---|
| ADR-0001 §9 L279-306 [obs] | Rebind / **merge** / split, «explícitas, con permiso, auditadas y reversibles en la medida de lo posible». Merge `A → B` «cuando se demuestra que son la misma grabación»: reescribe referencias privadas (likes, ítems de playlist, historial, loved-sync) a B, `A.merged_into_id = B.id`, y una fila **`TrackAlias`** para que los ids viejos sigan resolviendo. Log de auditoría con actor, motivo y estado anterior. **Ningún merge automático entre `variant_key` distintos.** |
| ADR-0001 §9 nota M9 L286-290 / ADR-0023 §3 [obs] | Playlist puede tener la misma pista dos veces: los `playlist_item` de A pasan a B **todos** (id, posición, `added_at`). |
| ADR-0001 §9 nota M10 L292-299 / ADR-0024 §5 L177-197 [obs] | Likes únicos `(user_id, track_id)`: si el usuario tenía like en A y B se conserva **uno** con `liked_at = LEAST(a,b)`, misma transacción (`INSERT … ON CONFLICT DO UPDATE` + `DELETE`). «Si M24 trae merge de álbumes o artistas, la misma regla vale para álbumes guardados y artistas seguidos.» |
| ADR-0001 §9 L301 [obs] | Split: nueva `Track`, las referencias privadas se quedan en la original salvo reasignación explícita. |
| ADR-0001 L347-349 [obs] | Sin ISRC, los duplicados son inevitables; «se mitiga con merge administrativo». |
| ADR-0004 L75 [obs] | `track_alias` (merges) listado como tabla del área de matching. |
| ADR-0006 L76 [obs] | Permiso `catalog.correct` = rebind/merge/split. |
| ADR-0011 L321 [obs] | `external_identities` solo en `/admin/catalog/...` con `catalog.correct`, «para la UI de rebind/merge/split». |
| ADR-0020 §2 L141-149 [obs] | Antes de crear solo se busca por `video_id` (R0); dos `video_id` de la misma canción ⇒ **dos pistas**, consecuencia aceptada que corrige el merge. «Un merge automático equivocado es peor que un duplicado.» **Detectar posibles duplicados para admin (misma clave exacta, sin actuar) es de M24.** |
| ADR-0020 L137 [obs] | Corregir necesitará `UPDATE`/`DELETE`, «de M24, con su propio rol o su propia decisión». |
| ADR-0020 L265, L340 [obs] | Un rebind que tome un `video_id` de otra pista no es rebind sino **merge**; se rechaza con error de dominio. Las correcciones escriben `confidence = asserted`. |
| ADR-0020 L426-447 / D-152 (oq:3336) [obs] | Si el matching elige una versión que ya tiene otra pista, la **descarta**; las dos pistas se fusionan en M24. |
| ADR-0025 L87-91, L168-179 [obs] | Si un MBID ya es de **otro** artista, **no se fusiona**: «se deja el conflicto contado para M24»; dos artistas con el mismo MBID conviven hasta el merge. Artistas ya unidos por nombre siguen así hasta M24. |
| ADR-0025 L156-157 / D-206 (oq:3789) [obs] | Nunca unir artistas solo por nombre; heurística nombre+datos o pistas comunes como fusión: prohibida, «como mucho una sugerencia futura». |
| D-204 (oq:3772) [obs] | Identidad de artista por id de YouTube Music + MBID; «si nada lo confirma, se ven los dos». |
| ADR-0014 L509 [obs] | Abierto: tras un merge, ¿se reescriben los `mix_item` o se espera a la regeneración? |
| ADR-0034 L75-77, L168 [obs] | Scrobble/love: la lectura sigue `merged_into_id`; tras fusión la fila `lastfm_love_*` queda en la absorbida («un corazón de más»), aceptado. |
| ADR-0007 L366-380 [obs] | Precedente ya construido para **artwork**: colapso transaccional, **compresión de caminos** (ninguna cadena > 1 salto), las referencias **no** se repuntan, se lee con `COALESCE(merged_into_id, id)`. |
| D-327 (oq:5417), D-362 (oq:4702) [obs] | El merge es el milestone siguiente; empieza por descubrimiento + preguntas al owner. |

`docs/implementation-plan.md` no tiene sección del merge [obs]: solo L150 (M24 partido en slices). D-327 L5437 dice
que falta «darle sitio en el plan».

## 2. Lo construido

**Esquema**
- `track.merged_into_id` UUID nullable, FK a `track.id` sin `ON DELETE`, **sin CHECK de no-autorreferencia y sin
  índice** — `0006_catalog.py:212-217` [obs].
- `artwork.merged_into_id` con FK, `CHECK merged_into_id <> id` e índice parcial — `0039_artwork.py:90-111` [obs].
- **`album` y `artist` no tienen `merged_into_id`** [obs: único Grep de `merged_into` en migraciones → 0006 y 0039].
- **`TrackAlias` no existe** — `acquisition/store.py:176-179` lo dice explícitamente [obs].
- Ninguna tabla de auditoría de correcciones de catálogo [inf: no aparece; `audit_event` de 0007 existe y sería candidata].

**Código: quién lee `merged_into_id` hoy (solo lectura; nadie lo escribe fuera de pruebas/seeds)**
- **Sigue la cadena:** `acquisition/store.py:159-213` (`resolve_live_track_id`, tope 20 saltos, falla ante ciclo);
  `acquisition/service.py:183,475`; `lastfm/recent_accepted.py:18-46` (CTE recursiva); R0 de materialización
  (ADR-0020 L300; prueba `test_search_result_materialization.py:265`).
- **Filtra fusionadas (`IS NULL`):** `interfaces/http/local_track_search.py:81`, `artist_on_server.py:33`,
  `acquisition/visible_tracks.py:38`, `matching/target_source.py:82`, `lastfm/loved_free_stages.py:30`,
  `personalization/candidate_memory_store.py:43`, `listen_visibility` (prueba `test_visibility_sql_composition.py:19`).
- **No existe ninguna operación de merge** (ni servicio, ni ruta, ni SQL que haga `UPDATE track SET merged_into_id`
  en `src`) [obs: los únicos `UPDATE … merged_into_id` están en `tests/`].
- `Permission.CATALOG_CORRECT` declarado en `identity/permissions.py:66` y asignado a un rol en L119; **ninguna
  ruta lo exige** [obs: Grep sin más usos].
- El «conflicto contado» de MBID de ADR-0025 L90: **no encontrado en código** [desc: Grep de `mbid_conflict` /
  «conflicto contado» sin resultados; puede estar con otro nombre].

## 3. Lo que implica la UI

- Los prototipos **no** tienen pantalla de merge, duplicados ni rebind [obs: Grep `-i merg|duplicat|rebind` en
  `Melora UI-UX Design/` solo da `support.js:837`, código de soporte del prototipo, no UI]. `ui-map.md` y
  `feature-matrix.md` tampoco lo mencionan [obs].
- La única base es ADR-0011 L321 (`/admin/catalog/...`) y la UI de administración que existe desde M24a/b/c [inf].
- Visible para usuarios hoy: duplicados en búsqueda/biblioteca/artista (ADR-0020 L426, ADR-0025 L175) [obs].

## 4. Tablas que referencian pista / artista / álbum

FK observadas en `MeloraServer/src/melora/migrations/versions/`. **P** = dato privado por usuario.

**`track.id`**
| Tabla | Migración | ON DELETE | Unicidad que puede chocar al repuntar | P |
|---|---|---|---|---|
| `track_like` | 0027:41-70 | RESTRICT | PK `(user_id, track_id)` | P |
| `playlist_item` | 0024:82 | RESTRICT | `uq_playlist_item_position` (no afecta a track) | P |
| `listen` | 0023:80 | RESTRICT | `uq_listen_user_client_listen` (no afecta) | P |
| `lastfm_love_queue` | 0045:177-185 | CASCADE | PK `(user_id, track_id)` | P |
| `lastfm_love_sent` | 0045:222-230 | CASCADE | PK `(user_id, track_id)` | P |
| `lastfm_loved_item` | 0048:99 | CASCADE | PK `(user_id, artist_key, title_key)` | P |
| `mix_item` | 0047:136 | CASCADE | PK `(mix_id, generation, position)` | P |
| `recommendation_item` | 0047:190 | CASCADE | PK `(user_id, surface, position)` | P |
| `bulk_download_item` | 0032:133 | CASCADE | `ux_bulk_download_item_track (bulk_id, track_id, variant_key)` | P |
| `match_resolution` | 0014:72-94 | RESTRICT | `uq_match_resolution_pending_per_track (track_id, requested_by_user_id)` parcial | P (solicitante) |
| `acquisition_job` | 0016:128,226 | CASCADE | `ux_acquisition_job_active_per_variant (track_id, variant_key)` activo | compartido (+ `job_requester` P) |
| `track_recording` | 0011:217-247, 0020:115 | CASCADE | `ux_track_recording_one_per_track`, **`ux_track_recording_video` único** | compartido |
| `track_asset` | 0006:304 | CASCADE | [desc] | compartido |
| `album_track` | 0006:241 | CASCADE | PK `(album_id, track_id)`, `ux_album_track_position` | compartido |
| `track_artist` | 0006:254 | CASCADE | PK `(track_id, artist_id, role)` | compartido |
| `mix_candidate_resolution` | 0047:296 | CASCADE | PK `(artist_key, title_key)` | compartido |
| `track.merged_into_id` | 0006:215 | — | — | compartido |

**`album.id`**: `album_track` (0006:235, CASCADE), `saved_album` (0027:42, RESTRICT, PK `(user_id, album_id)`, **P**),
`listen.context_album_id` (0023:90, SET NULL, **P**), `recommendation_item.album_id` (0047:193, **P**),
`album_provider_ref` (0040:87, CASCADE, PK `(provider, external_id)`).

**`artist.id`**: `album.primary_artist_id` y `track.primary_artist_id` (0006:162,194, RESTRICT), `track_artist`
(0006:260, RESTRICT), `followed_artist` (0027:43, RESTRICT, PK `(user_id, artist_id)`, **P**),
`listen.context_artist_id` (0023:96, SET NULL, **P**), `artist_provider_ref` (0030:62, CASCADE).

**[desc]** Columnas de id **sin FK** que la búsqueda no ve: semillas de radio/mix (`0051_m23c_mixes.py:40-42`,
kinds `track/album/artist`), kinds `album/artist` de `bulk_download_request` (0032:51), `artwork_id` de cada
entidad (0039:143), tablas con SQL crudo (estilo 0035). Hay que inventariarlas antes de especificar.

## 5. Huecos y preguntas para el owner

Recomendaciones = propuesta propia, pendiente de contrastar con Spotify.

1. **[BLOQ] Alcance: ¿pistas solo, o también artistas y álbumes?** A) solo pistas (lo único con columna y reglas
   escritas); B) pistas + artistas (ADR-0025 deja conflictos de MBID esperando); C) las tres. **Recomiendo B en dos
   slices**: pistas primero, artistas después; álbumes no tienen ninguna decisión ni columna.
2. **[BLOQ] Quién decide que dos son el mismo.** A) solo admin, a mano; B) el sistema propone candidatos (misma
   clave exacta, ADR-0020 L149; mismo MBID, ADR-0025) y el admin confirma; C) automático en casos seguros.
   **Recomiendo B**: C contradice ADR-0020 L146 y D-206.
3. **[BLOQ] Ids viejos.** ADR-0001 L284 dice que siguen resolviendo (`TrackAlias`); ADR-0024 L116 dice «fusionada
   ⇒ 404», y el código está partido (unos siguen la cadena, otros filtran `IS NULL`). A) redirigir siempre a la
   superviviente (`merged_into_id` basta, sin `TrackAlias`); B) 404; C) tabla `TrackAlias`. **Recomiendo A**: el
   cliente instalado guarda ids en cola/cachés; `TrackAlias` sobra si `merged_into_id` ya es el alias.
4. **[BLOQ] Reapuntar o resolver al leer.** ADR-0001 manda reescribir lo privado; ADR-0007 (artwork) no reescribe y
   resuelve al leer; ADR-0034 lee el historial siguiendo la cadena. A) reescribir todo lo privado; B) reescribir lo
   único/visible (likes, playlists, saves, follows) y resolver al leer historial, scrobbles, mixes; C) no reescribir
   nada. **Recomiendo B**: los `RESTRICT` (likes, playlist, listen) y las PK por usuario obligan a decidir caso a caso.
5. **[BLOQ] Qué sobrevive del audio y la grabación.** `ux_track_recording_one_per_track` + `video_id` único: si A y
   B tienen grabación y asset, ¿cuál queda? ¿se borra el fichero de la absorbida? ¿y un job activo de A?
   A) la superviviente elegida por el admin conserva lo suyo, lo de A se retira; B) la que tenga audio gana.
   **Recomiendo A** con aviso si A tiene audio y B no.
6. **[BLOQ] Reversibilidad.** ADR-0001 dice «reversibles en la medida de lo posible» y define split. A) merge
   reversible guardando el estado anterior (qué filas privadas eran de A); B) irreversible, el split crea pista
   nueva sin devolver lo privado. **Recomiendo A** solo para lo reescrito, con instantánea en la auditoría.
7. **[BLOQ] Permisos y rol de base.** `catalog.correct` existe sin uso; `track_like` solo tiene
   `SELECT, INSERT, DELETE` (0027:77) y la regla de ADR-0024 §5 usa `ON CONFLICT DO UPDATE`; ADR-0020 L137 deja
   abierto «su propio rol». A) conceder `UPDATE` puntuales a `melora_app`; B) rol/conexión aparte para correcciones.
   **Recomiendo** decidirlo en ADR; inclinación A con columnas acotadas, como 0040:111.
8. **Cadenas.** Pistas toleran 20 saltos (`store.py:166`); artwork comprime caminos. Recomiendo **comprimir** (un
   salto) y añadir `CHECK merged_into_id <> id` + índice a `track`.
9. **Mixes y recomendaciones** (ADR-0014 L509): reescribir o esperar regeneración. Recomiendo esperar y resolver al leer.
10. **Love de Last.fm** tras fusión (ADR-0034 L168): ¿mover `lastfm_love_sent/queue` a B? Recomiendo moverlos con la
    misma regla única que los likes.
11. **Dónde vive la UI** (sin prototipo): Admin del móvil y del escritorio, o solo escritorio. Recomiendo ambos con la
    pantalla mínima: lista de candidatos + comparar + confirmar.
12. **Metadatos de la superviviente**: ¿se queda los de B tal cual o el admin elige campo a campo (título, carátula,
    álbum)? Recomiendo B tal cual en v1.

## 6. Riesgos

- **Privacidad multiusuario.** El merge toca filas privadas de **varios** usuarios a la vez. La UI/API de admin no
  debe mostrar quién tenía likes, playlists o escuchas de A (ADR-0011 L321 solo expone `external_identities`);
  contar «afecta a N usuarios» ya es metadato de actividad [inf]. La auditoría debe registrar el merge, no la lista
  de usuarios afectados en claro. Los avisos en tiempo real tras el merge van **por usuario**, no difundidos.
- **Colisiones de unicidad** en la transacción: PK de `track_like`, `saved_album`, `followed_artist`,
  `lastfm_love_*`, `album_track`, `track_artist`; índices de `track_recording`, `acquisition_job`,
  `match_resolution` pendiente, `bulk_download_item`. Un olvido aborta o, peor, borra en silencio con CASCADE.
- **CASCADE engañoso:** borrar A en vez de marcarla arrastraría jobs, mixes, love-sync de usuarios. El merge no debe
  borrar `track`.
- **Irreversibilidad:** fusionar homónimos (artistas) o versiones distintas sin poder deshacer pierde a qué
  pista dio like cada usuario. ADR-0020 L146: un merge equivocado es peor que un duplicado.
- **Cliente instalado:** ids viejos en colas, caché offline y Liked; si devuelven 404 se rompe la reproducción
  (ver memoria «aditivo no basta si el parser discrimina»).
- **Concurrencia:** un like, una descarga o un job en curso sobre A durante el merge. Necesita bloqueo de ambas
  filas `track` y orden fijo.

## 7. Duplicados medidos en `melora` (orquestador, 2026-11-13, transacción de solo lectura)

Catálogo: 587 pistas, 119 artistas y 15 álbumes. Ninguna pista tiene `merged_into_id`.

**Artistas con el mismo `name_normalized`.** Son 2 casos y siguen el mismo patrón: uno completo y otro vacío.

| Artista | Fila | Referencias de proveedor | Pistas | Álbumes | Seguidores |
|---|---|---|---|---|---|
| Guns N' Roses | `dd4968d3` | `youtube_music` y `musicbrainz:eeb1195b…` | 3 | 0 | 0 |
| Guns N' Roses | `5504667a` | ninguna | 1 | 0 | 0 |
| Wind Rose | `e24741d6` | `youtube_music` y `musicbrainz:592b488d…` | 2 | 0 | 0 |
| Wind Rose | `79c4e150` | ninguna | 1 | 0 | 0 |

Las cuatro filas son del 2026-11-03.

- **Inferido, sin verificar:** las filas sin referencias las creó una vía que no resuelve el artista contra el
  proveedor. Puede ser la importación de Last.fm o la de Spotify.
- D-206 prohíbe unir artistas solo por el nombre. Aquí una de las dos filas no tiene MBID, así que la regla «mismo
  MBID» de ADR-0025 tampoco las detectaría.

**Pistas con el mismo título normalizado y el mismo artista.** Son 2 casos, con metadatos idénticos (`original`,
`unknown`, misma duración, sin ISRC y sin álbum).

| Pista | Fila | Creada | Audio disponible |
|---|---|---|---|
| Avantasia · Lay All Your Love On Me | `e4f28221` | 2026-10-20 | 1 |
| Avantasia · Lay All Your Love On Me | `1ca1729e` | 2026-10-25 | 0 |
| Def Leppard · Pour Some Sugar On Me | `4d56effc` | 2026-11-03 | 0 |
| Def Leppard · Pour Some Sugar On Me | `2e6569a6` | 2026-11-03 | 0 |

No hay pistas iguales bajo artistas distintos con el mismo nombre, ni álbumes duplicados.

**Pendiente de medir antes de especificar:**
- por qué no coincidió su `variant_key`;
- qué datos privados cuelgan de cada fila. Se medirá como recuentos, sin usuarios.
