# Likes, álbumes guardados y artistas seguidos: cómo lo hace Spotify (investigación para M10)

Fecha de verificación: **2026-10-17**. Regla aplicada: `.claude/rules/look-at-spotify-first.md`.
Sin código. Sin cuentas ni credenciales: todo sale de documentación pública y foros.

**Grados de fuente** (cada afirmación lleva uno):

- **[OF]** documentación oficial: support.spotify.com, developer.spotify.com, newsroom.spotify.com o artists.spotify.com; para otras apps, su ayuda oficial (support.apple.com, support.google.com, support.deezer.com).
- **[FS]** foro de la comunidad de Spotify; incluye respuestas de moderadores/staff, que siguen sin ser documentación.
- **[3P]** artículo o noticia de terceros.
- **[INF]** inferencia mía a partir de las fuentes citadas, dicha como tal.
- **[NV]** no verificado: no encontré fuente.

**Limitación de acceso:** las páginas de community.spotify.com no se dejaron leer directamente (la descarga devolvía sólo el título, cinco veces seguidas). Lo marcado [FS] sale de los extractos que da el buscador para esos hilos, no de leer el hilo entero. Las fechas de esos hilos tampoco se pudieron comprobar.

**Lo que queda sin fuente oficial o sin fuente (resumen):**

- Que no se pueda reordenar Liked Songs a mano, y qué hace «Custom order» en ella: sólo [FS]. Hay un indicio oficial indirecto en la Web API (§7).
- Que Liked Songs se pueda descargar con un interruptor y que lo que se likea después se descargue solo: [FS/3P]. La ayuda oficial de descargas no menciona Liked Songs.
- La fecha del cambio por el que guardar un álbum dejó de likear sus canciones (~junio de 2019): [FS/3P]. Que hoy **no** las likea sí es [OF].
- Toast o confirmación al dar like, y dar like desde la pantalla de bloqueo, la notificación o el mini-reproductor: **[NV]**.
- Si los artistas seguidos se ven en el perfil público y si se pueden ocultar: **[NV]**. El interruptor oficial habla sólo de *oyentes* seguidos.
- Si los álbumes guardados son visibles para otros: **[NV]**.
- La lista de filtros de Your Library, el tope de 4 fijados y si Liked Songs se puede desfijar: [FS, era del rediseño de 2021].
- La retirada del límite de 10 000 canciones en la biblioteca (mayo de 2020): [3P]. El anuncio fue en el foro, no en el newsroom.

---

## 1. Liked Songs: qué es, orden, vistas, filtros y descarga

**Spotify**
- Liked Songs aparece **como una playlist**: «You'll find Liked Songs under Playlists in Your Library». [OF your-library]
- Pero no se comporta como una playlist normal. No se puede compartir ni hacer pública (§6), y su orden sale de la fecha de like, no de una posición (ver más abajo). [FS + INF]
- **Orden por defecto:** la fecha en que se likeó, **lo más reciente arriba**. Un moderador: «it's currently not possible to move around the songs in your Liked songs as they're sorted by Date Added by default». [FS, moderador]
- **Ordenaciones disponibles:** en móvil, «recently added, by album, by artist and title». La opción llamada «Custom order» en Liked Songs pone lo más reciente arriba, y los usuarios la llaman engañosa. [FS, moderador + usuarios]
- **Reordenar a mano: no se puede.** La idea «Custom Sort option for Liked Songs» se ha propuesto varias veces en el Ideas Exchange y alguna se cerró con «Not Enough Votes». [FS]
- El indicio oficial más fuerte de que no hay orden manual: `PUT /me/tracks` acepta `timestamped_ids`, y la documentación dice que un `added_at` en el pasado sirve para «place tracks at specific positions in the library's chronological order». O sea, **la única clave de orden es la fecha**. [OF Web API + INF]
- La ordenación elegida es una preferencia **por dispositivo**, según un moderador. La ayuda oficial de ordenar y filtrar dice en cambio que «The app saves your sort and filter options for your next sessions» (sin decir si se sincroniza). [FS + OF]
- **Filtros por género y estado de ánimo:** se anunciaron el **2021-02-25**. Requieren al menos 30 pistas, ofrecen hasta 15 categorías personalizadas que cambian con lo que se likea, y se quitan con la X. En el lanzamiento, sólo en móvil y en mercados angloparlantes. [OF newsroom]
- **«Make this a playlist»:** en móvil, se filtra Liked Songs y se crea una playlist con el resultado. Es una foto fija: «new songs you like later are not automatically added». [OF your-library]
- **Buscar dentro** de una lista: sí («search a specific list»). [OF sort-and-filter]
- **Descargar:** la ayuda oficial dice que en Premium se descargan «albums, playlists, and podcasts», que las canciones sueltas no, y no nombra Liked Songs. [OF listen-offline] Que Liked Songs tenga su interruptor de descarga, y que lo que se likea después se descargue solo y lo que se quita salga de la descarga, sale de los foros. [FS + 3P 2020]

**Otras apps**
- Apple Music: favoritear una canción la mete en la playlist «Favourite Songs» y, por defecto, en la biblioteca. Hay un ajuste para no añadirla a la biblioteca. [OF Apple]
- YouTube Music: las canciones con like van a la playlist automática «Liked Music». Quitar el like no la quita de la biblioteca. [OF Google] Liked music y liked videos comparten playlist y tope (~5 000). [3P 2020]
- Deezer: «Favourite tracks» estaba dentro de Playlists y se sacó a una sección propia en la pestaña Favourites. [OF Deezer]

**Estructura consistente:** una colección única por usuario de «canciones que me gustan», que se presenta junto a las playlists pero no es una playlist editable. Se ordena por fecha de like, lo más reciente arriba, con ordenaciones alternativas de vista (título, artista, álbum). No hay orden manual. Spotify, Apple y Deezer coinciden en tenerla como lista aparte con un nombre fijo.
**Texto revisable:** «Liked Songs», «Recently added», «Custom order», «Make this a playlist», y los nombres de los filtros de género y estado de ánimo.

## 2. Dar like: el botón «+», desde dónde, deshacer y confirmación

**Spotify**
- **Cambio del 2023-02-27:** el corazón y el icono de «Add to playlist» se fundieron en **un único botón «+»**: «we're consolidating the Heart icon and the "Add to playlist" icon into a single symbol». [OF newsroom]
  - En Now Playing, pulsar «+» **guarda en Liked Songs** y el icono pasa a un **check verde**. [OF newsroom]
  - Pulsar el check abre la elección de destino: se puede cambiar, o añadir a varias playlists a la vez. [OF newsroom]
  - En álbumes, playlists y audiolibros, «+» los guarda en Your Library, con el mismo check verde. [OF newsroom]
  - Lo que ya estaba en Liked Songs se quedó. [OF newsroom]
  - Se desplegó primero en iOS y Android. Staff dijo que no había forma de excluirse del cambio. [OF newsroom + FS staff]
- **Comportamiento actual (2024-11-03, [3P] How-To Geek):** el check verde **no significa que esté en Liked Songs**, sino que la canción está en *alguna* de tus playlists. Al pulsarlo sale la lista de playlists con Liked Songs como una opción más, que se marca y se confirma con «Done». El artículo lo señala como un defecto de diseño: uno cree que ya la likeó y no es así.
- La ayuda actual de Your Library: en escritorio y web, «Click the add/save icon» en una canción, álbum o playlist «to save it to Liked Songs». Para añadir a una playlist, el menú de los tres puntos. [OF your-library]
- **Desde dónde:** el newsroom documenta Now Playing y la fila de la canción (el «+» a la derecha del título). El menú de los tres puntos lo documenta la ayuda. [OF] Pantalla de bloqueo, notificación del sistema y mini-reproductor: **[NV]**.
- **Deshacer:** quitando la marca en la misma hoja de destino o con el mismo botón. Que exista un toast con deshacer: **[NV]**.
- **Varios a la vez:** la opción «Like all songs» del menú de un álbum se retiró. En móvil se sustituye por «Add to playlist» → Liked Songs. En escritorio, seleccionar todas → «Save to Liked Songs», con informes contradictorios según la versión. [FS, moderador + usuarios]
- **Archivos locales:** «it's not possible to Like/Dislike your Local Files directly from the desktop app, this can be done only from the mobile app». Además hay fallos conocidos de locales que aparecen en Liked Songs y no suenan. [FS, moderador/staff]
- **No disponibles:** que una pista no reproducible se pueda likear: **[NV]**.

**Otras apps**
- Apple Music: botón Favourite en canciones, álbumes, artistas y playlists, y se quita con «Undo Favourite». [OF Apple]
- YouTube Music: pulgar arriba o abajo. Hay un ajuste para que los likes de YouTube cuenten o no en YouTube Music. [3P 2020]

**Estructura consistente:** un gesto rápido de una pulsación guarda en la colección de favoritos, y el mismo control lo deshace. Spotify añade una segunda pulsación que abre la elección de destino, y esa mezcla es la parte criticada.
**Texto revisable:** «Save to Liked Songs», «Add to playlist», «Done», y el icono «+»/check frente al corazón.
**Para Melora [INF]:** la crítica documentada (check = «está en alguna parte») es razón para no copiar ese doble significado tal cual. Lo decide el owner.

## 3. Álbumes guardados

**Spotify**
- Se guarda con el icono add/save («+») del álbum, y aparece un check verde. [OF your-library + newsroom]
- **Guardar un álbum NO likea sus canciones:** «When you save an album or artist, it doesn't automatically save all the songs», y al revés, guardar una canción no guarda su álbum ni su artista. [OF your-library]
- **Antes sí lo hacía.** El cambio llegó con el rediseño de Your Library de **~junio de 2019**, cuando la sección «Songs» pasó a ser la playlist Liked Songs. Un agente lo confirmó en el foro: desde la nueva biblioteca, guardar un álbum no mete sus canciones en Liked Songs. [FS staff + 3P mobilesyrup 2019-06-13] La fecha exacta no está en ninguna fuente oficial.
- Quitar un like de una canción de un álbum guardado no quita la canción del álbum: son colecciones independientes. [FS]
- **Dónde aparecen:** en Your Library, con el filtro **Albums**. [FS 2021 para el nombre del filtro; OF para «Choose a filter at the top»]
- **Orden:** «Recents», «Recently added», «Alphabetically», «By Creator». La elegida se guarda para la siguiente sesión. [OF sort-and-filter] «Custom order» sólo existe con el filtro Playlists. [FS 2021; OF en playlists-research §9]
- **Vistas:** lista o cuadrícula. [OF sort-and-filter]
- **Quitar:** volviendo a pulsar el check. Que haya confirmación: **[NV]**.

**Otras apps**
- YouTube Music, al revés que Spotify: guardar un álbum **sí** mete todas sus canciones en la sección Songs y su artista en Artists. [OF Google]
- Apple Music: añadir un álbum a la biblioteca y favoritearlo son dos acciones distintas. [OF Apple]

**Estructura consistente (Spotify):** guardar un álbum es una entrada propia de la biblioteca, independiente de los likes de sus canciones, y se ordena con las mismas opciones que el resto de la biblioteca.
**Texto revisable:** «Save to Your Library», «Add or Save», «By Creator». La redacción del artículo de ayuda cambia entre versiones regionales.

## 4. Seguir artistas

**Spotify**
- Botón **FOLLOW** en la página del artista, y en escritorio también en podcasts y shows. [OF your-library] Cuando ya se sigue, el botón pasa a «Following». [NV en texto oficial; es la convención de la app]
- **Dónde aparecen:** en Your Library, con el filtro **Artists**. [FS 2021]
- **Orden:** las mismas opciones de la biblioteca. [OF sort-and-filter, genérico]
- **Efectos:**
  - **Release Radar:** playlist semanal que se renueva los viernes, con lanzamientos de los artistas que sigues **y** escuchas, mezclados con sugerencias. Los lanzamientos de un artista se añaden «automatically» al Release Radar de sus seguidores. [OF artists.spotify.com] Que mezcle artistas no seguidos y que no se pueda configurar: [FS/3P]
  - **Feed «What's New»:** se anunció el **2021-07-26**. Es la campana de Home y reúne «all the new releases from the artists and shows you follow», en tiempo real, con un punto azul de no leído y filtros Music / Podcasts & Shows. [OF newsroom]
  - **Notificaciones push de lanzamientos:** la ayuda de notificaciones sólo nombra «artist updates» de pasada y sólo tiene un interruptor explícito para episodios nuevos de podcasts. [OF, por omisión] Los usuarios dicen que las push de lanzamientos se retiraron hace años. [FS]
  - **Recomendaciones:** que seguir influya en recomendaciones aparte de Release Radar: **[NV]**.
- **Seguir no guarda las canciones** del artista. [OF your-library]
- **Público o privado:** ver §6.

**Otras apps**
- Apple Music: favoritear un artista hace que, con suscripción, «automatically receive notifications when they release new music». [OF Apple]
- YouTube Music: «subscribe» es una lista aparte. La sección Artists de la biblioteca agrupa además los artistas de todo lo guardado. [OF Google + 3P 2020]
- Deezer: corazón en la página del artista, y los artistas aparecen en Favourites → Artists. Los favoritos alimentan las recomendaciones. [OF Deezer]

**Estructura consistente:** seguir es una relación usuario → artista, sin efecto sobre las canciones, que alimenta un canal de novedades (Release Radar / What's New / notificaciones) y aparece como filtro de la biblioteca.
**Texto revisable:** «Follow» / «Following», «Release Radar», «What's New».

## 5. Your Library: filtros, Recents, fijados, búsqueda

**Spotify**
- **Filtros** en la parte de arriba: Playlists, Artists, Albums, Podcasts & Shows y Downloaded. Sin filtro se ve todo. [FS 2021] Oficialmente: «Choose a filter at the top (ex. Playlists)», y en escritorio se pueden combinar (por ejemplo «By you»). [OF sort-and-filter]
- **Downloaded:** «Mobile only». [OF listen-offline]
- **Recents:** «Recents (ex. new episodes and recently played content)», o sea, cuenta **lo reproducido** y los episodios nuevos, no lo añadido. Lo añadido es la ordenación «Recently added». [OF sort-and-filter]
- **Fijar:** en móvil, deslizar a la derecha o mantener pulsado → Pin. En escritorio, clic derecho → Pin. [OF sort-and-filter] Tope de **4** fijados en móvil. [FS 2021]
- **Liked Songs fijada arriba:** viene fijada, pero se puede desfijar y sigue localizable en el filtro Playlists o buscándola. [FS 2021]
- **Búsqueda dentro de la biblioteca:** «tap the search icon to search your collection». [OF sort-and-filter]
- **Vista** de lista o de cuadrícula. La ordenación y el filtro se guardan entre sesiones. [OF sort-and-filter]
- **Contadores** (número de canciones de Liked Songs): **[NV]** en texto oficial. La Web API sí da `total` (§7).

**Estructura consistente:** una sola biblioteca con chips de tipo, ordenación por recientes (= reproducido), añadido, alfabético o creador, búsqueda local y fijados.
**Texto revisable:** nombres de chips y ordenaciones; el tope de 4 fijados.

## 6. Privacidad: qué ven los demás

**Spotify**
- **Liked Songs no se puede compartir ni hacer pública.** Respuesta de soporte en el foro: «there is no option to share the liked songs playlist», y la salida es copiarla a una playlist. La idea «Make "Liked Songs" playlist shareable» está en «Not Right Now». [FS]
- **Interruptores oficiales de privacidad:**
  - «Followers & following»: «allow Spotify listeners to see what other listeners you follow and which listeners follow you». Activado por defecto en mayores de 18, desactivado en menores. [OF privacy-and-social-controls]
  - «Recently played artists» en el perfil. [OF]
  - «Listening activity» (Friend Activity). [OF]
  - «Private session», que dura 6 h. [OF]
  - «Public playlists» y «Playlists appear on your profile». [OF]
- **Artistas seguidos en el perfil público:** el texto oficial habla sólo de **oyentes**. Si los artistas seguidos se ven y si ese interruptor los oculta: **[NV]**. Hay un hilo «Can I hide artists from followers?» que no se pudo leer.
- **Álbumes guardados:** la ayuda de privacidad no los menciona. **[NV]**. [INF] Ninguna fuente muestra un lugar donde otros vean los álbumes guardados de alguien.

**Estructura consistente:** lo guardado (likes, álbumes) es privado. Lo social (a quién sigues, qué escuchas, playlists públicas) tiene interruptores, con valores por defecto distintos según la edad.
**Para Melora [INF]:** encaja con el invariante de `CLAUDE.md` (likes, follows y estado del usuario son privados). Exponer los follows sería una decisión de producto nueva, no una copia de Spotify.

## 7. Web API de Spotify como modelo de datos (no se va a usar)

| Operación | Endpoint | Paginación | Campos clave |
|---|---|---|---|
| Canciones guardadas | `GET /me/tracks` | offset; `limit` por defecto 20, máx 50; `offset` | `items[].added_at` («The date and time the track was saved»), `items[].track`, `total`, `next`/`previous` |
| Álbumes guardados | `GET /me/albums` | offset; igual | `items[].added_at` (UTC, ISO 8601), `items[].album` |
| Artistas seguidos | `GET /me/following?type=artist` | **cursor**: `after` = último id; `limit` 1–50, por defecto 20 | `artists.items[]`, `cursors.after/before`, `total`. **No devuelve fecha de follow.** |
| Guardar canciones | `PUT /me/tracks` (deprecado) | máx 50 ids | `timestamped_ids[{id, added_at}]`: con fecha pasada se coloca en el orden cronológico, con granularidad de minuto |
| Seguir | `PUT /me/following?type=artist\|user` (deprecado) | máx 50 | responde 204 |

[OF Web API, todas]

- Ámbitos: `user-library-read`/`user-library-modify` para lo guardado y `user-follow-read`/`user-follow-modify` para los follows. [OF]
- **Cambio de febrero de 2026:** los PUT y DELETE por tipo (tracks, albums, episodes, shows, audiobooks, following, playlist followers) y sus siete `/contains` se sustituyen por `PUT /me/library`, `DELETE /me/library` y `GET /me/library/contains`, que aceptan **URIs** `spotify:{type}:{id}` mezclados en una misma llamada. Las páginas antiguas dicen «This endpoint is deprecated. Use Save Items to Library instead». Las apps Extended Quota no tienen que migrar. La guía no da un máximo por llamada. [OF migration guide] Wrappers de terceros hablan de 40 URIs. [3P]
- Los GET de lectura (`/me/tracks`, `/me/albums`) no aparecen como deprecados. [OF]

**Para el contrato propio [INF]:**
1. Guardar `added_at` en like, álbum guardado y follow, aunque Spotify no exponga la del follow: hace falta para «Recently added».
2. Liked Songs se ordena sólo por fecha, sin posición.
3. Paginar con cursor estable (el orden por fecha cambia mientras se pagina).
4. El modelo de Spotify en 2026 tiende a una sola tabla de «guardados» polimórfica por URI.

## 8. Otros comportamientos y límites

- **Límite de 10 000 canciones en la biblioteca: se retiró a finales de mayo de 2020** (despliegue desde ~2020-05-26, anunciado en el foro). [3P varios: 9to5Google, BGR]
- **Lo que siguió en 10 000:** las pistas por playlist [3P 2020; vigencia hoy NV] y las descargas, que siguen en 10 000 pistas en cada uno de 5 dispositivos, con conexión al menos cada 30 días. [OF listen-offline]
- Smart Shuffle puede ocultar archivos locales en una lista mientras está activo. [FS]
- Spotify tiene «Hide song» y «Exclude from your Taste Profile» como señales negativas, pero no se investigaron aquí: fuera de alcance. [NV]

---

## Enlaces

Oficiales (Spotify):
- https://support.spotify.com/us/article/your-library/
- https://support.spotify.com/us/article/save-music/
- https://support.spotify.com/us/article/sort-and-filter/
- https://support.spotify.com/us/article/listen-offline/
- https://support.spotify.com/us/article/privacy-and-social-controls/
- https://support.spotify.com/us/article/notification-settings/
- https://newsroom.spotify.com/2023-02-27/save-your-favorite-songs-podcasts-and-more-with-spotifys-plus-button/
- https://newsroom.spotify.com/2021-02-25/how-to-sort-your-favorite-songs-with-spotifys-new-genre-and-mood-filters/
- https://newsroom.spotify.com/2021-07-26/spotifys-whats-new-feed-means-youll-never-miss-the-latest-releases-from-the-shows-and-artists-you-follow/
- https://artists.spotify.com/blog/say-hello-to-release-radar
- https://developer.spotify.com/documentation/web-api/reference/get-users-saved-tracks
- https://developer.spotify.com/documentation/web-api/reference/get-users-saved-albums
- https://developer.spotify.com/documentation/web-api/reference/get-followed
- https://developer.spotify.com/documentation/web-api/reference/save-tracks-user
- https://developer.spotify.com/documentation/web-api/reference/follow-artists-users
- https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide

Oficiales (otras apps):
- https://support.apple.com/en-gb/guide/music/musf33a29ebf/mac
- https://support.google.com/youtubemusic/answer/6313542
- https://support.deezer.com/hc/articles/115004269049

Foros (Spotify Community; cuerpo no leído directamente, ver la limitación de arriba):
- https://community.spotify.com/t5/Your-Library/Can-t-create-custom-order-for-Liked-Songs/m-p/5412059/highlight/true
- https://community.spotify.com/t5/Live-Ideas/Custom-Sort-option-for-Liked-Songs/idi-p/5602066
- https://community.spotify.com/t5/Your-Library/iOS-Browse-Sort-quot-Liked-Songs-quot-by-date-they-were-liked/m-p/5382912/highlight/true
- https://community.spotify.com/t5/Your-Library/Reverse-Sorting-Liked-Songs-Playlist/td-p/5903083
- https://community.spotify.com/t5/Community-Blog/The-Heart-button-is-being-replaced-with-a-Plus-button/bc-p/5574790
- https://community.spotify.com/t5/App-Features/Heart-button-replaced-by-plus-sign/td-p/5440609/highlight/true
- https://community.spotify.com/t5/App-Features/Like-All-Songs-Option-Missing/m-p/5592623/highlight/true
- https://community.spotify.com/t5/Music-Discussion/How-do-I-like-all-songs-on-an-album-at-once/m-p/5597075/highlight/true
- https://community.spotify.com/t5/Desktop-Windows/Cannot-like-remove-like-for-local-files/m-p/5258925
- https://community.spotify.com/t5/Your-Library/Local-files-not-working-in-quot-Favorites-quot-list/m-p/5908962/highlight/true
- https://community.spotify.com/t5/Android/New-Liked-Songs-and-Saved-Albums-problem/td-p/4699202/highlight/true/page/5
- https://community.spotify.com/t5/Android/Saving-albums-doesn-t-save-songs/m-p/4775998/highlight/true
- https://community.spotify.com/t5/Desktop-Windows/Unliking-a-song-from-an-album-no-longer-removes-that-specific/m-p/4840483/highlight/true
- https://community.spotify.com/t5/Your-Library/New-Your-Library-view-iOS-amp-Android/m-p/5196161
- https://community.spotify.com/t5/Your-Library/Downloading-liked-songs/m-p/5341548
- https://community.spotify.com/t5/Accounts/How-to-make-Liked-songs-playlist-public/m-p/4772972
- https://community.spotify.com/t5/Live-Ideas/Make-quot-Liked-Songs-quot-playlist-shareable/idi-p/4872982/page/27
- https://community.spotify.com/t5/Accounts/Can-I-hide-artists-from-followers/m-p/5575514/highlight/true
- https://community.spotify.com/t5/Accounts/No-more-new-release-notifications-for-followed-artists/td-p/4646021
- https://community.spotify.com/t5/Your-Library/Playlists-Release-Radar-for-Artists-I-Follow-Only-no-additional/m-p/5419791/highlight/true

Terceros:
- https://tech.yahoo.com/general/articles/spotify-needs-fix-confusing-system-181516927.html (How-To Geek, 2024-11-03: el check verde = «en alguna playlist»)
- https://mobilesyrup.com/2019/06/13/spotify-redesigns-your-library-screen-mobile-podcasts/ (rediseño de Your Library, junio de 2019)
- https://9to5google.com/2020/05/26/spotify-library-limit-removed/ (fin del límite de 10 000, mayo de 2020)
- https://www.digitalmusicnews.com/?p=171718 (descarga de Liked Songs, 2020)
- https://9to5google.com/2020/10/28/youtube-music-liked-setting/
- https://androidcentral.com/youtube-music-liked-songs-problem (tope de ~5 000 en Liked Music, 2020)
- https://9to5google.com/2020/04/03/youtube-music-library-subscriptions/
