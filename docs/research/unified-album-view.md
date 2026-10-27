# Investigación: una única vista de álbum (D-262)

Fecha de verificación: **2026-10-27**. Investigación de producto/arquitectura (no implementa nada).

Pregunta del owner: con D-262 el cliente pasa a tener **una** vista de álbum, rellenada «de forma
inteligente» por el servidor sea cual sea la fuente (copia guardada, proveedor en vivo, álbum que solo
existe en el servidor). ¿Cómo lo resuelve la industria y es esa la mejor idea?

Hoy hay dos endpoints:

- `GET /api/v1/external/albums/{browse_id}`: clave `MPREb_…` de YouTube Music. Si `album_provider_ref`
  tiene una copia, se sirve desde ella sin llamar al proveedor; si no, se lee YouTube Music en vivo.
- `GET /api/v1/albums/{id}`: clave UUID local, para álbumes que solo existen en el servidor.

Leyenda de fuentes: **[oficial]** = documentación del fabricante; **[terceros]** = foros, blogs o
wrappers; **[no verificado]** = conocimiento previo que no he podido confirmar en esta sesión.

---

## 1. Spotify

**Identidad.** Cada álbum del catálogo tiene un URI `spotify:album:{id}` con un id base-62, y es lo
que se usa en toda la API y en los enlaces profundos [oficial]
(<https://developer.spotify.com/documentation/web-api/concepts/spotify-uris-ids>). La página del álbum
es **una sola** y se abre igual desde la búsqueda, el artista, la biblioteca o un enlace: la clave es
siempre el URI del catálogo.

**Biblioteca = referencias, no copias.** «Saved albums» (`GET /me/albums`) devuelve objetos
`{added_at, album}`: el álbum es el objeto del catálogo y la biblioteca solo añade la fecha y el hecho
de estar guardado [oficial, endpoint conocido; no lo he vuelto a abrir hoy]. No existe un «álbum de
biblioteca» con otro id.

**Versiones regionales: track relinking** [oficial]
(<https://developer.spotify.com/documentation/web-api/concepts/track-relinking>):

- Una misma canción puede tener varias versiones en el catálogo, cada una licenciada para mercados
  distintos. Con `market`, la API sustituye la pista que no está disponible por otra versión que sí lo
  está, y la marca con `linked_from` (la pista original).
- **Lo que importa para Melora:** Spotify exige que las acciones (guardar, quitar de una lista) usen
  el **id original** de `linked_from`, no el de la versión que suena. O sea: **la identidad estable es
  la que guardó el usuario; la versión que se sirve es un detalle de resolución del servidor.**
- Si no hay alternativa, `is_playable: false` y un objeto `restrictions` (`{"reason": "market"}`),
  pero **los metadatos del original se siguen devolviendo**.

**Álbum que desaparece del catálogo.** Sin documentación oficial encontrada. Según los foros de
Spotify [terceros] (<https://community.spotify.com/t5/Your-Library/Songs-greyed-out/td-p/4858344>,
<https://community.spotify.com/t5/Content-Questions/Why-are-my-tracks-greyed-out-and-no-longer-available/td-p/4673436>),
lo guardado **sigue en la biblioteca, en gris y sin poder reproducirse**, y vuelve a la normalidad si
el contenido regresa. El propio foro sugiere añadirlo como fichero local si se tiene.

**Ficheros locales** [oficial] (<https://developer.spotify.com/documentation/web-api/concepts/playlists>):
llevan `is_local: true` y un URI especial `spotify:local:{artist}:{album}:{track}:{duración}`; el
álbum tiene `id`, `uri` y `href` **a null**. Es decir: **en Spotify un fichero local no tiene página de
álbum**. No unifica lo local con el catálogo: lo deja como ciudadano de segunda.

**Conclusión Spotify:** un único id canónico (el del catálogo), la biblioteca son referencias, la
sustitución de versiones la hace el servidor sin cambiar la identidad que el usuario guardó, y lo que
se cae del catálogo se muestra en gris, no se borra.

## 2. Apple Music

Apple es el caso más parecido a Melora, porque **sí** tiene dos espacios de identificadores:

- Catálogo: `GET /v1/catalog/{storefront}/albums/{id}`, id numérico.
- Biblioteca: `GET /v1/me/library/albums/{id}`, id con prefijo `l.` (p. ej. `l.sticiFl` en el
  ejemplo oficial) [oficial] (<https://developer.apple.com/documentation/applemusicapi/get-a-library-album.md>).
  La biblioteca incluye material subido/emparejado por el usuario que puede no existir en el catálogo.

**Cómo se relacionan.** El objeto `LibraryAlbums.Relationships` tiene `artists`, `tracks` y
**`catalog`**: «a relationship from the library album to its associated catalog content» [oficial]
(<https://developer.apple.com/tutorials/data/documentation/applemusicapi/libraryalbums/relationships-data.dictionary.md>).
En el otro sentido, el álbum del catálogo tiene una relación `library` hacia el álbum de biblioteca
asociado [oficial, según el diccionario de relaciones de `Albums`]
(<https://developer.apple.com/tutorials/data/documentation/applemusicapi/albums/relationships-data.dictionary.md>).

En la sesión WWDC21 «Meet the Apple Music API» (10293) Apple explica que catálogo y biblioteca son
**espacios de claves separados**, que `relate=catalog` da el id de catálogo de un id de biblioteca y
`relate=library` el inverso, que la correspondencia catálogo→biblioteca **es personal** (requiere el
token del usuario) y que leer del catálogo es más rápido, así que la relación de biblioteca debe
pedirse solo cuando hace falta [oficial, citado vía resumen de búsqueda]
(<https://developer.apple.com/videos/play/wwdc2021/10293>; la sesión 10293 es la del API).

**Fallo conocido** [terceros, foro de desarrolladores de Apple]
(<https://developer.apple.com/forums/thread/730141>): para algunos álbumes de biblioteca
`/me/library/albums/{id}/catalog` devuelve 404 «No related resources»; el arreglo que cuentan es quitar
y volver a añadir el álbum. Lección: **mantener el enlace biblioteca↔catálogo es un problema real de
datos**, no gratis.

**En la app** [no verificado en documentación]: la página del álbum es una sola visualmente; si el
álbum está en la biblioteca muestra el estado «añadido» y las pistas descargadas, y desde la biblioteca
se puede saltar al álbum completo del catálogo. Lo que la app hace por dentro con los dos ids no está
documentado públicamente.

**Conclusión Apple:** dos tipos de id que conviven, con **relaciones explícitas** en la respuesta para
pasar de uno a otro. El cliente decide qué endpoint llamar según el tipo de id que tiene.

## 3. YouTube Music, Tidal, Deezer

**YouTube Music** (vía ytmusicapi, [terceros, wrapper no oficial])
(<https://ytmusicapi.readthedocs.io/en/stable/reference/uploads.html>): los álbumes del catálogo usan
`browseId` `MPREb_…`; los álbumes **subidos por el usuario** usan otro tipo de página
(`FEmusic_library_privately_owned_release_detail…`) y otro método (`get_library_upload_album`). Es
decir, **el propio YouTube Music mantiene dos tipos de página** para catálogo y subidas, y no las
fusiona [comportamiento de la app: no verificado].

**Tidal y Deezer:** no he encontrado documentación pública útil sobre unificación biblioteca/catálogo;
en ambos la biblioteca son favoritos que apuntan a ids del catálogo, como en Spotify [no verificado].

## 4. Híbridos autoalojados (local + catálogo remoto)

**Plex/Plexamp + TIDAL** (integración **terminada el 28-10-2024**) [terceros, foros de Plex]
(<https://forums.plex.tv/t/tidal-integration-ending/886456>,
<https://forums.plex.tv/t/music-from-tidal-still-in-library/894568/2>):
- Los álbumes de TIDAL se podían «añadir a la biblioteca», que los **fusionaba** con la colección local
  como marcadores (placeholders); al acabar la integración esos marcadores **no se borraron solos**.
- Problemas reportados repetidamente: álbumes con pistas de menos según desde dónde se entraba, dos
  versiones del mismo álbum tras añadirlo (una sin reproducir), «añadir» que no hacía nada
  (<https://forums.plex.tv/t/missing-album-from-tidal-in-plex/649868>). Lección: **fusionar en la misma
  entidad un álbum local y uno remoto con identidades heurísticas produce duplicados y huecos**, y
  materializar marcadores del proveedor deja basura cuando el proveedor desaparece.

**Music Assistant** (Home Assistant) — el modelo más cercano a lo que pide el owner [oficial]
(<https://www.music-assistant.io/music-providers/>):
- «Everything you add is combined into a single library»; intenta enlazar las copias de varias fuentes
  «so you see one entry rather than three», pero el enlace solo ocurre si hay metadatos suficientes y
  «it is not guaranteed». Hay un botón manual para forzar el enlace.
- Reproduce «the best quality version available» entre las fuentes enlazadas.
- Identificadores: URIs con esquema de fuente, `library://album/20` para la biblioteca o el URI del
  proveedor [oficial, docs de Home Assistant] (<https://home-assistant.io/integrations/music_assistant>);
  cada ítem de biblioteca lleva sus «provider mappings», visibles en la UI
  (<https://www.music-assistant.io/usage>). La API resuelve con `item_by_uri` y con pares
  `(item_id, provider)` donde `provider=library` es la biblioteca [terceros, página no oficial].
- Para la identidad usa MusicBrainz Release Group y, en pistas, ISRC
  (<https://www.music-assistant.io/metadata/media-items/>).

**Navidrome** (solo local) [oficial] (<https://navidrome.org/docs/usage/configuration/persistent-ids/>):
id persistente de álbum configurable; por defecto
`musicbrainz_albumid|albumartistid,album,albumversion,releasedate` (MBID si existe, si no, una huella
de campos). Cambiar la fórmula reasigna ids **conservando** listas, estrellas, valoraciones y
contadores. Lección: **el id del cliente es un id propio del servidor, y los ids externos son
entradas para calcularlo, no la clave**.

**Jellyfin** [oficial, SDK]
(<https://typescript-sdk.jellyfin.org/interfaces/generated-client.AlbumInfo.html>): cada ítem tiene su
GUID propio y un diccionario `ProviderIds` (MusicBrainz, etc.). Mismo patrón: id interno + mapa de ids
externos.

**Lidarr** [no verificado hoy]: identidad = MusicBrainz release group (`foreignAlbumId`), y el
catálogo local se cuelga de ella.

**Spotube** [no investigado a fondo]: cliente sin servidor propio; delega la identidad en el proveedor
de metadatos, así que no aporta a la unificación.

## 5. Patrones de diseño de API

- **Alias que resuelven al canónico — Google AIP-122** [oficial] (<https://google.aip.dev/122>):
  «APIs may provide programmatic aliases for common lookup patterns» (p. ej. `users/me`), pero
  «all data returned from the API must use the canonical resource name». Traducido: se puede aceptar
  un `browse_id` como forma de llegar, pero la respuesta dice cuál es el id canónico.
- **Relaciones explícitas entre espacios de ids** (Apple): dos recursos, cada uno sabe del otro.
- **Id original estable + versión resuelta** (Spotify relinking): lo que se guarda es la identidad
  pedida; lo que se sirve puede ser otra cosa, marcada (`linked_from`).
- **Redirección HTTP 3xx al canónico**: habitual en web pública; en una API con token añade una ida y
  vuelta y el cliente igualmente tiene que reescribir su ruta. Para un cliente propio, devolver el
  canónico en el cuerpo es más simple.
- **BFF / fachada en el cliente**: un repositorio del cliente elige el endpoint según el tipo de id.
  Barato, pero deja la «inteligencia» en el cliente (y en Melora, duplicada entre móvil y escritorio si
  no se comparte bien).
- **`source`/procedencia en la respuesta**: Music Assistant expone los mappings; Spotify expone
  `is_playable`/`restrictions`/`linked_from`. Sirve para que la UI explique (gris, «no disponible»,
  «versión de otra región») sin adivinar.

---

## 6. Opciones para Melora

Hechos de partida: el catálogo es global y compartido; lo privado (guardados, historial) va por usuario;
`album_provider_ref` ya enlaza `browse_id → álbum local`; D-261 ya hace que el cliente sustituya la
página externa por la del catálogo cuando hay copia.

### Opción A — Un endpoint con referencia tipada, canónico en la respuesta (patrón AIP-122 + Apple)

- **Ruta del cliente:** `/album/{ref}`, donde `ref` es `yt:MPREb_…` o el UUID local (o `local:{uuid}`).
- **Endpoint:** `GET /api/v1/albums/{ref}` (o `GET /api/v1/albums/resolve?ref=…`). El servidor decide:
  1. UUID → álbum local.
  2. `yt:` con fila en `album_provider_ref` → copia local, cero llamadas al proveedor (lo de hoy).
  3. `yt:` sin copia → YouTube Music en vivo.
- **Respuesta:** el álbum + `canonical_ref` (UUID si existe copia local, si no el `yt:`), `source`
  (`local` | `provider`), `provider_refs` (lista de ids externos conocidos) y, por pista,
  disponibilidad (descargada / remota / no disponible).
- El cliente, si `canonical_ref` ≠ `ref` pedido, **reemplaza** la ruta (sin apilar), como D-261 hace hoy.
- **Varias fuentes:** gana la copia local; el proveedor solo se consulta si no hay copia. (Mostrar
  «pistas que faltan respecto a YouTube» al estilo Plex es una mejora posterior y opcional.)
- **Enlaces, historial, «Recently played»:** se guarda el `canonical_ref` del momento; un `yt:` antiguo
  sigue resolviendo siempre a través de `album_provider_ref` (alias permanente), así que nada se rompe
  cuando más tarde se descarga el álbum.
- **Pros:** una pantalla, un endpoint, cero escrituras al leer, la inteligencia en el servidor, los
  dos endpoints actuales pueden quedar como implementación interna o alias.
- **Contras:** el cliente sigue viendo dos formas de id (como en Apple); el historial puede contener el
  mismo álbum con dos refs si se guardó antes y después de la copia (se resuelve normalizando al leer).

### Opción B — Id canónico único: se materializa una fila local al visitar (patrón Navidrome/Jellyfin)

- **Ruta del cliente:** siempre `/album/{uuid}`.
- Al abrir algo de YouTube, el cliente llama `POST /api/v1/albums/resolve {provider: yt, browse_id}` y
  el servidor **crea o encuentra** un álbum local (aunque sea un esqueleto sin pistas descargadas) con
  su fila en `album_provider_ref`, y devuelve el UUID. Luego `GET /api/v1/albums/{uuid}` se rellena
  desde la copia o desde el proveedor.
- **Pros:** un único tipo de id en todo el cliente (como Spotify); historial, guardados y enlaces
  estables por construcción.
- **Contras:** **una lectura provoca una escritura** en el catálogo compartido; cada álbum hojeado deja
  una fila (crecimiento, limpieza, y la lección de Plex: marcadores que sobreviven a su fuente); hay que
  definir qué es un álbum «esqueleto» frente a uno real en todas las consultas existentes; y crear
  filas por visitas de un usuario en un catálogo compartido roza la invariante de no filtrar actividad
  privada. Es un cambio de modelo de datos y necesitaría ADR.

### Opción C — Dos endpoints, una pantalla, fachada en el cliente (BFF ligero)

- Se mantienen los dos endpoints tal cual; un repositorio del cliente elige según el tipo de id y
  devuelve un modelo de vista común; la pantalla es una.
- **Pros:** el cambio más pequeño; casi es lo que ya existe tras D-261.
- **Contras:** la decisión de fuente se reparte entre cliente y servidor; cada regla nueva («si la copia
  está incompleta, completa con YouTube») hay que hacerla en los dos lados; no cumple del todo el
  «rellenado por el servidor» que pide D-262.

### Recomendación

**Opción A.** Es lo que hacen los dos sistemas de referencia que mezclan espacios de ids: Apple
(dos ids, relaciones explícitas) y la regla de AIP-122 (acepta alias, responde con el canónico), con
la lección de Spotify de que la identidad que el usuario guardó no cambia aunque la versión servida
sí. Mantiene la invariante de lectura sin escrituras y no reabre el modelo de datos. Spotify consigue
un único id (Opción B) porque **él es el catálogo**; Melora no lo es, y los que lo intentaron fusionando
fuentes remotas en la biblioteca (Plex+TIDAL) heredaron duplicados y restos.

Lo que A deja abierto y conviene decidir con el owner:

1. Forma exacta del `ref` (`yt:MPREb_…` explícito, o detección por formato).
2. Si un álbum guardado cuya fuente desaparece de YouTube se muestra en gris con los metadatos que
   había (como Spotify) — exige guardar una instantánea mínima de metadatos.
3. Si se muestra la diferencia entre la copia local y el álbum de YouTube (pistas que faltan).
4. Normalización del historial cuando un mismo álbum aparece con dos refs.
