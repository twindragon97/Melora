# Investigación: merge de duplicados (pistas, álbumes, artistas)

Verificado el **2026-11-13**, siguiendo `.claude/rules/look-at-spotify-first.md`. Las fuentes llevan una de dos marcas:
**[oficial]** para la documentación del fabricante o proyecto y **[terceros]** para foros, artículos y distribuidoras.
Las respuestas de moderadores con insignia de Spotify en su foro cuentan como **[terceros]**, porque no son documentación.

Todas las citas pasaron por una herramienta que resume páginas. Solo figuran como «texto exacto» las que se
repitieron de forma consistente. Los hilos de foro no muestran fecha.

---

## 1. Spotify: la misma canción publicada varias veces

**Estructura y comportamiento**

- **Track relinking [oficial]** sirve para la *disponibilidad por mercado*. No es una deduplicación de single, álbum
  y remaster. Spotify enlaza varias instancias de catálogo de «la misma pista» y, si la original no se puede
  reproducir en el país del usuario, sirve otra.
  - La API devuelve la pista sustituta en la raíz y la original en `linked_from`.
  - `is_playable: false` junto con `restrictions.reason` significa que no hay sustituta. En ese caso se siguen
    devolviendo los metadatos de la original, y el cliente la muestra en gris.
  - **Patrón clave:** las acciones del usuario (guardar, quitar de una playlist) operan **sobre el ID original**
    que viene en `linked_from`. El dato del usuario conserva el ID original y la sustitución se resuelve al leer.
- **Single, álbum, recopilatorio y remaster son entidades distintas.** No hay unión visible. Un like se guarda
  sobre una instancia concreta, y en la página del álbum remasterizado la pista aparece como «no gustada»
  [terceros: varios hilos del foro].
- **Re-subidas de la distribuidora [terceros, moderador]:** la app «comprueba entre bastidores» si puede enlazar
  la pista correcta. Si los metadatos difieren, **el like no se transfiere** a la versión nueva y la solución
  propuesta es manual: quitar el like a la antigua y dárselo a la nueva.
- En las playlists, una pista retirada aparece **en gris** o se **sustituye en silencio** por otra copia, que puede
  ser de otro álbum o incluso en directo. Los usuarios se quejan de la sustitución y piden que siempre se muestre
  en gris [terceros].
- Existe una idea en *Live Ideas* titulada «[All Platforms] Consolidate duplicates». No pude leer su estado
  [terceros, no verificado].

**Textos exactos** (vistos en la fuente):

- Doc oficial: *«operate on the original track id found in the linked_from object»*.
- Moderador: *«it will currently miss to transfer the liked status to the newer version»* y *«can happen when an
  album gets reuploaded by the distributors»*.

**Fuentes**

- [oficial] https://developer.spotify.com/documentation/web-api/concepts/track-relinking
- [terceros] https://community.spotify.com/t5/Your-Library/What-s-wrong-with-Spotify-s-messy-handling-of-different-song/td-p/5092886
- [terceros] https://community.spotify.com/t5/Your-Library/Song-Likes-are-gone-because-of-albums-being-reuploaded/td-p/4904843
- [terceros] https://community.spotify.com/t5/Your-Library/Songs-being-randomly-replaced-in-playlists/td-p/5713182
- [terceros] https://community.spotify.com/t5/Live-Ideas/All-Platforms-Consolidate-duplicates/idi-p/4829023

## 2. Spotify: artistas duplicados o mezclados

**Estructura y comportamiento**

- **Quién lo corrige [oficial]:** el oyente **no puede**. Solo puede avisar al servicio de atención al cliente.
  - El artista lo corrige desde Spotify for Artists con el formulario *content mismatch*, para los casos de
    «música en el perfil equivocado», «música de otro en mi perfil» y «catálogo partido en varios perfiles».
  - También lo puede corregir su distribuidora, que además puede fijar el **ID de artista en la entrega** para
    prevenir el problema.
- La corrección **mueve lanzamientos** entre perfiles. Para fusionar dos perfiles hay que reclamar ambos y pedirlo
  a soporte. Algunas distribuidoras citan plazos de semanas y hay usuarios que nunca lo consiguieron
  [terceros, plazos no verificados].
- **Qué ve el oyente después (follows, likes): no encontrado.** La página oficial no lo menciona y ninguna fuente
  consultada lo documenta.
- Las distribuidoras aconsejan **no borrar** el lanzamiento mal colocado mientras se corrige [terceros].

**Textos exactos:** *«We'll email you when we've fixed the issue - usually within a few days»* [oficial].

**Fuentes**

- [oficial] https://support.spotify.com/us/artists/article/music-mixed-up-with-another-artist
- [terceros] https://www.hypebot.com/music-on-the-wrong-spotify-artist-profile-how-to-fix-it-in-2026/
- [terceros] https://community.spotify.com/t5/Accounts/how-to-combine-my-artist-accounts-into-one/td-p/4821386
- [terceros] https://air.io/en/air-music/wrong-artist-profile

## 3. Apps autoalojadas

- **Plex:** es la única que tiene **merge manual por el admin**.
  - Se seleccionan varios elementos y se elige *Merge*. **El primero que se selecciona es el que sobrevive.**
  - Es **reversible** con *Split Apart*, pero el artículo oficial solo lo lista para «Music Artist», no para
    álbumes ni pistas. Los usuarios cuentan que deshacer un merge erróneo cuesta.
  - Valoraciones y reproducciones: Plex trata igual la misma canción en varios álbumes, y eso genera quejas por
    transferencias no deseadas.
  - Qué pasa con los favoritos de cada usuario tras un merge: **no encontrado**.
  - Fuente: [oficial, leído solo en el resumen de la búsqueda; la página dio 403]
    https://support.plex.tv/articles/201018248-merge-or-split-items/
  - [terceros] https://forums.plex.tv/t/let-me-cancel-the-wrong-merge/840127
  - [terceros] https://forums.plex.tv/t/problem-with-treatment-of-same-song-on-multiple-albums-plex-music/480148
- **Jellyfin:** **no tiene merge nativo** de artistas ni de álbumes musicales, o al menos no lo encontré.
  - «Group versions» solo funciona con vídeo.
  - Los duplicados (artista sacado de la carpeta frente al de metadatos) tienen **favoritos independientes**:
    marcar uno no marca el otro.
  - La solución es retaguear y reescanear.
  - [terceros] https://forum.jellyfin.org/t-possible-music-bug-duplicate-artist-entries-for-same-artist
  - [terceros] https://forum.jellyfin.org/t-merging-duplicate-albums
- **Navidrome:** **no se encontró merge manual**. Su estrategia es **prevenir** duplicados con la identidad.
  - Usa **IDs persistentes (PID)** configurables, que pueden basarse en MBIDs y etiquetas. Al mover un fichero,
    lo empareja primero por etiquetas exactas, luego por PID y luego por ruta.
  - Los ficheros que faltan **no se borran** en el reescaneo, para conservar playlists, valoraciones y
    reproducciones [oficial].
  - Hubo usuarios que perdieron artistas favoritos al migrar a los PID [terceros].
  - [oficial] https://navidrome.org/docs/usage/pids
  - [oficial] https://navidrome.org/docs/usage/library/missing-files/
  - [terceros] https://old.thelemmy.club/post/23531573
- **Lidarr: no encontrado.** Su FAQ propone corregir el dato en MusicBrainz y hacer *refresh* del artista; no
  documenta cómo sigue un merge.
  - [oficial] https://wiki.servarr.com/Lidarr_FAQ
- **YouTube Music, Apple Music, Deezer y Tidal:** no investigados en esta pasada.

## 4. MusicBrainz: merge y redirección del MBID

**Estructura y comportamiento [oficial]**

- La política es **fusionar en lugar de borrar**: al borrar, los identificadores referenciados fuera dejan de ser
  válidos, y al fusionar, siguen funcionando.
- Tras un merge, **todas las referencias a las entidades fusionadas se redirigen a la entidad destino**. Los MBIDs
  antiguos **redirigen** al destino.
- **Una entidad puede tener más de un MBID**: el suyo más los de las entidades que absorbió. El MBID es permanente.
- El merge es una **edición destructiva** porque puede perder datos. La documentación consultada **no dice que se
  pueda deshacer**.
- En artistas, el nombre mal escrito se conserva como **alias**, lo que evita que se vuelva a crear, y como
  *artist credit* si no se actualizan los créditos.

**Textos exactos**

- *«When an entity is merged into another, its MBIDs redirect to the other entity»*
- *«An entity can have more than one MBID»*
- *«Merging is considered a Destructive_Edit, because some data can be lost»*
- *«the old identifiers will forward to the entity it is merged into»*

**Fuentes**

- [oficial] https://musicbrainz.org/doc/MusicBrainz_Identifier
- [oficial] https://musicbrainz.org/doc/Merge
- [oficial] https://musicbrainz.org/doc/Merge_Rather_Than_Delete

---

## Conclusiones para Melora

Las conclusiones **(F)** se derivan de las fuentes. Las marcadas **(P)** son **propuesta propia**.

1. **(F) Redirigir, no borrar.**
   - MusicBrainz conserva el ID antiguo como redirección y Spotify opera sobre el ID original (`linked_from`).
   - Para Melora: `merged_into_id` actúa como redirección. La fila absorbida no se borra y las búsquedas por su
     ID, o por su MBID, llevan a la superviviente.
   - Encaja con ADR-0025, que dice: «dos artistas del catálogo con el mismo MBID conviven hasta el merge».
2. **(F, mejorado como P) Los datos de usuario no se pierden con el merge.**
   - Spotify falla justo aquí (likes que no se transfieren) y es la queja más repetida. Jellyfin también deja los
     favoritos partidos.
   - Melora debería migrar o resolver likes, follows, historial y entradas de playlist de **cada usuario** a la
     entidad superviviente.
   - Si un usuario tenía ambas, se **deduplica** su like o follow sin crear filas dobles. El orden y las fechas de
     las playlists se conservan.
3. **(F) El merge es un acto de catálogo, no del oyente.**
   - En Spotify lo corrigen el artista o el soporte; en Plex, el admin.
   - En Melora lo hace el Owner o un administrador, sobre el catálogo compartido. El usuario normal no fusiona.
   - **(P)** El merge **no debe revelar** qué usuarios tenían like o follow en la entidad absorbida: ni en el
     diálogo de confirmación ni en el registro de auditoría, salvo como recuentos agregados.
4. **(F) Nunca sustituir en silencio por otra versión.** En Spotify la sustitución silenciosa en playlists
   (directo por estudio) es una queja recurrente. Fusionar solo une lo que **es la misma entidad**. Single,
   álbum y remaster siguen siendo grabaciones o lanzamientos distintos, salvo decisión explícita.
5. **(P) Reversibilidad acotada.**
   - MusicBrainz no documenta la vuelta atrás y Plex la tiene a medias.
   - Propuesta: guardar en el registro del merge el mapa de qué filas de usuario se movieron, para poder
     deshacerlo sin ambigüedad, al menos durante un tiempo.
   - Si no, decirlo claro en la confirmación, como hace MusicBrainz al tratarlo como edición destructiva.
6. **(F) Conservar el nombre absorbido como alias** del superviviente, como hace MusicBrainz, para que la búsqueda
   y la importación posterior no recreen el duplicado.
