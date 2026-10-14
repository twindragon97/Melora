# Investigación UX de búsqueda — Q2, Q3, Q4, Q5, Q7 de M7

**Fecha de verificación:** 2026-10-14.
**Para:** las preguntas de `docs/specifications/m7-search.md` §6. Las decide el
owner; este documento sólo dice qué hacen otras apps y con qué respaldo.
**Regla aplicada:** `.claude/rules/look-at-spotify-first.md` (Spotify primero,
luego YouTube Music y Apple Music).

**Límites del método.** No se han visto las apps. No hay capturas propias. Las
páginas de la comunidad de Spotify (`community.spotify.com`) no se pudieron leer
directamente (al descargarlas sólo llega el título); lo que se cita de ellas
viene de **resúmenes del buscador** y se marca así. La guía oficial de Apple
para iPhone tampoco se pudo leer (sólo llega la navegación); se usa la guía
oficial de Apple Music **web**, que describe los mismos controles.

### Niveles de fuente

| etiqueta | qué es |
|---|---|
| **Oficial (ayuda)** | Páginas de ayuda del fabricante: `support.spotify.com`, `support.apple.com`, `support.google.com/youtubemusic`, `developer.spotify.com`. |
| **Oficial (Spotify Research)** | Artículos científicos firmados por Spotify. Son de primera mano, pero describen el sistema, no la interfaz de una versión concreta. |
| **Terceros (leído)** | Prensa o blogs leídos directamente. |
| **Terceros (vía resumen)** | Foros/moderadores vistos sólo en el resumen del buscador; no se leyó el hilo. El valor más bajo. |

En cada pregunta se separa la **estructura** (qué secciones hay, qué pasa al
tocar) de los **textos exactos** (nombres de chips, etiquetas), que cambian
entre versiones.

---

## Q2 · Pestañas o chips por tipo (All / Songs / Artists / Albums)

| app | comportamiento | fuente | nivel |
|---|---|---|---|
| Spotify | Busca entre canciones, álbumes, artistas, audiolibros, listas, podcasts, géneros, estados de ánimo y perfiles. | Spotify, «Search» | Oficial (ayuda) |
| Spotify | Operadores de texto `artist:`, `album:`, `track:`, `year:`, `genre:`, `label:`, `tag:` para acotar por tipo desde la propia consulta. | Spotify, «Search» | Oficial (ayuda) |
| Spotify | La imagen del artista sale «en los resultados de búsqueda junto al nombre del artista»; si no tiene, se usa la portada de su último lanzamiento. Es el único dato oficial encontrado sobre cómo es una fila de artista. | Spotify for Artists, «Managing your artist images» | Oficial (ayuda) |
| Spotify | Chips de filtro bajo la barra (2021): Top, Artists, Songs, Playlists, Albums, Podcasts & Shows, Episodes, Profiles. Por defecto sigue mostrando una lista curada de resultados principales, «con las opciones más comunes primero». | RouteNote, 21-05-2021 | Terceros (leído) |
| Spotify | La imagen del artista se recorta en círculo en el perfil y en resultados. | Moda (guía de tamaños) | Terceros (leído en resumen; no es especificación de Spotify) |
| Spotify | Vista por defecto: un «resultado principal» (a menudo artista, álbum o lista, no canción) y, al lado, canciones; filas de canción con portada, título y artista (y en algunas versiones álbum y duración). Usuarios cuentan cambios de cuadrícula a lista. | Hilos «Top result of any search…», «Search UI broke» | Terceros (vía resumen) |
| YouTube Music | Además de los filtros de catálogo, un filtro **Library** (2021) con un **selector secundario** para acotar a artistas, álbumes o canciones. | 9to5Google, 29-07-2021 | Terceros (leído) |
| Apple Music | Su guía web no enumera las categorías de resultado: «los resultados aparecen en la ventana principal». | Apple, «Search for music in Apple Music on the web» | Oficial (ayuda) |

**Estructura (consistente en las fuentes):** Spotify tiene una vista por defecto
mezclada con un resultado destacado más secciones por tipo, y chips que acotan a
un solo tipo. **Textos (pueden variar):** la lista exacta de chips es de 2021.

**Qué opción de §6 respalda cada app:**
- **Spotify:** respalda la *estructura* de **C** (los tipos existen con su vista
  propia y la vista por defecto los mezcla). No dice nada sobre entregar por
  fases, así que ni respalda ni contradice **A** o **B**.
- **YouTube Music / Apple Music:** no aportan nada específico sobre el orden de
  entrega.

**No averiguado:**
- Diseño oficial de una fila de álbum (qué metadatos lleva: año, artista,
  etiqueta «Album»).
- Si la imagen redonda del artista es oficial: sólo la afirma un tercero.
- Qué decide qué tipo sale como «resultado principal»; sólo hay quejas de usuarios.
- Los chips actuales de 2026.

---

## Q3 · Búsquedas recientes

| app | comportamiento | fuente | nivel |
|---|---|---|---|
| Spotify | El autocompletado sugiere a partir de términos populares, **tu historial de búsquedas** y nombres reconocidos de artistas, canciones o podcasts. | Spotify, «Search autocomplete» | Oficial (ayuda) |
| Spotify (versión antigua) | La lista «Recent searches» guarda **los resultados que tocaste o reprodujiste** (canciones/artistas), **no** lo que escribiste sin tocar nada. Una canción reproducida desde la propia lista de resultados no aparece. | Hilos de moderadores, «Recent searches almost never being recorded», «Recent Searches do not show songs anymore» | Terceros (vía resumen); hilos de ~2023-2024 |
| Spotify (versión antigua) | El historial de búsquedas es **propio de cada dispositivo**: formatear el PC lo pierde. | Hilo de moderador, «Historial de búsqueda reciente» | Terceros (vía resumen) |
| Spotify (mobile) | Botón **«Clear recent searches»** al pie de la lista: borra todas. En escritorio, clic derecho sobre un elemento → «Remove from Recently Searched». | Treblab (blog) | Terceros (vía resumen) |
| Spotify (versión 2025) | Una idea marcada **implementada el 24-07-2025**: la nueva barra de búsqueda móvil autocompleta con búsquedas pasadas que **se sincronizan entre dispositivos** y no se podían borrar; ahora sí se pueden borrar. Un comentario dice que hay que borrarlas **una a una deslizando** después de escribir y pide un «borrar todo» como el «Clear recent searches» ya existente. | Spotify Idea Exchange, «Let users completely delete their search history (even keywords)» | Terceros (vía resumen); el anuncio de estado es del equipo de Spotify, pero no se leyó |
| Apple Music | Al tocar el campo de búsqueda se puede elegir «algo que buscaste recientemente, como una canción, un artista o un álbum». | Apple, «Search for music in Apple Music on the web» | Oficial (ayuda) |
| Apple Music | En iPhone, «Clear» y luego «Clear Recent Searches»; según una guía de 2016, **no** se pueden borrar de una en una. | iGeeksBlog; iDownloadBlog (2016) | Terceros (vía resumen) |

**Contradicción con fecha, sin resolver:** en Spotify parece haber **dos cosas
distintas**. (1) La lista «Recent searches», que guarda **elementos tocados**,
según moderadores de ~2023-2024 **por dispositivo**, con «borrar todo» en móvil.
(2) Desde 2025, un historial de **términos escritos** usado por el
autocompletado, **sincronizado**, que se borra **uno a uno**. Ninguna fuente
oficial describe ninguna de las dos listas.

**Cuántas:** ninguna fuente da una cifra para búsquedas recientes. (El «50» que
aparece en la ayuda oficial «Recent activity» es de **canciones escuchadas**, no
de búsquedas.)

**Qué opción de §6 respalda cada app:**
- **Spotify (versión antigua, terceros):** se parece a **C** (local, no sincroniza).
- **Spotify (2025, terceros):** se parece a **B** en que sincroniza, pero lo que
  sincroniza son términos escritos.
- **Apple Music (oficial):** guarda elementos (canción, artista, álbum); la
  ayuda no dice si sincroniza.
- Ninguna fuente dice nada sobre **A** (dejarlo fuera); las tres apps tienen la
  función.

**No averiguado:**
- Cuántas guarda cada app.
- Si en Spotify 2026 la lista de recientes y el historial del autocompletado son
  una sola cosa o dos.
- Si Apple Music sincroniza los recientes entre dispositivos.
- YouTube Music: no se buscó.

---

## Q4 · «Browse» en la pantalla de búsqueda en reposo

| app | comportamiento | fuente | nivel |
|---|---|---|---|
| Spotify | «Genres» y «Moods» son tipos que se pueden buscar. | Spotify, «Search» | Oficial (ayuda) |
| Spotify | La Web API tiene «categorías usadas para etiquetar elementos en Spotify (por ejemplo, en la pestaña "Browse")»; cada categoría tiene id, nombre e iconos. El endpoint está marcado **Deprecated**. | Spotify for Developers, «Get Several Browse Categories» | Oficial (ayuda) |
| Spotify | Rediseño de 2018: la página Search incorpora lo que antes era Browse (géneros favoritos, música para un estado de ánimo). | Newsroom Spotify (2018) y prensa | Oficial (newsroom) + terceros (vía resumen) |
| Spotify | En Search aparecen géneros y estados de ánimo mezclados («sleep», «workout», «focus»…); al tocar uno se abre una página con **listas de reproducción** y luego artistas destacados. Géneros y estados de ánimo van mezclados y no se pueden separar. | Hilos de la comunidad | Terceros (vía resumen) |
| Spotify | Hay rejillas desplazables en Search con clips Canvas de pistas de los géneros favoritos. | Newsroom, «new Spotify experience» | Oficial (newsroom) (vía resumen) |
| Apple Music | Desde Search se puede «elegir un género, estado de ánimo o actividad, como Dance o Fitness». | Apple, «Search for music in Apple Music on the web» | Oficial (ayuda) |

**Estructura:** en Spotify y Apple Music, la búsqueda en reposo enseña
**categorías curadas** (géneros, estados de ánimo y actividades mezclados, más
podcasts en Spotify). Una categoría es una **etiqueta editorial**, no el género
de cada pista. Al tocarla se abre una **página de la categoría** con contenido
(listas, según terceros), no una búsqueda de texto. **Textos:** los nombres
concretos («Dance», «Fitness», «sleep») son ejemplos y cambian.

**Qué opción de §6 respalda cada app:**
- **Spotify / Apple Music:** su estructura (categoría → página con contenido
  curado) es más parecida a **C** que a **B**. **B** (una búsqueda de texto con
  el nombre del género) no aparece en ninguna fuente. Ojo: ninguna de las dos
  apps saca la categoría del género de cada pista, que es lo que exigiría C con
  iTunes; las suyas son editoriales.
- Nada sobre **A**.

**No averiguado:**
- Qué hay exactamente dentro de la página de una categoría en Spotify en 2026
  (sólo terceros: listas y artistas).
- Por qué está deprecado el endpoint de categorías (la página no lo explica).
- YouTube Music (su «Moods & genres» vive en Explore, no en Search): no verificado.

---

## Q5 · Mezclar lo propio con lo del catálogo

Spotify no sirve aquí: sólo tiene un catálogo.

| app | comportamiento | fuente | nivel |
|---|---|---|---|
| Apple Music | El usuario elige **antes o durante la búsqueda** el ámbito: «Apple Music» o «Your Library». Son dos búsquedas separadas, no una lista mezclada. | Apple, «Search for music in Apple Music on the web»; guía iPhone iOS 12 (vía resumen) | Oficial (ayuda) |
| Apple Music | En 2015 las mismas dos pestañas se llamaban «My Music» y «Apple Music». | iMore, 22-08-2015 | Terceros (leído) |
| YouTube Music | «Para buscar música que has subido, toca "Uploads" **después de buscar**.» Las subidas son un ámbito aparte del catálogo. | YouTube Music Help, «Upload music to your YouTube Music library» | Oficial (ayuda) |
| YouTube Music | Si la misma subida se repite, se borran los duplicados **de tu biblioteca** (duplicados entre subidas, no entre subida y catálogo). | Mismo artículo | Oficial (ayuda) |
| YouTube Music | Filtro **Library** junto a «YT Music» y «Uploads». Enseña lo que guardaste o marcaste con un pulgar arriba; lo que sólo está en subidas parece quedar fuera. | 9to5Google, 29-07-2021 (el artículo es ambiguo sobre qué filtro es cuál) | Terceros (leído) |
| YouTube Music | Las subidas se casan con el catálogo por huella de audio, así que a menudo ves la entrada del catálogo en vez de la subida. | Geekchamp (guía) | Terceros (vía resumen), sin verificar |

**Estructura (lo que pesa):** ni Apple Music ni YouTube Music **mezclan** lo
propio con el catálogo en una sola lista. Las dos **separan por ámbito**:
Apple antes de buscar, YouTube Music con un filtro después de buscar. Así que en
ninguna de las dos se plantea la pregunta «¿sale una vez o dos?» dentro de una
lista. Melora ya tiene esa separación (dos secciones), pero las enseña **a la vez**,
que es justo lo que ninguna de las dos hace.

**Qué opción de §6 respalda cada app:** ninguna fuente respalda directamente
**A**, **B** ni **C**, porque ninguna enseña los dos ámbitos a la vez. Lo más
cercano es que las dos apps permiten que la misma canción aparezca en los dos
ámbitos (un resultado en cada búsqueda), lo que **dentro de cada ámbito**
equivale a no deduplicar entre ellos.

La subpregunta de privacidad de Q5 (pista materializada por otro usuario sin
audio) no tiene equivalente en estas apps: su biblioteca es por usuario.

**No averiguado:**
- Cómo marca Apple Music, dentro de los resultados del **catálogo**, una canción
  que ya está en tu biblioteca. Sólo se encontró un complemento de un cliente de
  terceros (Cider) que añade una marca; no es Apple.
- Cómo trata YouTube Music una subida que coincide con una pista del catálogo.
  Sólo hay una guía de terceros sin verificar.
- Si alguna app de streaming enseña biblioteca y catálogo a la vez en una misma
  pantalla de resultados.

---

## Q7 · Cuándo se busca: al teclear o al confirmar

| app | comportamiento | fuente | nivel |
|---|---|---|---|
| Spotify | La búsqueda de Spotify es *instant search*: «los resultados tienen que actualizarse **con cada pulsación**». | Spotify Research, «Neural Instant Search for Music and Podcasts» (KDD 2021, blog del 30-08-2021) | Oficial (Spotify Research) |
| Spotify | «Los sistemas de *instant search* enseñan resultados con cada pulsación»; los registros contienen sobre todo **prefijos incompletos**. Se prueban sugerencias aparte («Related Searches»). | Spotify Research, «Bootstrapping Query Suggestions in Spotify's Instant Search System» (SIGIR 2023) | Oficial (Spotify Research) |
| Spotify | El autocompletado sugiere contenido mientras escribes, «tras escribir sólo unas pocas letras», a partir de términos populares, tu historial y nombres reconocidos. Es un artículo de ayuda **aparte** del de resultados. | Spotify, «Search autocomplete» | Oficial (ayuda) |
| Spotify | Un moderador: al empezar a buscar, la app enseña automáticamente resultados de lo que escribes. Usuarios se quejan de que el foco salta al primer resultado mientras teclean. | Hilo «Autocomplete stops after typing a single letter» | Terceros (vía resumen) |
| Apple Music (web) | Escribes, eliges ámbito y luego **«seleccionas una sugerencia o pulsas Return»**: primero sugerencias, y la búsqueda se lanza al confirmar. | Apple, «Search for music in Apple Music on the web» | Oficial (ayuda) |

**Estructura:** Spotify enseña **resultados mientras se escribe**, más una capa
de **sugerencias de autocompletado** que es una cosa distinta de los resultados.
Apple Music web hace lo contrario: **sugerencias** mientras se escribe y los
**resultados al confirmar**. **Textos:** ninguno relevante.

**Qué opción de §6 respalda cada app:**
- **Spotify:** respalda «al teclear» para todo, que es la forma de **B**. No
  publica cifras de *debounce* ni de mínimo de caracteres (no se buscaron, como
  pedía el encargo).
- **Apple Music:** se parece a **C** (resultados al confirmar), pero con
  sugerencias mientras se escribe, cosa que §6 no recoge como opción.
- **A** (local al teclear y externa con retardo) no aparece en ninguna fuente: es
  una solución propia, porque ninguna de estas apps tiene dos fuentes con costes
  distintos.

**No averiguado:**
- Si la app actual de Apple Music para iPhone (no la web) también espera a la
  confirmación.
- YouTube Music: no se buscó.

---

## Enlaces

### Oficiales (ayuda)
- Spotify, «Search»: https://support.spotify.com/us/article/search/
- Spotify, «Search autocomplete»: https://support.spotify.com/us/article/search-autocomplete/
- Spotify, «Recent activity» (canciones escuchadas, no búsquedas): https://support.spotify.com/sk-en/article/recent-activity
- Spotify for Artists, «Managing your artist images on Spotify»: https://support.spotify.com/us/artists/article/managing-your-artist-images-on-spotify/
- Spotify for Developers, «Get Several Browse Categories» (Deprecated): https://developer.spotify.com/documentation/web-api/reference/get-categories
- Apple, «Search for music in Apple Music on the web»: https://support.apple.com/guide/music-web/search-for-music-apdmca22e054/web
- Apple, «Search for music on iPhone» (no se pudo leer el cuerpo): https://support.apple.com/guide/iphone/search-for-music-iph4b506b24d/ios
- Apple, guía iPhone iOS 12 (vía resumen): https://support.apple.com/en-euro/guide/iphone/iph4b506b24d/12.0/ios
- YouTube Music Help, «Upload music to your YouTube Music library»: https://support.google.com/youtubemusic/answer/9716522?hl=en

### Oficiales (newsroom / Spotify Research)
- Newsroom Spotify, «new Spotify experience»: https://newsroom.spotify.com/tag/new-spotify-experience
- Newsroom Spotify, rediseño de escritorio y web (2021): https://newsroom.spotify.com/2021-03-25/introducing-a-new-spotify-experience-across-desktop-app-and-web-player/
- «Neural Instant Search for Music and Podcast», KDD 2021: https://doi.org/10.1145/3447548.3467188
- «Bootstrapping Query Suggestions in Spotify's Instant Search System», SIGIR 2023: https://doi.org/10.1145/3539618.3591827
- «Encouraging Exploration in Spotify Search through Query Recommendations», RecSys 2024: https://doi.org/10.1145/3640457.3688035

### Terceros (leídos)
- RouteNote, filtros de búsqueda en móvil (21-05-2021): https://routenote.com/blog/spotify-adds-filters-to-search-results-on-the-mobile-app/
- 9to5Google, filtro Library en YouTube Music (29-07-2021): https://9to5google.com/2021/07/29/youtube-music-library-search/
- iMore, buscar en Apple Music y en tu biblioteca (22-08-2015): https://imore.com/how-search-apple-music-and-your-music-library

### Terceros (sólo vía resumen del buscador)
- Spotify Idea Exchange, borrar el historial de búsqueda (implementada 24-07-2025): https://community.spotify.com/t5/Implemented-Ideas/Let-users-completely-delete-their-search-history-even-keywords/idi-p/7064167
- Comunidad Spotify, «Recent searches almost never being recorded»: https://community.spotify.com/t5/Desktop-Windows/Recent-searches-almost-never-being-recorded-desktop-W10/td-p/5638530
- Comunidad Spotify, «Recent Searches do not show songs anymore»: https://community.spotify.com/t5/Desktop-Windows/Recent-Searches-do-not-show-songs-anymore/td-p/5251257
- Comunidad Spotify, historial de búsqueda por dispositivo: https://community.spotify.com/t5/Accounts/Historial-de-b%C3%BAsqueda-reciente-Recent-search-history/m-p/4740240/highlight/true
- Comunidad Spotify, «Top result of any search always returns an album…»: https://community.spotify.com/t5/Desktop-Windows/Top-result-of-any-search-always-returns-an-album-an-artist-or-a/td-p/5264608
- Comunidad Spotify, «Search UI broke»: https://community.spotify.com/t5/Desktop-Windows/Search-UI-broke/m-p/5466937/highlight/true
- Comunidad Spotify, «Autocomplete stops after typing a single letter»: https://community.spotify.com/t5/Desktop-Windows/Autocomplete-stops-after-typing-a-single-letter/td-p/6731645
- Comunidad Spotify, Browse en Mac (oct. 2022): https://community.spotify.com/t5/Desktop-Mac/Where-is-Browse-section-on-Mac-desktop-app-Oct-2022/m-p/5441373
- Treblab, borrar el historial de Spotify: https://treblab.com/blogs/news/how-to-delete-spotify-history
- Moda, tamaños del perfil de artista de Spotify: https://moda.app/resources/sizes/spotify-artist-profile
- iGeeksBlog, borrar búsquedas recientes de Apple Music: https://www.igeeksblog.com/how-to-delete-recent-apple-music-searches/
- iDownloadBlog (2016): https://www.idownloadblog.com/2016/05/12/delete-recent-apple-music-search-history/
- Cider, complemento «Library Checkmark» (cliente de terceros, no Apple): https://marketplace.cider.sh/plugins/46
- Geekchamp, emparejado de subidas en YouTube Music: https://geekchamp.com/?p=259345
