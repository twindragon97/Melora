# M10 — Likes, álbumes guardados y follows: discovery

> **Lo que falta (el agente se quedó sin turnos; el orquestador le pidió escribir con lo leído):**
> 1. **No se leyeron** los menús de fila del prototipo (móvil `sheetRows` L833/L1434, escritorio
>    clic derecho) ni el texto completo de ADR-0011 §10.6 (L455-470), ADR-0001 L280-295,
>    ADR-0009 L240-250 ni `docs/specifications/m9-playlists.md` (sólo se vieron sus L236 y L663 por `grep`).
> 2. **No se leyeron** `desktop_library_screen.dart` (pestañas Albums/Artists, L340-400),
>    `library_index_screens.dart` L290-370 (índices Albums/Artists), `downloads_screen.dart` L141,
>    `queue_screen.dart` L245-310, `desktop_now_playing_panel.dart`, `PlaylistsController`.
> 3. **No se comprobó en ejecución** T1 (corazón del reproductor sobre una pista real): el
>    comportamiento descrito en §3.2 es **inferido** de la lectura del código.
> 4. **No se buscó** en `docs/specifications/` más que «resumen/contadores»; puede haber
>    menciones a likes en `m6-catalog.md` §6.5 y `m7-search.md` que no se citan.
> 5. `docs/discovery/library-saves-research.md` (investigación de Spotify en paralelo) **no se
>    leyó**: todas las preguntas marcadas **[Spotify]** dependen de él.

Fecha: 2026-10-17. Autor: `product-discovery` (Opus 5.5). Sin código.
Convención: **O** = observado (con cita) · **I** = inferido · **?** = desconocido.
Bloqueante = cambia navegación, datos, permisos o comportamiento.
Abreviaturas: **M** = `Melora UI-UX Design/Melora App.dc.html`, **D** = `Melora App Desktop.dc.html`,
**TR** = `TrackRow.dc.html`.

---

## 1. Qué es M10 según lo ya decidido

| Fuente | Qué atribuye a M10 |
|---|---|
| D-12 (open-questions L154-158) | Follow / Unfollow, **sección de artistas seguidos**, señal para recomendaciones; privado; lanzamientos y avisos fuera de v1 |
| D-18 (L222-229) | Índices Playlists/Álbumes/Artistas con orden recientes, alfabético y **por artista**; «Guardar álbum» / «Quitar de biblioteca» **explícito** en la página del álbum; un like **no** guarda el álbum; «Recently added» = lo que el usuario añadió |
| D-38 (L384-389) | Like **sin audio**; no descarga; en Liked Songs las pistas sin audio se marcan pendientes; «Auto-download liked songs» futuro, apagado por defecto |
| D-03 (L44-51) | Contadores de Your library son del usuario; «Albums 186» del prototipo no aplica |
| D-99 (L1301-1307) | Follow artist y Save album **deshabilitados** sobre entidades reales hasta M10 |
| D-165 (L3522-3525) | «Catalogue» se retira **cuando la biblioteca tenga guardados (M10)** |
| D-166 (L3527-3530) | Liked/Albums/Artists salen con 0 y su vacío; no mezclar atrezo con real |
| `m8-library.md` §2.1 L100-105, L142-146 | Endpoint de **resumen de biblioteca** nace con su primer productor; `LibrarySort` «por artista» va con M10; «Your plays»/«Added» candidatos baratos para M10 |
| `m9-playlists.md` L236, L663 | M9 **no** creó el endpoint de resumen: «Endpoint de resumen de biblioteca: M10» |

**Fuera de M10 (O):** sincronización con loved de Last.fm (D-44; M21/M22 según plan, ADR-0012
§7-8), recomendaciones (D-13/D-14, M23), «Auto-download liked songs» (D-38), avisos de
lanzamientos (D-12), copias offline (D-04).

---

## 2. Inventario de los prototipos

### 2.1 Like de pista

| # | Elemento | Móvil | Escritorio | Notas |
|---|---|---|---|---|
| P1 | Indicador en fila | **Punto rosa** junto al título si `isFav`, **no es botón** (TR L29-31; M L1131) | **Botón ♥/♡** en cada fila, `aria-label="Like"` (D L195 Home quick picks, L285 búsqueda, L506 detalle, L601 Biblioteca lista); `onFav` con `stopPropagation` (D L1001-1007, L1045-1046) | **O.** Diferencia fuerte: en móvil la fila sólo *muestra* el like |
| P2 | Mini-reproductor | Botón Favorite (M L700, dentro de `showMini` L692) | — (no hay mini; la barra hace ese papel) | O |
| P3 | Reproductor completo / barra | Botón Favorite 48 px (M L739) | Barra de reproducción ♥ (D L770); panel Now playing ♥ 36 px (D L686, `panelIsNow` L675) | O |
| P4 | Toast | «Added to your Liked Songs» / «Removed from Liked Songs» (M L914; es L979) | «Added to your liked songs» / «Removed from liked songs» (D L882; es L909) | O. Mayúsculas distintas entre shells |
| P5 | Estado | Lista `fav` de ids, semilla `['black','puppets']` (M L1039; D L921); toggle añade **al final** (`concat`, M L1109; D L1005) | igual | **I:** el prototipo ordena Liked por *orden de like ascendente* (más antiguo arriba). Spotify muestra por defecto lo más reciente arriba **[Spotify]** |
| P6 | Like en filas externas | M: `resultsExternal` usan `row()` con `isFav` (M L1452) → el punto aparecería | D: filas de búsqueda llevan ♥ (D L285) | **I:** el prototipo no distingue local/externo para el like |
| P7 | Like sin audio | `toggleFav` no mira el estado de descarga (M L1106-1111) | igual (D L1001-1007) | O; coherente con D-38 |

### 2.2 Liked Songs (pantalla / pestaña)

| # | Elemento | Móvil | Escritorio |
|---|---|---|---|
| P8 | Acceso | Fila del hub «Liked songs» con icono ♥ y subtítulo `N songs` (M L1458) → pantalla `favorites` (lista, M L1156, L1189-1193) | Pestaña «Liked songs» en Your library (D L875, L1092, L1096-1097); **no** hay entrada en el sidebar (D L1143, L1150-1154) |
| P9 | Cabecera | Atrás + título + insignia «Only you can see this» (M L431-438, L1190) | Título «Your library» + «private to you» (D L548-549); la pestaña no tiene cabecera propia |
| P10 | Vacío | ♡ + «No liked songs yet» / «Tap the heart on any track and it lands here.» + botón Discover → Home (M L439-446, L933, L1191) | **? no hay vacío** en la pestaña (D L574-610 no tiene `sc-if` de vacío) |
| P11 | Filas | Un solo grupo sin etiqueta, filas con álbum (`showAlbum: true`) (M L1192) | Un grupo sin etiqueta, fila de tabla `1fr 200px 150px 60px 44px` (D L583) |
| P12 | Acciones de lista | **Ninguna**: sin Play, Shuffle ni Download all (M L429-457) | Ninguna (D L545-610) |
| P13 | Contador | Sólo en el subtítulo del hub (M L1458) | **? no hay contador** visible en la pestaña |
| P14 | Orden / filtro | **Ninguno** | Ninguno |

### 2.3 Guardar álbum

| # | Elemento | Observado |
|---|---|---|
| P15 | Botón en el hero | **No existe** en ninguno de los dos prototipos. Hero de detalle: Play, Shuffle, Download all (M L339-343; D L435-439). **O.** El botón actual del cliente lo añadió D-18 |
| P16 | Albums en Your library | M: fila «Albums · 186 albums» que abre **un álbum** (`go('album')`, M L1461) — D-03 dice que 186 no aplica, D-18 que abre un índice. D: pestaña Albums con rejilla de tarjetas de álbum (D L1092-1095, L557-572) |
| P17 | «Recently added» | M: rejilla 2 col. de 4 álbumes (M L414-425, L1464) | D: no existe |
| P18 | Contador | M L1461 «186 albums»; D sin contador. Profile «12,480 tracks» (M L929) y `serverStats` (M L1465, D L1183) son cifras de **instancia** |

### 2.4 Seguir artista

| # | Elemento | Observado |
|---|---|---|
| P19 | Botón Follow | **No existe** en los prototipos (mismo hero, M L339-343; D L435-439). Lo añadió D-12 |
| P20 | Meta del hero | «1.4M monthly listeners» (M L1173; D L1077) — retirado por D-32/D-99 |
| P21 | Artists en Your library | M: fila «Artists · 92 artists» que abre **un artista** (M L1462). D: pestaña Artists, rejilla circular con subtítulo «N albums» (D L1093-1094) |
| P22 | Seguidos en Home / sidebar | **No hay** (M L140-204 secciones de Home; D L1143-1165) |
| P23 | Notificación «New release from artists you follow» | M L944 — fuera de v1 (D-12) |

### 2.5 Otros sitios que hablan de likes

| # | Observado |
|---|---|
| P24 | Ajustes: «Auto-download liked songs» (M L1488; D L1186) — futuro (D-38) |
| P25 | Privacy/Offline: «Keep liked songs on the phone» (M L1260) — fuera de v1 (D-04) |
| P26 | Last.fm: «Your loved tracks in sync» (M L1499) — D-44, no M10 |
| P27 | Home escritorio: «shortcuts» son **álbumes** (`card(id)` → álbum, D L1157, L122-132); **no** incluye Liked songs |

### 2.6 Diferencias móvil / escritorio que importan

1. **El corazón en la fila sólo es pulsable en escritorio** (P1). En móvil se da like desde el
   reproductor, mini-reproductor y (I, no comprobado) el menú `⋯` de D-11.
2. Liked Songs es **pantalla** en móvil y **pestaña** en escritorio (P8), con vacío sólo en móvil (P10).
3. Albums/Artists: **filas que abren una entidad** en móvil (defecto del prototipo, ya corregido
   por D-18) frente a **pestañas con rejilla** en escritorio (P16, P21).
4. «Recently added» sólo en móvil (P17).

---

## 3. Estado actual

### 3.1 Cliente

| Pieza | Estado | Cita |
|---|---|---|
| `LibraryState` | Tres `Set<String>`: `likedTrackIds`, `savedAlbumIds`, `followedArtistIds`, **sin semilla** (D-166). En memoria, no persiste | `lib/state/library_controller.dart` L16-24, L69-74 |
| Mutadores | `toggleLike`, `toggleSavedAlbum`, `toggleFollowedArtist` (local, sin red); contadores derivados de los sets | `library_controller.dart` L83-111 |
| `TrackUserState(isLiked)` | Modelo hermano mapeado de `user_state.is_liked` del servidor | `lib/domain/user_state.dart` L10-23; `data/api/catalog_responses.dart` L363-376; `server_catalog_controller.dart` L195 |
| Acciones de fila | `trackActionsFor` ofrece `like/unlike` **siempre**, sin mirar disponibilidad | `lib/domain/track_list.dart` L391-408 |
| Filas reales del servidor | Recortadas a `_servedTrackActions = {download, cancelDownload}` → **no** ofrecen like | `server_catalog_controller.dart` L434-450 |
| Corazón de fila de escritorio | `showLikeHeart` (defecto `true`); `false` en filas del proveedor | `ui/track_table_row.dart` L94-97, L328-350; `detail_desktop.dart` L103; `desktop_search_screen.dart` L627 |
| Acción like en detalle | Llama a `toggleLike` local + toast | `features/detail/detail_scaffold.dart` L846-850 |
| **Corazón del reproductor** | Mini-reproductor, reproductor, barra y panel **activos**, escriben `toggleLike(track.id)` en el estado local **para cualquier pista que suene**, incluida una real | `features/shell/mobile_shell.dart` L285-358 (sin toast); `features/player/player_screen.dart` L87-221; `features/shell/desktop_playback_bar.dart` L54, L453-475; `desktop_now_playing_panel.dart` L44, L100 |
| Liked Songs | Construye filas con `buildTrackListItems` del **catálogo simulado**, que **omite** ids desconocidos | `features/library/library_index_screens.dart` L471-505; `state/catalog_controller.dart` L160-166 |
| Save album (simulado) | Botón activo, alterna local | `features/detail/album_screen.dart` L49-91 |
| Follow (simulado) | Botón activo, alterna local | `features/detail/artist_screen.dart` L64-119 |
| Save album / Follow (real) | `onPressed: null` + motivo (D-99) | `features/catalog/catalog_album_screen.dart` L161-167; `catalog_artist_screen.dart` L117-123 |
| Hub móvil | Liked (`likedTrackCount`), Playlists (real, `playlistsControllerProvider`), Albums, Artists, **Catalogue** (D-165) | `features/library/library_hub_screen.dart` L116-165 |
| Home escritorio | Shortcuts = tile **Liked songs** + playlists reales + álbumes guardados (desviación del prototipo P27; origen **?**) | `features/home/desktop_home_screen.dart` L232-283 |
| Perfil | «Listener since … · N» usa `likedTrackCount` en lugar de las «12,480 tracks» de la instancia | `features/profile/profile_screen.dart` L76, L215-255; `desktop_settings_screen.dart` L180-183 |

### 3.2 Defecto observado/inferido que M10 hereda (T1)

**I (no ejecutado).** Desde M17/M18 suena audio real. El corazón del reproductor (§3.1) mete el
id **real** en `likedTrackIds` local. Consecuencias inferidas: el contador del hub y del perfil
sube a 1, pero **Liked Songs sale vacía** porque el catálogo simulado no conoce ese id
(`catalog_controller.dart` L160-166); y se pierde al reiniciar. Es exactamente el caso que D-99
prohibió para Follow/Save («un identificador real en un almacén de mentira») y que no se aplicó
al like. **Hay que verificarlo en ejecución** antes de especificar.

### 3.3 Servidor

| Pieza | Estado | Cita |
|---|---|---|
| Tablas de likes/saves/follows | **No existen** (ningún resultado de `like|follow|saved_album` en `src` salvo los de abajo) | `grep` sobre `MeloraServer/src` |
| `user_state` | Fijo `{is_liked: False, in_library: False, added_at: None}` | `interfaces/http/track_row.py` L373-377 |
| Acción `like` | Sólo en `AVAILABLE` | `track_row.py` L190 |
| Permiso de `like` | `library.manage.own` | `track_row.py` L227 |
| `SERVED_ACTIONS` | `{download, cancel_own_request, play, add_to_playlist}` — **sin `like`** | `track_row.py` L170-172 |
| Tipo de lista `liked_songs` | Previsto en el contrato; mismo tipo de fila que playlist/álbum | ADR-0011 L386; `routes/catalog.py` L271-278 |

### 3.4 ADR y especificaciones que ya hablan del tema

| Documento | Qué fija |
|---|---|
| ADR-0001 L284, L290 | El merge de pistas reescribe likes «respetando restricciones de unicidad»; **los likes siguen siendo relación única** (la excepción de ADR-0023 es sólo para playlists) |
| ADR-0003 L73, L88 | Módulo **Library** posee likes, álbumes guardados, follows, y el contenido/orden de Liked songs y álbumes guardados |
| ADR-0003 L148; ADR-0012 L222-241, L398 | Loved de Last.fm → `liked = true`; anti-bucles; desvincular **no** borra likes |
| ADR-0004 L67, L81, L111, L380 | Likes, álbumes guardados y follows son `UserPrivateState` por usuario |
| ADR-0005 L686, L700 | `source_kind = liked` para lotes; `AVAILABLE` no implica like |
| ADR-0006 L156 | Borrar usuario borra likes, álbumes guardados y follows |
| ADR-0007 L192, L298 | Like/álbum guardado/follow referencian artwork; Liked songs sin descargar deben tener carátula |
| ADR-0009 L94, L247 | Eventos de estado (no «+1 like»); `library.changed` con `scope` `likes|saved_albums|follows` |
| ADR-0011 L322-325, L425-430 | `user_state {is_liked, added_at, in_library}`; D-38 = `metadata_only` + `is_liked: true` es legal |
| ADR-0011 L462 | **Tabla de acciones: `like` sólo en `available`** — contradice D-38 (ver Q1) |
| ADR-0014 L221-223, L300-303, L387 | Likes y follows como señales; **no** disparan regeneración de mixes |

---

## 4. Clasificación de capacidades

| ID | Capacidad | Clase | Motivo |
|---|---|---|---|
| C1 | Like / unlike de una pista del catálogo del servidor | **missing backend contract** | No hay tabla ni endpoint; acción no servida |
| C2 | Like de una pista **sin audio** | **ambiguous** | D-38 dice sí; ADR-0011 L462 y `track_row.py` L190 dicen sólo `AVAILABLE` (Q1) |
| C3 | Like de un **resultado externo** de YouTube Music | **ambiguous** | Prototipo no distingue (P6); cliente lo oculta (`showLikeHeart: false`); D-178 lo negó para playlists (Q4) |
| C4 | Pantalla/pestaña Liked Songs real | **missing backend contract** | Lista `liked_songs` prevista (ADR-0011 L386) sin endpoint |
| C5 | Orden de Liked Songs | **ambiguous** | Prototipo añade al final (P5); D-18 no habla de Liked (Q3) |
| C6 | Acciones de lista en Liked (Play/Shuffle) | **ambiguous** | Prototipo no tiene (P12) (Q3) |
| C7 | Save / unsave album | **missing backend contract** | D-18 claro en producto; sin datos |
| C8 | Índice Albums (orden recientes/A-Z/artista) | **clear** (producto) + **missing backend contract** | D-18 |
| C9 | Follow / unfollow artista | **missing backend contract** | D-12 claro en producto |
| C10 | Índice Artists | **clear** + **missing backend contract** | D-12, D-18; qué muestra la tarjeta (Q7) |
| C11 | Resumen de biblioteca (contadores) | **missing backend contract** | `m8-library.md` §2.1, `m9-playlists.md` L663 (Q6) |
| C12 | `user_state` real en todas las filas | **missing backend contract** | `track_row.py` L373-377 |
| C13 | `in_library` y `added_at` | **ambiguous** | Qué significa `in_library` tras D-164 / D-18 (Q8) |
| C14 | Retirar «Catalogue» | **ambiguous** | D-165 dice «cuando haya guardados», no el criterio (Q5) |
| C15 | «Recently added» del hub móvil | **ambiguous** | D-18: lo añadido por el usuario; ¿qué tipos? (Q9) |
| C16 | Sincronización entre dispositivos | **clear** por analogía (D-182: al abrir) / **future** SSE (ADR-0009 `library.changed`) | (Q11) |
| C17 | Efectos en Home | **ambiguous** | Shortcuts del cliente difieren del prototipo (Q10) |
| C18 | Like → Love en Last.fm | **future** | D-44, ADR-0012 |
| C19 | «Auto-download liked songs» | **future** | D-38 |
| C20 | Avisos de lanzamientos de seguidos | **future** | D-12 |
| C21 | Descargar Liked Songs en lote | **future** | ADR-0005 L686, M14 |
| C22 | Like en el menú de fila del móvil | **? sin comprobar** | Menú `⋯` no leído (§0 punto 1) |
| C23 | «Your plays» / «Added» del panel Now playing | **future / candidato** | `m8-library.md` L144-146 |

---

## 5. Preguntas

**[Spotify]** = se decide con `docs/discovery/library-saves-research.md`; no responder sin él.
Todas las marcadas **B** son bloqueantes.

**Q1 (B, datos/comportamiento) — ¿Like de pistas sin audio, y en qué filas?**
D-38 dice sí; ADR-0011 L462 y `track_row.py` L190 sólo lo anuncian en `AVAILABLE`. Mismo
conflicto que M9 resolvió para playlists con D-177.
- (a) **Recomendada:** `like` en **todas** las disponibilidades de una pista del catálogo
  (como `add_to_playlist` tras D-177), enmendando ADR-0011 L462.
- (b) Sólo `AVAILABLE` (contradice D-38; hay que revocarla).

**Q2 (B, datos/navegación) — ¿Liked Songs es una playlist especial o una lista aparte?** [Spotify parcial]
ADR-0003 L88 y ADR-0011 L386 ya la tratan como **lista propia de Library** (`kind: liked_songs`),
no como playlist; ADR-0001 exige unicidad para likes y ADR-0023 permite duplicados en playlists.
- (a) **Recomendada:** relación `(user_id, track_id)` única con `liked_at`; la pantalla se sirve
  como `TrackList kind=liked_songs`. No aparece en la lista de playlists, no se renombra, no se borra.
- (b) Una playlist con bandera de sistema (arrastra duplicados, reordenar, borrado blando de D-180,
  y salir en «Add to playlist»: todo eso habría que prohibirlo caso a caso).

**Q3 (B, comportamiento) — Orden, vistas y acciones de Liked Songs.** [Spotify]
Prototipo: orden de like ascendente (P5), sin Play/Shuffle (P12), sin filtro (P14).
- (a) **Recomendada:** más reciente arriba por defecto; vistas locales como D-176/D-184
  (título, artista, álbum, fecha); añadir Play y Shuffle como en las playlists de M9 (desviación a enseñar).
- (b) Copiar el prototipo tal cual (orden de inserción, sin acciones).
- Subpregunta: ¿se puede reordenar a mano? Recomendación: **no** (Spotify no lo permite, a confirmar).

**Q4 (B, datos/permisos) — ¿Like desde resultados externos de YouTube Music?** [Spotify no aplica; mirar YouTube Music]
D-178 dijo «primero Download» para playlists; dar like a un externo obligaría a dar de alta la
pista en el catálogo (identidad, D-142) y D-150 lo haría visible como externo para otros.
- (a) **Recomendada:** igual que D-178: no hay corazón en externos; para dar like, primero Download.
- (b) Like da de alta la pista sin audio (como hace Last.fm loved en D-44); más trabajo y toca D-150.

**Q5 (B, navegación) — ¿Cuándo y cómo se retira «Catalogue»?** D-165 dice «cuando la biblioteca tenga guardados».
- (a) **Recomendada:** se retira en M10 en las dos shells, sin condición por usuario; el usuario
  explora por búsqueda y por las páginas de artista/álbum.
- (b) Se retira sólo cuando el usuario tiene al menos un guardado (navegación que cambia por usuario).
- (c) Se mantiene hasta que exista Home real (M23).
- Riesgo: sin Catalogue, ¿cómo llega un usuario nuevo a un álbum para guardarlo si no sabe qué buscar? (pregunta al owner).

**Q6 (B, datos) — Qué cuenta y devuelve el resumen de biblioteca.**
- (a) **Recomendada:** `GET /me/library/summary` con `liked_tracks`, `playlists`, `saved_albums`,
  `followed_artists` (sin historial), del propio usuario; el cliente deja de derivar contadores
  de sets locales.
- (b) Contadores dentro de cada listado (sin endpoint propio).
- Subpreguntas: ¿Liked cuenta las pistas sin audio? (recomendado: sí, D-38). ¿Playlists cuenta las
  borradas en papelera (D-180)? (recomendado: no). ¿El perfil sigue mostrando liked en lugar de las
  pistas de la instancia (§3.1, Perfil)? → owner.

**Q7 (B, datos) — Follow de artistas sin canciones en el servidor, y qué se ve en la tarjeta.** [Spotify]
- (a) **Recomendada:** sólo se sigue a un artista del catálogo del servidor (tenga o no audio);
  la tarjeta muestra nombre e «N albums» del servidor (D L1094), sin «monthly listeners» (D-99).
- (b) Permitir seguir artistas sólo existentes en YouTube Music (exige alta de artista).
- Subpregunta: ¿seguir un artista añade algo a Home o a Liked? Recomendado: no (D-12 sólo lo usa como señal).

**Q8 (B, contrato) — Significado de `user_state.in_library` y `added_at`.**
ADR-0011 los prevé; D-164 dice que descargar no mete en biblioteca; D-18 que un like no guarda el álbum.
- (a) **Recomendada:** `in_library` = la pista está en Liked **o** en alguna playlist del usuario;
  `added_at` = fecha de like (en filas de Liked) o de alta en la playlist (en filas de playlist).
- (b) Retirar `in_library` del contrato por ambiguo (enmienda de ADR-0011).

**Q9 (comportamiento) — «Recently added» del hub móvil.** [Spotify]
- (a) **Recomendada:** mezcla de álbumes guardados, artistas seguidos y playlists creadas,
  por fecha; **no** pistas sueltas likeadas (la rejilla del prototipo es de tarjetas, M L1464).
- (b) Sólo álbumes guardados.

**Q10 (B, navegación) — Efectos en Home.**
El cliente de escritorio ya pone «Liked songs» y los álbumes guardados en los accesos directos
(`desktop_home_screen.dart` L243-283), cosa que el prototipo no hace (P27); el móvil no tiene nada.
- (a) **Recomendada:** mantener el tile Liked y los guardados en los accesos de escritorio (como
  Spotify, a confirmar **[Spotify]**) y no añadir secciones nuevas al Home móvil en M10.
- (b) Volver al prototipo (sólo álbumes recientes).
- ? Origen del tile actual: no se encontró la decisión que lo introdujo.

**Q11 (comportamiento) — Sincronización entre dispositivos.**
- (a) **Recomendada:** como D-182: se relee al abrir Liked/índices y al volver a primer plano;
  `library.changed` (ADR-0009 L247) en M19.
- Subpregunta: ¿actualización optimista del corazón con reversión si falla? Recomendado: sí, con
  aviso, porque es la regla de toda escritura optimista (`server_catalog_controller.dart` L452-459).

**Q12 (B, comportamiento) — Corazón del reproductor y menú de fila en móvil.**
- (a) **Recomendada:** el corazón del reproductor y del mini-reproductor escribe en el servidor y
  muestra el toast del prototipo (M L914; hoy el mini no lo muestra, `mobile_shell.dart` L347-358);
  en móvil la fila sigue mostrando sólo el punto (TR L29-31) y el like se da desde `⋯` (C22, a comprobar).
- (b) Añadir corazón pulsable en la fila móvil (desviación del prototipo).

**Q13 (datos) — Unlike de una pista que luego se fusiona (merge de ADR-0001).**
Técnica, para el ADR: si A y B están ambas likeadas, el merge conserva un like con la fecha más
antigua. Recomendación propia; no requiere al owner salvo que quiera otra regla.

**Q14 (comportamiento) — ¿Guardar un álbum cambia algo de sus pistas?** [Spotify]
D-18 dice que un like no guarda el álbum; la inversa no está dicha.
- (a) **Recomendada:** guardar el álbum **no** da like a sus pistas ni las pone en Liked.
- (b) Spotify-like si la investigación muestra lo contrario.

**Q15 (permisos) — Permiso de save album / follow.** El catálogo de 25 permisos está congelado
(ADR-0006 §1). Recomendado: `library.manage.own` para las tres acciones, como `like` (`track_row.py` L227).

---

## 6. Riesgos y dependencias para la especificación

| ID | Riesgo | Mitigación |
|---|---|---|
| T1 | **El corazón del reproductor ya escribe ids reales en un almacén falso** (§3.2): contador 1 con Liked vacía, se pierde al reiniciar | Verificar en ejecución primero; si se confirma, o se deshabilita ya (como D-99) o es la **primera pieza** de M10 |
| T2 | Conflicto D-38 ↔ ADR-0011 L462 / `track_row.py` L190 | Q1; enmienda de ADR-0011 como en M9 |
| T3 | `user_state` se compone por fila en **todas** las listas (álbum, búsqueda, playlist, historial, cola) | La API compone llamando a Library, sin join (ADR-0011 L325, ADR-0003 frontera 2); medir coste N+1 |
| T4 | Liked Songs con pistas sin audio necesita carátula y estado | ADR-0007 L298; reutilizar la fila común de M9 |
| T5 | Retirar Catalogue deja a un usuario nuevo sin forma de explorar | Q5; decidir con el owner antes del plan |
| T6 | Merge de pistas con unicidad de like (ADR-0001 L284) | Regla en el ADR (Q13) y prueba |
| T7 | Borrado de usuario | Nuevas tablas en `USER_SCOPED_TABLES` y en el `TRUNCATE` de `tests/integration/test_owner_bootstrap.py` (`.claude/rules/server.md`) |
| T8 | Last.fm (M21/22) escribirá likes con origen y timestamp (ADR-0012 L229-238) | El esquema de M10 debe guardar `liked_at` y dejar sitio a origen/sincronización, sin implementarlo |
| T9 | Mutadores simulados (`toggleLike`, `toggleSavedAlbum`, `toggleFollowedArtist`) siguen usados por las pantallas simuladas (D-100) | Igual que M8 C8: `grep` antes de retirar; el estado real va en un controlador aparte |
| T10 | `likedTrackIds` alimenta filas de Home, cola, descargas y detalle (§3.1, `track_items.dart` L26 y otros 10 sitios) | Varias piezas pequeñas, una por lector (regla «una pieza por encargo») |
| T11 | `LibrarySort` «por artista» (D-18) entra ahora | Incluir en la especificación de los índices |

**Dependencias:** investigación de Spotify (Q2, Q3, Q7, Q9, Q10, Q14); enmienda de ADR-0011
(acciones y `user_state`); ADR nuevo o enmienda de ADR-0004 para las tres relaciones privadas.
