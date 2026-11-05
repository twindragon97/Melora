# M23c — Save as playlist, Artist, Genre y Radio: inventario de discovery

Fecha: 2026-11-05. Encargo de discovery, sin código. Alcance fijado por **D-303.1** (OQ:4683-4685) y D-303.12 (OQ:4698).

Marcas: **[O]** observado en fichero, **[I]** inferido, **[?]** desconocido. Prefijos de ruta: `M:` = `Melora UI-UX Design/Melora App.dc.html`,
`D:` = `Melora UI-UX Design/Melora App Desktop.dc.html`, `S:` = `MeloraServer/src/melora/`, `C:` = `MeloraClient/lib/`,
`A14` = ADR-0014, `A35`/`A36` = ADR-0035/0036, `G` = `docs/specifications/m23b-generation.md`, `INV` = `docs/discovery/m23-mixes-inventory.md`,
`SP` = `docs/discovery/m23-spotify-mixes.md`, `OQ` = `docs/discovery/open-questions.md`.

Base: el inventario de M23 (`INV`) ya analizó los prototipos completos para mixes; aquí sólo se añade lo de M23c y lo que ha cambiado
con M23b (hecho) y M22b (loved en Liked Songs). No se repite lo decidido.

---

## 1. Qué muestran los prototipos

| Elemento | Móvil | Escritorio | Nota |
|---|---|---|---|
| Tarjeta «Melora radio · Slow Burn · Quieter picks for the evening» | M:1394, en «Made for you» de Home (M:163-169), va a `playlist` | D:1160, misma sección (D:140-146), va a `playlist` | **Única aparición de «Radio» en ambos HTML [O].** Es una **tarjeta de mix periódico en Home**, no un control «Go to radio» |
| Artist mix («<Artista> Mix») | — | — | **0 resultados [O].** Ni tarjeta, ni botón en la página de artista, ni en menús |
| Genre mix | — | — | **0 resultados [O].** Los tiles de Browse (Rock, Metal…, M:1450, D:1136) son géneros de YouTube Music (D-151), no mixes. El tile «Your mix» fue retirado (D-151) |
| «Save as playlist» | — | — | **0 resultados [O]** (también INV:76). Sitio decidido por D-303.12: fila de acciones de la cabecera del mix |
| Fila de acciones de una lista | Play, Shuffle, Download (M:1168, M:1177, M:1185); botones cuadrados de 50 px (M:341-342, citado en C:features/detail/detail_scaffold.dart:102) | Play, Shuffle, Download all (D:873) | Donde iría «Save as playlist» [I] |
| Menú de pista | Hoja «Add to playlist» (M:1355, M:911) | «Open», «Go to artist», «Cancel» (D:879, botón D:696) | **Sin «Go to radio» ni «Start radio» [O]** |
| Página de artista | — | «Similar artists» (D:873) | Sin acción de mix ni de radio [O] |

**Conclusión [O]:** de las cuatro capacidades de M23c, los prototipos sólo dan una tarjeta de Radio en Home, con título creativo y una
promesa de ánimo/hora («Quieter picks for the evening») que A14:290 y A35.1 no contemplan (ya señalado en INV:147). Artist, Genre y
Save as playlist **no tienen referente visual**; su forma sale de D-13, D-303 y A14.

---

## 2. Qué hay ya en el código

### Servidor
- **Tipos de mix:** `_MIX_KINDS = ("daily", "discovery", "deep_cuts")` en S:migrations/versions/0047_mix_generation.py:42, con
  `CHECK ck_mix_kind` (:120). G:311 dice que M23c amplía `_MIX_KINDS` con migración propia [O].
- **Clave de mix:** `UNIQUE (user_id, kind, slot)` (0047:119) y `CHECK` «`daily` slot 1..6, el resto slot = 0» (0047:122). **[I] Hoy
  sólo cabe un mix por tipo fuera de Daily**: varios Artist o Genre mix exigen cambiar esa restricción (migración nueva; 0047 es
  inmutable) o identificarlos por semilla.
- **Sin campo de semilla/título:** la tabla `mix` (G:311) no guarda artista ni etiqueta semilla [O por G; no releído en la migración].
- **Material de Last.fm ya disponible:** `artist.getSimilar` (S:lastfm/artist_graph.py), `artist.getTopTracks` (DM-34),
  `artist.getTopTags` (signal_reader, `tag_coverage`), `tag.getTopTracks` con caché `lastfm_tag_cache`/`lastfm_tag_top_track`
  (G:324-325, S:lastfm/tag_cache_store.py), usado ya por el relleno de Daily/Discovery (S:personalization/tag_fill.py,
  wanted_tags.py, tag_demand.py). A36.12: «El Genre de M23c sigue aparte».
- **Estrategias existentes:** S:personalization/daily.py, discovery.py, deep_cuts.py, ensambladas en batch_plan.py (`DEEP_CUTS`
  :33). **No hay** artist.py, genre.py ni radio.py [O].
- **Rutas de mixes:** sólo lectura, `GET /api/v1/me/mixes` y `/{id}` (S:interfaces/http/routes/mixes.py:48, :128, :150) [O].
- **Playlists (lado escritura, M9):** `POST` playlist (routes/playlists.py:562), `PATCH` (:601), `DELETE` (:647), `POST` ítem (:670),
  `DELETE` ítem (:713), mover (:749). Límites `MAX_ITEMS_PER_PLAYLIST = 10_000`, `MAX_PLAYLISTS_PER_USER = 1_000`
  (S:library/rules.py:16-17), cuerpo de 8 KiB (playlists.py:97), 120 escrituras/min (S:platform/config.py:1651) [O].
- **Procedencia:** `PlaylistOrigin(provider, external_id, imported_at)` (S:library/models.py:33-38), pensado para importaciones
  (0042). **No existe** `created_from_mix_kind` que pide A14:440 [O].
- **Descarga de un mix:** `BulkSourceKind.MIX` (S:acquisition/models.py:247), ya conectada en el cliente (abajo).
- **Contexto de escucha:** `_LISTEN_CONTEXT_KINDS` sin `mix` (0025:37); `playback/models.py:15-17` tiene `ARTIST`, `GENRE` [O]. Sin
  relevancia directa salvo que Radio se lance como contexto de reproducción [I].

### Cliente
- `MixKind { daily, discovery, deepCuts }` y `tryParse` que devuelve `null` en tipos desconocidos (C:data/api/mixes_repository.dart:18-29):
  **un cliente instalado descarta los mixes nuevos sin romperse** [O]. Comentario: «M23c añadirá más» (:5-6).
- `MixSummary` (mixes_repository.dart:32-60): `id`, `kind`, `slot`, `generatedAt`, `itemCount`, `artistNames`, `artwork`. **Sin título
  ni semilla** [O].
- Títulos e insignias por tipo y slot: `mixBadge` / `mixCardTitle(kind, slot)` (C:ui/strings/app_strings.dart:336-347). Las
  insignias «Artist mix», «Genre mix», «Melora radio» que citaba INV:97 **ya no están** [O]. «<Artista> Mix» necesita un nombre del
  servidor [I].
- `mixCoverGradientKey` (C:ui/mix_card.dart:13-16) sólo con los tres tipos [O].
- `MixScreen` (C:features/detail/playlist_screen.dart:440-563): solo lectura, sin «Save as playlist» («sigue oculto hasta M23c», :441).
  Pasa `bulkSource: BulkSourceKind.mix` (:538) [O].
- Hueco para el botón: `DetailScaffold` acepta «botones cuadrados que se añaden tras Shuffle y Download all»
  (C:features/detail/detail_scaffold.dart:278) [O].
- Cadena `playlistSaveAsPlaylist = 'Save as playlist'` (app_strings.dart:518), sin uso [O].
- Menús de pista: `menuActionsFor` (detail_scaffold.dart:1542, desktop_track_menu.dart:33). **Sin acción de Radio** [O]. No hay
  «Coming soon» relacionado con mixes ni radio (los tres «Coming soon» son de descargas, idiomas y Last.fm, app_strings.dart:565,
  :1173, :1310) [O].

---

## 3. Capacidades y clasificación

| # | Capacidad | Evidencia | Clase |
|---|---|---|---|
| 1 | «Save as playlist» en la fila de acciones de la cabecera del mix | D-303.12 · detail_scaffold.dart:278 · app_strings.dart:518 · sin HTML | clear (sitio) |
| 2 | Semántica de guardar: copia editable, sin vínculo vivo, sin descargas, mix sigue solo lectura | A14:436-444 · D-13 · SP:44-45 | clear |
| 3 | Endpoint de guardar (uno en servidor frente a N llamadas del cliente), idempotencia (A14:443, ADR-0011) | Sólo existen POST playlist + POST ítem (playlists.py:562, :670); cuerpo 8 KiB, 120 escrituras/min | missing backend contract |
| 4 | Marcador de procedencia `created_from_mix_kind` | A14:440 · `PlaylistOrigin` es de importaciones (library/models.py:33) | missing backend contract (migración) |
| 5 | Nombre por defecto «tipo + fecha», editable | A14:441 · sin texto concreto | ambiguous, no bloqueante (Q6) |
| 6 | Qué pasa al pulsar dos veces de forma intencionada (segunda copia o aviso) | A14:443 sólo cubre reintentos | ambiguous, no bloqueante (Q5) |
| 7 | Feedback tras guardar (ui-feedback.md: cambio visible o aviso con acción «Open») | `.claude/rules/ui-feedback.md` · sin HTML | ambiguous, no bloqueante (Q5) |
| 8 | Atribución «Powered by Last.fm» en la copia guardada | D-50, D-65 · el mix la lleva (playlist_screen.dart:558) · A14:406 dice que la copia no es dato de Last.fm | ambiguous, no bloqueante (Q7) |
| 9 | La copia sobrevive a desvincular Last.fm (D-66 purga mixes) | A14:406 | clear |
| 10 | Ítems sin audio en la copia | A14:439 · las playlists ya llevan pistas sin audio [I] | clear |
| 11 | Artist mix: estrategia (semilla + similares de un salto) | A14:288 · material en caché (artist_graph, top tracks) | clear (material); **ambiguous** (cuántos, qué artistas, Q2) |
| 12 | Varios mixes del mismo tipo fuera de Daily | `UNIQUE (user_id, kind, slot)` + `slot = 0` (0047:119-123) | missing backend contract — **bloqueante** (depende de Q2/Q3) |
| 13 | Nombre del mix en el cable («AC/DC Mix», «Hard rock Mix») | `MixSummary` sin título/semilla · `mixCardTitle(kind, slot)` | missing backend contract |
| 14 | Diferencia entre un Artist mix y un Daily (Daily ya agrupa por gustos, 1-6, D-303.6) | A14:285, :288 · G:186 | ambiguous — **bloqueante** (Q2) |
| 15 | Genre mix: etiquetas de artistas top por `count` → `tag.getTopTracks` | A14:289 · A35.2 · caché ya existe (G:324-325) | clear (material); **ambiguous** (cuántos, Q3) |
| 16 | Higiene de etiquetas de Last.fm como título («seen live», «favorites», «80s») | `[?]` sin medir; A36.12 usa etiquetas sólo como relleno, sin título | ambiguous — **bloqueante** (Q3) |
| 17 | Genre mix frente a géneros de Browse (YouTube Music) | D-151 · M:1450, D:1136 | clear (independientes) |
| 18 | Radio como mix periódico en Home, sembrado por el sistema | M:1394 · D:1160 · A14:290, A14:379 (24 h) · A35.1 (por artista) | ambiguous — **bloqueante** (Q1) |
| 19 | Radio bajo demanda desde pista/artista/álbum («Go to radio») | Sin control en HTML · INV:55 (#33) · UI-Q11 (OQ:1049) · SP:24, SP:91 | future / unsupported — **bloqueante** decidirlo (Q1): cambia navegación, datos y API |
| 20 | Radio por pista (`track.getSimilar`) | Descartado por A35.1 (vacío en pistas recientes) | unsupported (decidido) |
| 21 | Título y subtítulo de la tarjeta de Radio («Slow Burn», «Quieter picks for the evening») | M:1394 · INV:147 · D-303.6 eligió nombres fijos tipo Spotify | ambiguous, no bloqueante (Q4); recomendación ya implícita |
| 22 | Cuántas tarjetas en Home con todos los tipos (hasta 6 Daily + Discovery + Deep Cuts + N Artist + N Genre + Radio) | D-303.8 (todas, sólo en Home) · M:163 carrusel · D:140 rejilla | ambiguous — **bloqueante** (Q4): cambia navegación si hace falta un hub |
| 23 | Readiness por estrategia: `genre` exige `tag_coverage` (dura), `radio` `expandability`+`explicit_preference`, `artist` ≥1 semilla | A14:288-290 | clear |
| 24 | Obsolescencia: `artist` 7 d, `genre` 7 d, `radio` 24 h | A14:379 | clear (salvo Q1) |
| 25 | Presupuesto de resoluciones de YouTube Music con más tipos | A36 (cubeta de instancia) · G · improvements §45 (topes por artista) | ambiguous para el arquitecto: medir antes de diseñar |
| 26 | Autoplay/radio al acabar un contexto | docs/improvements.md:69 | future |
| 27 | «No me gusta» dentro de un mix | improvements §41 · D-303.11 | future (fuera de M23c) |
| 28 | Liked Songs (con loved de M22b) como señal de Artist/Radio | A14:290 (`explicit_preference`) · D-321 | clear (ya es señal) |

---

## 4. Preguntas para el owner

Spotify se cita desde `SP`, que distingue fuente oficial [O] y terceros [T-b]. Las marcadas **[investigar Spotify]** necesitan que
otro agente con web lo compruebe antes de presentarlas (regla `look-at-spotify-first.md`).

### Bloqueantes

**Q1. ¿Qué es «Radio» en M23c?** [investigar Spotify] El prototipo sólo muestra una tarjeta en Home (M:1394, D:1160) y A14:290 la
define como mix periódico; Spotify Radio se lanza bajo demanda desde una canción, artista o álbum y se puede guardar (SP:24, SP:44).
A35.1 fija el material (similares del artista semilla) pero no **quién elige la semilla**.
- **Recomendado: A.** Mix periódico en Home, como el prototipo y A14: semilla elegida por el sistema entre los artistas con más
  peso reciente, distinta de la anterior; se renueva a las 24 h. «Go to radio» desde menús queda como decisión aparte y `future`.
- B. Radio bajo demanda, como Spotify: acción nueva en el menú de pista y en la página de artista (no existe en HTML), mix efímero
  o guardable, sin tarjeta fija en Home. Cambia navegación, añade ruta `POST` y semilla por petición; sí funcionaría sin historial.
- C. Las dos: tarjeta periódica y acción bajo demanda (lo más caro; es más de una entrega).

**Q2. ¿Cuántos Artist mix y de qué artistas?** [investigar Spotify] Daily ya agrupa por gustos (1-6). Spotify ofrece «varios» mixes
de artista sin número (SP:23).
- **Recomendado: A.** Hasta 3, de los artistas con más peso del periodo corto que tengan grafo, título «<Artista> Mix»; un artista
  no se repite como semilla en dos Artist mix. Tope configurable.
- B. Uno solo, el artista dominante.
- C. Uno por cada artista seguido (D-12), con tope.

**Q3. ¿Cuántos Genre mix y cómo se nombran?** [investigar Spotify] Las etiquetas de Last.fm son libres; algunas no son géneros
(«seen live», «favorites») [?, sin medir con la cuenta del owner].
- **Recomendado: A.** Hasta 3, de las etiquetas con más `Σ count · peso` que pasen una lista de exclusión de etiquetas no musicales,
  título «<Etiqueta> Mix» con mayúscula inicial. Medir antes con un script del owner (como M22/M23) qué etiquetas salen.
- B. Uno solo, la etiqueta dominante.
- C. Sólo etiquetas que coincidan con una lista cerrada de géneros (más limpio, pierde etiquetas legítimas).

**Q4. ¿Cómo se ordenan y caben en Home todas las tarjetas?** [investigar Spotify] D-303.8 dice «todas, sólo en Home»; con M23c
pueden ser 12-15.
- **Recomendado: A.** Una sola fila «Made for you» con orden fijo por tipo (Daily, Discovery, Radio, Artist, Genre, Deep Cuts),
  carrusel en móvil y rejilla en escritorio, sin tope. Nombres fijos como D-303.6 (fuera «Slow Burn» y su promesa de ánimo).
- B. Filas separadas por familia («Your mixes», «Artist mixes», «Genre mixes»), como hace Spotify en su hub [?].
- C. Tope visible y un «Show all» a una página «Made For You» (pantalla nueva, no está en HTML).

### No bloqueantes

**Q5. Pulsar «Save as playlist» otra vez y qué se ve al guardar.** [investigar Spotify]
- **Recomendado: A.** Cada pulsación intencionada crea otra copia (el mix puede haber cambiado); los reintentos de red no, por la
  idempotencia de A14:443. Al guardar, el botón confirma en el sitio y sale un aviso con «Open» a la playlist nueva (ui-feedback §2).
- B. Si ya hay una copia de esta generación del mix, el botón pasa a «Saved» y no crea otra.

**Q6. Nombre por defecto.**
- **Recomendado: A.** El título del mix y la fecha corta: «Discovery Mix · Nov 5», editable después desde la playlist.
- B. Preguntar el nombre en un diálogo antes de crear.

**Q7. ¿Lleva la copia «Powered by Last.fm»?**
- **Recomendado: A.** No: A14:406 la trata como dato de Melora, y es una playlist normal. Revisar con el texto de D-50/D-65.
- B. Sí, como nota de procedencia («Saved from Discovery Mix»), que es lo que pide `created_from_mix_kind` (A14:440).

---

## 5. Para el arquitecto, no para el owner
- Ruta de guardar: `POST /me/mixes/{id}/save` en servidor (atómica, idempotente, sin el límite de 8 KiB del cuerpo) frente a crear y
  añadir N ítems desde el cliente (25 ítems × 120 escrituras/min y sin atomicidad).
- Mecanismo de idempotencia de ADR-0011 aplicado aquí; y si se guarda la `generation` del mix en la procedencia.
- Migración: ampliar `_MIX_KINDS`, rehacer `ck_mix_slot_matches_kind`/`uq_mix_user_kind_slot` para varios Artist/Genre, columnas de
  semilla (`seed_artist_key`/`seed_tag_key` y nombre), y procedencia en `playlist`.
- Contrato de cable: `title` o `seed_name` en `MixSummary` (aditivo; el parser actual descarta `kind` desconocidos, ver
  memoria «aditivo no basta si el parser discrimina»: el discriminador es `kind`, comprobar que no hay otro).
- Presupuesto: con 3+3+1 mixes nuevos, medir el coste en resoluciones contra la cubeta de A36 y los restos de improvements §45
  (tope por artista sólo en `append`, `tag_demand` en mixes llenos).
- Si Radio se lanza como contexto de reproducción (Q1-B), `_LISTEN_CONTEXT_KINDS` no tiene `mix` ni `radio` (0025:37).

## 6. Riesgos
- **Q1 decide el tamaño de M23c**: la opción B o C añade navegación nueva sin referente visual.
- Varios mixes por tipo tocan la restricción única de 0047: migración nueva y cambio en el publicador (`mix_publisher_store.py`).
- Etiquetas de Last.fm sin medir: un Genre mix con título «seen live» sería un fallo visible.
- Catálogo pequeño del owner: más tipos compiten por las mismas resoluciones (INV:144); Deep Cuts ya se repite (improvements §45).
- Cliente instalado antiguo: los tipos nuevos desaparecen en silencio (correcto, pero el owner podría verlo como fallo si prueba con
  una build vieja).

---

## 6. Medición de etiquetas reales (orquestador, 2026-11-05, SELECT sobre `melora`)

`lastfm_artist_tag`: 200 filas, **20 artistas, 95 etiquetas distintas**. Las 60 de más peso (suma de `weight`) muestran
que un filtro de géneros tiene que lidiar con:

- **Géneros válidos y dominantes:** Power metal (1239, 13 artistas), heavy metal, symphonic metal, hard rock, metal,
  metalcore, post-hardcore, industrial metal, rock, speed metal, Gothic Metal, classic rock, melodic metal…
- **Nacionalidad o país** (que no son géneros): german (181, 7), swedish, australian, finnish, Scottish, british, Sweden,
  germany, finland, switzerland.
- **Décadas:** 80s.
- **Etiquetas de broma o personales:** rickroll (32), best act ever.
- **Voz o formación:** male vocalists, Female fronted metal.
- **Variantes de la misma etiqueta:** «Neue Deutsche Haerte» frente a «neue deutsche härte», «Progressive» frente a
  «Progressive rock», mayúsculas distintas.
- **Subgéneros muy cercanos:** Power metal, symphonic power metal, Extreme/Epic/Melodic Power Metal. Si cada uno saliera como
  mix aparte, serían casi el mismo.

Consecuencia para el diseño: hace falta una lista permitida o una denegada con categorías (país, década, voz, personal),
normalizar las etiquetas (minúsculas, sin acentos ni guiones) y no publicar dos Genre mix cuyas pistas se solapen mucho. Con
20 artistas, ese catálogo daría de forma realista unos 3-4 Genre mix, no 6.

## 7. S0 · Medición de Genre mix con el vocabulario real (orquestador, 2026-11-05)

Script `scratchpad/genre_measure.py` sobre `lastfm_artist_tag` (SELECT en `melora`), con `canonical_genre` de S4 (`8a5095bc`),
mínimo de 2 artistas y Jaccard de artistas 0,6, como en S5 (`8c8dd18c`). Es una aproximación: todos los artistas pesan igual
y la puntuación es la suma de `weight` de la etiqueta; el selector real pondera por `peso(a)` del perfil.

- 20 artistas, 63 géneros canónicos y 22 con 2 o más artistas.
- **Los 3 primeros que quedan (el tope por defecto):** Power metal (13 artistas), hard rock (3) y metalcore (2). Les siguen
  symphonic power metal, industrial metal, rock y speed metal, así que subir el tope a 6 tiene material.
- **Absorbidos por Jaccard ≥ 0,6:**
  - heavy metal, symphonic metal y metal, por Power metal;
  - post-hardcore y electronic, por metalcore;
  - classic rock y rock and roll, por hard rock;
  - industrial, por industrial metal.
- **Rechazadas por el vocabulario:** todas las de país, «80s», «rickroll», «best act ever», las de voz y «Progressive» a secas.

Conclusión: el temor de S5 de que «metal» se comiera a todos no se cumple, porque gana el de más puntuación (Power metal). Con
los valores por defecto saldrían 3 Genre mix distintos entre sí. La latencia de una radio fría queda por medir cuando exista S11.
