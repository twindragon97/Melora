# Playlists propias: cómo lo hace Spotify (investigación para M9)

Fecha de verificación: **2026-10-16**. Regla aplicada: `.claude/rules/look-at-spotify-first.md`.
Sin código. Sin cuentas ni credenciales: todo sale de documentación pública y foros.

**Grados de fuente** (cada afirmación lleva uno):

- **[OF]** documentación oficial de Spotify (support.spotify.com o developer.spotify.com).
- **[FS]** foro de la comunidad de Spotify; incluye respuestas de moderadores/staff, que siguen sin ser documentación.
- **[3P]** artículo o noticia de terceros.
- **[INF]** inferencia mía a partir de las fuentes citadas, dicha como tal.
- **[NV]** no verificado: no encontré fuente.

**Correspondencia con `m9-playlists-discovery.md` §5:** 1→Q1 · 2→Q3 · 3→Q5 · 4→Q7/Q8 · 5→Q6 · 6→Q6 · 7→Q9 · 8→Q13 · 9→Q10 · 10→Q4.

---

## 1. Duplicados en la misma playlist

**Spotify**
- Una pista **puede** estar dos veces en la misma playlist: al añadirla por segunda vez sale un aviso «Already added» con la opción de añadirla igualmente o de no añadirla. [FS, staff]
- El aviso sólo aparece con **la misma grabación**. Un remix o una versión extendida no lo dispara. [FS, moderador]
- Es inconsistente: los usuarios dicen que no aparece al añadir varias pistas o una playlist entera de una vez, ni en playlists de más de unas 2.000 pistas, y que depende de si se pulsa el botón o se arrastra. [FS]
- La Web API añade sin comprobar nada, y su documentación no habla de duplicados. [OF, por omisión]

**Otras apps**
- Apple Music: desde iOS 13 / macOS Catalina avisa cuando la canción ya está y deja cancelar o añadirla igualmente. [3P, 9to5Mac 2019; es la única fuente]
- YouTube Music: la ayuda oficial sobre crear y editar playlists no menciona los duplicados. **No encontrado.**

**Estructura consistente:** se permiten duplicados y se avisa al añadir uno a uno, dejando elegir entre saltar o añadir igualmente. Spotify y Apple Music coinciden.
**Texto revisable:** «Already added» / «Add anyway» / «Don't add» vienen de foros y pueden cambiar entre versiones.
**Choque con lo existente:** ADR-0001 L284 da por hecho que en `playlist_item` no hay duplicados (el merge «respetando restricciones de unicidad»). Lo que hace Spotify lo contradice. Lo decide el owner, no esta investigación.

## 2. Posición al añadir, orden manual y ordenaciones de la vista

**Spotify**
- La Web API, si no se le da `position`, añade al final: «If omitted, the items will be appended to the playlist». [OF]
- Se reordena arrastrando: en escritorio «drag and drop them to the position you want»; en móvil, en Edit, manteniendo pulsado y arrastrando, sólo con **Premium**. [OF]
- Hay ordenaciones alternativas de la vista: pulsando la cabecera de Title, Album, Date added o la duración (el reloj), y «Click the column again to reverse the order». La app «saves your sort and filter options for your next sessions». [OF]
- El orden por defecto es «Custom order», y con él lo nuevo va al final. Con Title o Artist, la pista nueva cae donde le toca alfabéticamente. [FS]
- Que ordenar sólo cambie la vista y no el orden guardado **no lo dice ninguna fuente oficial**. Lo deduzco de dos cosas: la ordenación se guarda como preferencia de sesión, y «Custom order» sigue disponible como una opción más. [INF]

**Otras apps**
- Apple Music: lo nuevo va al final, no hay ajuste para añadirlo arriba y la solución que se propone es ordenar la vista por «Recently Added». [FS Apple Community, moderador]
- YouTube Music: en escritorio se reordena arrastrando. [OF Google]

**Estructura consistente:** se añade al final, el orden manual se cambia arrastrando y se comparte entre dispositivos, y las ordenaciones por columna son una preferencia de la vista que se puede invertir.
**Texto revisable:** los nombres de las ordenaciones («Custom order», «Date added», «Title»…).

## 3. Fecha en que se añadió cada pista

**Spotify**
- Cada elemento de la playlist trae `added_at` («The date and time the track or episode was added») y `added_by`. En playlists muy antiguas pueden venir a `null`. [OF Web API]
- En escritorio hay una columna «Date added» por la que se puede ordenar. [OF]

**Otras apps:** Apple Music ordena por «Recently Added», así que también guarda la fecha. [FS Apple]
**Estructura consistente:** se guarda por elemento y se puede mostrar y ordenar por ella.

## 4. Crear una playlist

**Spotify**
- En móvil se pulsa Create → Playlist y luego «Name your playlist, and tap Create». En escritorio, Create → Playlist, se editan nombre y detalles y se pulsa «SAVE». Con teclado, Ctrl-N / Cmd-N. [OF]
- Al crear desde cero, el nombre por defecto es «My playlist #N»: en iOS sólo si se crea vacía, y en Android al pulsar SKIP en el diálogo del nombre. Antes, al crear desde un álbum o una canción, el nombre era «Artista - Álbum», y eso se ha ido cambiando entre versiones. [FS]
- Puede quedar **vacía**: en móvil, después de crearla ofrece «Add to this playlist» o recomendaciones, y al pie de toda playlist propia aparece «Recommended Songs». [OF]
- Desde «Add to playlist» → «New playlist», que la pista entre en la playlist nueva **se desprende de los hilos** sobre el nombre automático a partir de la canción o el álbum, pero ninguna fuente lo dice tal cual. [FS + INF]
- YouTube Music ofrece «New playlist» dentro de «Save to playlist» / «Add to playlist». [OF Google]

**Estructura consistente:** se crea con el nombre a mano o con un nombre por defecto si se salta ese paso, se permite que quede vacía y «New playlist» está dentro de la hoja de añadir.
**Texto revisable:** el patrón «My playlist #N» y si lleva «#».

## 5. Editar: nombre, descripción, límites, nombres repetidos, guardado

**Spotify**
- Se pueden cambiar `name`, `description`, `public` y `collaborative`. La API no fija longitudes. [OF Web API]
- En escritorio, nombre y detalles se editan en un diálogo con «SAVE», y se guarda al confirmar. [OF]
- La descripción admite unos 300 caracteres en web y móvil; en escritorio hubo una época con 200, y en móvil se corta al mostrarla. [FS, 2021-2024]
- Del nombre, un límite de 100 caracteres sólo lo da un blog poco fiable. [NV]
- Que haya **nombres repetidos** no lo veta ninguna fuente, y la API no lo valida. [INF/NV]
- Las ediciones de pistas (quitar, reordenar) se aplican al momento, con deshacer por teclado. [OF, artículo de recuperación]

**Estructura consistente:** nombre y descripción se editan en un diálogo con guardar explícito, las pistas se editan al momento y no se exige que el nombre sea único.

## 6. Borrar y recuperar

**Spotify**
- En móvil se borra con «Delete Playlist» desde el menú, y en escritorio con «Delete» desde el clic derecho. [OF]
- Hay un paso de confirmación, según guías de terceros. **El texto exacto no se ha verificado.** [3P]
- Se puede recuperar: «If you deleted a playlist within the last **90 days**, you can get it back». Se hace en la cuenta web, en Recover playlists → «Restore», y la playlist vuelve «at the bottom of your playlist collection». [OF]
- «You can’t save (or recover) a particular version of a playlist»: se recupera tal como estaba al borrarla. [OF]
- Se puede deshacer al momento con Ctrl+Shift+Z / Cmd+Z. [OF]
- Sólo se borran las propias; las de otros se dejan de seguir. [3P]

**Estructura consistente:** se borra con confirmación y el borrado es blando: se puede recuperar 90 días y vuelve al final de la lista.

## 7. Recently played, «Playing from» y qué pasa al borrar o renombrar

**Spotify**
- Los recientes («Recents») incluyen lo escuchado (música, podcasts, audiolibros), y la biblioteca se puede ordenar por «Recents (ex. new episodes and recently played content)». Las playlists entran ahí. [OF]
- Hay cola y vista Now Playing con «Next in queue». [OF]
- La etiqueta «Playing from <playlist>» y su comportamiento al borrar o renombrar **no aparecen en ninguna fuente**. [NV]
- Un hilo sobre playlists de otros que desaparecen sugiere que el nombre que se muestra puede quedarse viejo por caché. [FS]

**Recomendación propia (dicha como propia):** el contexto guarda el **id** de la playlist y el nombre se resuelve al mostrarlo, así que un renombrado se ve con el nombre nuevo. Si la playlist se borra, la entrada del historial queda sin enlace o desaparece de Recently played, y la cola que ya está sonando sigue hasta acabar.

## 8. Sincronización entre dispositivos

**Spotify**
- Lo único oficial: el orden personalizado de la biblioteca «appears on all your devices». [OF]
- Los foros cuentan lo contrario de «al momento»: ediciones hechas sin conexión que otro dispositivo pisa al reconectarse, playlists creadas sin conexión que se pierden e hilos de «Cannot sync playlists». [FS]

**Estructura consistente:** el estado vive en el servidor y los clientes lo vuelven a leer. **Ninguna fuente garantiza que la propagación sea instantánea.**

## 9. Orden de las playlists en la biblioteca y la barra lateral

**Spotify**
- Las opciones son «Recents», «Recently added», «Alphabetically», «By Creator» y «Custom order» (arrastrando, con el filtro Playlists). [OF]
- El orden personalizado sólo se fija desde la app de escritorio, pero «appears on all your devices». [OF]
- La ordenación elegida se guarda para la siguiente sesión. [OF]

**Estructura consistente:** varias ordenaciones con la de recientes por defecto, guardadas como preferencia. La personalizada es la única que es un dato del servidor.
**Texto revisable:** que «Recents» sea la ordenación por defecto se ve en las capturas, no lo dice el texto oficial. [INF]

## 10. Añadir pistas no disponibles o no reproducibles

**Spotify**
- Las pistas no disponibles (por región o por derechos) **siguen en la playlist en gris**. El interruptor «Show unplayable songs» (móvil) o «Show unavailable songs in playlists» (escritorio) parece haberse retirado de escritorio, donde ahora se muestran en gris por defecto. [FS, moderador]
- Las no disponibles no salen en búsqueda. [FS]
- Que se pueda **añadir** una pista no reproducible no lo confirma ninguna fuente. [NV]

**Para Melora:** M9 ya lo da por decidido (P4 `clear`, D-82 §1-3). Spotify sólo confirma la parte de mostrar: se quedan en la lista, en gris.

---

## Enlaces

Oficiales (Spotify / Google):
- https://support.spotify.com/us/article/create-playlists/
- https://support.spotify.com/us/article/save-recover-playlists/
- https://support.spotify.com/md-en/article/can-i-recover-a-deleted-playlist/
- https://support.spotify.com/us/article/sort-and-filter/
- https://support.spotify.com/us/article/recent-activity/
- https://support.spotify.com/us/using_spotify/features/play-queue/
- https://support.spotify.com/md-en/article/now-playing/
- https://developer.spotify.com/documentation/web-api/reference/add-tracks-to-playlist
- https://developer.spotify.com/documentation/web-api/reference/get-playlists-tracks
- https://developer.spotify.com/documentation/web-api/reference/change-playlist-details
- https://support.google.com/youtubemusic/answer/7205933?co=GENIE.Platform%3DDesktop

Foros (Spotify Community, Apple Community):
- https://community.spotify.com/t5/Your-Library/Adding-duplicate-songs-to-a-playlist/m-p/5508645/highlight/true
- https://community.spotify.com/t5/Desktop-Windows/There-is-no-duplicated-song-caution-anymore/m-p/5369246/highlight/true
- https://community.spotify.com/t5/Content-Questions/Avoiding-Eliminate-Duplicates/m-p/5700606/highlight/true
- https://community.spotify.com/t5/Android/Default-playlist-name-on-mobile-apps/td-p/4746872
- https://community.spotify.com/t5/Android/New-Playlist-not-creating-default-name-anymore/m-p/4394809/highlight/true
- https://community.spotify.com/t5/Desktop-Windows/Playlist-titles-amp-descriptions-not-working-properly-with-new/m-p/5189140/highlight/true
- https://community.spotify.com/t5/iOS-iPhone-iPad/Mobile-Playlist-bios-and-names-cutting-off-on-mobile-fix-it-or/m-p/5306077/highlight/true
- https://community.spotify.com/t5/Content-Questions/What-happens-to-your-playlist-when-a-song-becomes-unavailable/m-p/5326366/highlight/true
- https://community.spotify.com/t5/Desktop-Windows/How-can-I-display-songs-that-are-not-available/m-p/5206318
- https://community.spotify.com/t5/Your-Library/2nd-Device-Overwrites-Playlist/td-p/5314447
- https://community.spotify.com/t5/Desktop-Windows/BROKEN-Cannot-sync-playlists-across-devices-Premium/m-p/5297197/highlight/true
- https://community.spotify.com/t5/Your-Library/Copying-a-playlist-with-same-sorting-options/m-p/5525627/highlight/true
- https://discussions.apple.com/thread/254718316

Terceros:
- https://9to5mac.com/2019/06/04/ios-13-music-app-duplicate-warning/
- https://9to5google.com/2020/05/26/spotify-library-limit-removed/ (10.000 pistas por playlist; noticia de 2020, no oficial)
- https://freeyourmusic.com/blog/how-to-delete-a-playlist-on-spotify
