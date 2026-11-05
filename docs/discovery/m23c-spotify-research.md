# M23c — Cómo lo hace Spotify: Radio, Artist mix, Genre mix, Home y guardar un mix

Verificado el **2026-11-05** con búsqueda web. Lo complementa, sin repetirlo, `docs/discovery/m23-spotify-mixes.md` (`SP`).
Responde a las preguntas Q1-Q5 de `docs/discovery/m23c-inventory.md` §4.

Leyenda de fuentes: **[O]** ayuda o newsroom oficial de Spotify · **[O-ing]** blog de ingeniería o artículo científico de Spotify ·
**[T]** prensa de terceros · **[T-f]** foro de la comunidad (usuarios o moderadores, no documentación) · **(inferencia)** mía, sin
fuente. **Estructura** es lo que se repite en las fuentes y sirve para decidir. **Etiquetas** son textos de la interfaz: cambian entre
versiones y se tratan como propuestas que se pueden revisar.

Aviso general: la ayuda oficial actual de Mixes **sólo** habla del hub *Made For You* de Search. **No** hay documentación oficial de
qué estanterías tiene Home, cómo se llaman ni cuántas tarjetas lleva cada una. Lo que se dice aquí de Home viene de ingeniería y
terceros.

---

## Q1. Radio: ¿bajo demanda, tarjeta en Home o las dos?

**Estructura (decisión).**
- **Las dos.** La forma principal y documentada es **bajo demanda**: menú de una canción, artista o álbum → «Go to Radio» [O].
  Además, el sistema **sugiere** radios sin que el usuario las pida, a partir de los artistas escuchados hace poco: estanterías
  «Recommended Stations» en la antigua sección Radio y «Recommended Radios» en Home [T-f, hilos antiguos]. Un usuario dice que las
  radios sugeridas en Home **bajaron de unas 8 a una** [T-f]. En la página del artista, la sección «Featuring <artista>» puede llevar
  la radio del artista [T-f]. No se encontró documentación oficial de radios en Home.
- **Semilla:** una canción, un artista o un álbum [O]. La radio de **playlist** se retiró; la de canción, artista y álbum sigue [T-f,
  FAQ de la comunidad]. En lo sugerido, la semilla es un artista escuchado recientemente [T-f].
- **Tamaño:** unas **50 pistas** [T-f]. El dato viene del resumen del buscador sobre la FAQ de la comunidad, porque la página no cargó
  al abrirla, y de usuarios que dicen «50 justas». Para que no se acabe hace falta Autoplay (ver `SP` §2).
- **Renovación:** «se actualiza para seguir fresca» [O], sin calendario. Los usuarios se quejan de que se repite y de que no cambia
  durante semanas [T-f].
- **Guardar:** botón Añadir/Guardar → queda en Your Library, bajo Playlists; con Premium se puede descargar [O]. Ya está en `SP`.
- **Otra app — YouTube Music:** tiene una estantería «Recommended radios» en Home, hacia la mitad del feed, con radios **construidas
  a partir de varias influencias** y nombradas por grupo, por género y a veces por década [T, 9to5Google]. Es el precedente más
  cercano a la tarjeta de Radio que elige el sistema.

**Etiquetas (revisables).** «Go to Radio» [O]; «<Canción/Artista> Radio» como título (inferencia por uso habitual, no verificado);
«Recommended Stations» y «Recommended Radios» [T-f]; «Recommended radios» en YouTube Music [T].

**Confianza.** Alta en lo de bajo demanda, la semilla y que se puede guardar. Media en las ~50 pistas. **Baja** en las radios
sugeridas en Home dentro de Spotify (sólo hay foros y son antiguos). En YouTube Music, media.

**Para Melora (inferencia).** La tarjeta de Home que elige el sistema (opción A del inventario) **tiene precedente**: las radios
sugeridas de Spotify a partir de artistas recientes, y sobre todo «Recommended radios» de YouTube Music. Pero en Spotify lo central es
«Go to Radio» desde el menú. Elegir A sin B deja fuera la forma principal de Spotify, y eso conviene decirlo como decisión consciente.

---

## Q2. Artist mix («<Artista> Mix»)

**Estructura (decisión).**
- **Es un tipo distinto del Daily Mix.** La ayuda oficial los separa así [O]:
  - Daily Mixes: «recomendaciones personalizadas según tu gusto musical y tu ambiente en Spotify» (mezclan varios artistas).
  - Artist Mixes: «recomendaciones personalizadas **parecidas a la música de un artista concreto**».

  Los dos mezclan lo que ya se escucha con recomendaciones nuevas [O].
- **Cómo elige los artistas:** entre los que **más escuchas** [O, newsroom 2021]. No hay criterios publicados [T].
- **Cuántos:** «varias» por categoría [O, 2021]. **Seis** por categoría, de 50 canciones cada una, en el lanzamiento [T, RouteNote
  2021]. El número actual no está publicado.
- **Dónde:** en Search → *Made For You*, como una **fila por categoría**. En móvil se desliza la fila para ver más, y en escritorio hay
  «Show all» [O]. La ayuda **no menciona** Home ni la página del artista.
- **En la página del artista:** la sección «Featuring <artista>» lleva playlists editoriales de Spotify («This Is: <artista>») y a
  veces la radio del artista [T-f]. «Go to Radio» está en el menú de esa página [T-f]. Un moderador dijo que no había playlists
  llamadas «<Artista> Mix» en esa zona [T-f, anterior a 2021]. No encontré ninguna fuente que diga que el Artist Mix **personal** sale
  en la página del artista.
- **Renovación:** «frecuente», y más cuanto más se escucha [O] (ya en `SP`).

**Etiquetas (revisables).** Título «<Artista> Mix», p. ej. «Bicep Mix» [T]. Nombre de la categoría: «Artist Mixes» [O].

**Confianza.** Alta en que es un tipo aparte con un solo artista semilla, en que se eligen los más escuchados y en que tienen su fila
en el hub. Media en el número 6 (2021, terceros). Baja en lo de la página de artista (sólo foros).

**Para Melora (inferencia).** Encaja con la opción A del inventario: varios (Spotify lanzó 6), los artistas que más se escuchan,
título «<Artista> Mix», y la diferencia con Daily es «un artista y sus parecidos» frente a «un grupo de gustos». Eso sí, que un artista
no salga como semilla en dos mixes es una regla propia de Melora: no aparece en ninguna fuente.

---

## Q3. Genre mix («<Género> Mix»)

**Estructura (decisión).**
- Tipo propio: «recomendaciones personalizadas **en un género concreto**» [O]. Los géneros salen de los que **más escuchas** [O,
  2021].
- **Cuántos:** igual que Q2. «Varias» [O], 6 en el lanzamiento [T].
- **Dónde:** su propia fila en *Made For You* [O].
- **Nombres:** el género con «Mix» detrás, p. ej. «Pop Mix», y por década «2000s Mix» [T]. En el lanzamiento, los temas de ejemplo
  fueron Funk, Dance/Electronic y Soul [T, RouteNote].
- **Taxonomía (inferencia):** nombres limpios con mayúsculas como «Dance/Electronic» apuntan a que Spotify usa **una lista propia de
  géneros**, no etiquetas libres. No hay fuente que lo confirme. Ojo: Spotify tiene **también** Decade Mixes, Mood Mixes y Niche Mixes
  como tipos aparte [O]. Así que una etiqueta de Last.fm como «80s» sería en Spotify un **Decade Mix**, no un Genre Mix.

**Etiquetas (revisables).** «<Género> Mix» [T]; «Genre Mixes» como nombre de la categoría [O].

**Confianza.** Alta en el tipo y la ubicación. Media en el formato del nombre. Baja (inferencia) en la taxonomía cerrada.

**Para Melora (inferencia).** Apoya filtrar las etiquetas de Last.fm (opción A, con lista de exclusión, o C, con lista cerrada) antes
que usarlas tal cual. Las etiquetas de década y de ánimo encajan mejor como tipos aparte o descartadas que como «Genre Mix».

---

## Q4. Home con muchos mixes: filas, cuántas tarjetas, orden

**Estructura (decisión).**
- **Home se arma con estanterías (*shelves*), filas horizontales de tarjetas** [O-ing, blog de ingeniería 2020]. Ojo: esto se tomó
  del resumen del buscador; el artículo no se abrió.
- **El orden lo decide un modelo personalizado, tanto el de las estanterías como el de las tarjetas de cada una** [T, explicación de
  BaRT y una presentación de Spotify]. En 2026, Spotify presenta las estanterías generadas como candidatas que **compiten** en ese
  mismo ranking [O-ing, artículo RecSys 2026]. Es decir: **el orden no es fijo por tipo**, y una estantería que puntúa poco puede no
  salir.
- **El catálogo entero de mixes no vive en Home sino en el hub *Made For You*** (Search → Browse all → Made For You). Allí hay **una
  fila por familia** (Daily, Artist, Mood, Decade, Genre, Niche), que se desliza en móvil y tiene «Show all» en escritorio [O].
- Home lleva una estantería «Made For You» con sobre todo los Daily Mix [T-f]. En el rediseño, arriba va una cuadrícula de **6**
  accesos recientes o recomendados y debajo las estanterías [T].
- **Tarjetas por fila:** no está publicado. La fila se desplaza en horizontal y el resto se ve con «Show all» [O, en el hub].

**Etiquetas (revisables).** «Made For You» [O]; «Show all» [O]. «Your top mixes» **no aparece en ninguna fuente**: si existe, es una
etiqueta de alguna versión. «Recommended Radios» [T-f].

**Confianza.** Alta en que el catálogo completo está en el hub con una fila por familia [O]. Media en que Home son estanterías con
orden personalizado ([O-ing] sólo por el resumen del buscador, y [T]). Baja en los nombres exactos de las estanterías de Home y en
cuántas tarjetas lleva cada una.

**Para Melora (inferencia).** Ninguna de las tres opciones del inventario copia Spotify tal cual:
- Lo que más se parece es **B + C**: filas por familia, como en el hub, y un «Show all» por fila.
- Home sí tiene una estantería «Made For You» [T-f], pero no lleva el catálogo entero ni tiene un orden fijo. Una sola fila con todos
  los mixes y orden fijo por tipo (opción A) sería propio de Melora.
- Ordenar con un modelo personalizado no tiene sentido en Melora. Un orden fijo es una simplificación legítima, siempre que se diga
  como propia.

---

## Q5. Guardar un mix como playlist: qué ofrece, nombre, repetición, feedback

**Estructura (decisión).**
- **Guardar ≠ copiar.** En Spotify, el «Save/Add» (corazón o +) de un mix o una radio lo **sigue** en la biblioteca, y lo guardado
  **sigue cambiando** [O para radio; T-f para Discover Weekly, ya en `SP`]. **No existe** un botón oficial «Save as playlist» que haga
  una copia fija. Los usuarios lo piden en ideas de la comunidad [T-f].
- **La copia se hace a mano:** se seleccionan las canciones (Ctrl/Cmd-A en escritorio) → «Add to playlist» → «New playlist» o «Add
  to new playlist» [T-f]. Desde hace poco existe **añadir todas las canciones** de una playlist o álbum a otra playlist, en móvil y
  escritorio. Es una idea marcada como implementada [T-f] y en el menú pone «Add to other playlist» [T-f]. La copia es una playlist
  normal y **ya no se actualiza** [T-f].
- **Nombre de la copia:** **no verificado**. Un usuario antiguo dice que salía como «Daily Mix: DD/MM/YY» con una opción que ya no
  existe [T-f]. No encontré ninguna fuente sobre cómo se llama ahora la playlist nueva.
- **Si se repite:** cada «New playlist» crea **otra** playlist. No hay deduplicación entre playlists (inferencia: nada en las fuentes
  dice lo contrario). El aviso de duplicados es para **canciones** al añadirlas a una playlist que ya existe: ofrece añadirlas igual o
  sólo las nuevas («add new ones») [T-f]. Los usuarios dicen que es **inconsistente**: en añadidos masivos y en escritorio a veces no
  sale [T-f].
- **Feedback:** la ayuda oficial sólo menciona el paso «Done» en móvil [O]. Lo demás (el aviso «Added to <playlist>») sale de foros
  [T-f], incluido un fallo en el que decía añadido sin haberlo hecho.
- **Otras apps:** no se investigaron por falta de presupuesto. Pendiente si el owner lo pide.

**Etiquetas (revisables).** «Add to Playlist», «Done» [O]. «Add to other playlist», «New playlist», «Add to new playlist», «Add
anyway», «Skip duplicates», «add new ones», «Added to playlist» [T-f, varían según la versión].

**Confianza.** Alta en que guardar sigue el mix vivo y en que no hay copia oficial de un toque. Media en el camino manual. Baja en el
nombre de la copia y en el texto del aviso.

**Para Melora (inferencia).**
- «Save as playlist» como copia fija **va más allá de Spotify**: es lo que piden sus usuarios. Conviene decirlo como función propia.
- La opción A del inventario (cada pulsación crea otra copia) es **lo que hace Spotify con «New playlist»**.
- El aviso con «Open» de `ui-feedback.md` es decisión de Melora, no de Spotify.
- El nombre «título · fecha» (Q6-A) tiene sólo un precedente antiguo [T-f].

---

## Lo que no se pudo verificar

- Si Home tiene hoy una estantería de radios, y cómo se llama.
- Si el Artist Mix **personal** sale en la página del artista (sólo consta que ahí salen «This Is» y la radio [T-f]).
- Cuántos mixes da hoy cada categoría (6 es de 2021).
- El nombre por defecto de la playlist que sale de «Add to other playlist → New playlist».
- Los textos exactos del aviso de duplicados y de la confirmación.
- El artículo de ingeniería de 2020 y la FAQ de radio de la comunidad: se citan por el resumen del buscador, no por haberlos leído.
- Cómo lo hacen Apple Music y Deezer con «guardar mix» (no se investigó).

## Fuentes

Oficiales [O]:
- [Spotify Radio (ayuda)](https://support.spotify.com/us/article/spotify-radio/)
- [Spotify Mixes (ayuda)](https://support.spotify.com/us/article/spotify-mixes/)
- [Create playlists (ayuda)](https://support.spotify.com/us/article/create-playlists/)
- [Introducing New Spotify Mixes (newsroom, 2021-03-31)](https://newsroom.spotify.com/2021-03-31/introducing-new-spotify-mixes-personalized-playlists-featuring-your-favorite-artists-genres-and-decades/)
- [newsroom, etiqueta artist mix](https://newsroom.spotify.com/tag/artist-mix/) · [genre mix](https://newsroom.spotify.com/tag/genre-mix/)

Ingeniería [O-ing]:
- [For Your Ears Only: Personalizing Spotify Home with ML (2020)](https://engineering.atspotify.com/2020/1/for-your-ears-only-personalizing-spotify-home-with-machine-learning) — no se abrió; citado por el resumen del buscador
- [Hypothesis-Driven Shelf Generation for Personalised Recommendation (2026)](https://alphaxiv.org/abs/2607.25823v1)

Terceros [T]:
- [RouteNote, 2021: 6 por categoría, 50 canciones, ubicación](https://routenote.com/blog/spotifys-new-made-for-you-mixes-let-you-dive-into-the-artists-genres-and-decades-you-love/)
- [MacRumors, 2021](https://www.macrumors.com/2021/03/31/spotify-new-personalized-mixes)
- [Lowyat, 2021 («Pop Mix», «2000s Mix»)](https://lowyat.net/2021/236732/spotify-launches-new-personalised-mixes-based-on-artist-genre-and-decade)
- [DJ Mag («Bicep Mix»)](https://djmag.com/news/spotify-introduce-mixes-new-machine-learning-playlists)
- [9to5Google: «Recommended radios» de YouTube Music](https://9to5google.com/?p=480418)
- [Thurrott: rediseño de Home](https://www.thurrott.com/?p=232150)
- [Dynamoi: BaRT, orden de estanterías y tarjetas](https://dynamoi.com/learn/spotify-algorithm/what-is-spotify-bart-algorithm)

Foros [T-f]:
- [How does Spotify Radio work (FAQ de la comunidad: ~50 pistas, radio de playlist retirada)](https://community.spotify.com/t5/FAQs/How-does-Spotify-Radio-work/ta-p/4757060) — la página no cargó al abrirla; las cifras salen del resumen del buscador y de lo que cuentan los usuarios
- [Recommended Stations & Your Stations](https://community.spotify.com/t5/Accounts/Recommended-Stations-amp-Your-Stations/td-p/622226)
- [Artist Radio Playlists vs Normal Artist Radio Stations («Recommended Radios» en Home)](https://community.spotify.com/t5/iOS-iPhone-iPad/Artist-Radio-Playlists-vs-Normal-Artist-Radio-Stations/m-p/4622675/highlight/true)
- [Recommendations for today (radios sugeridas de ~8 a 1)](https://community.spotify.com/t5/Content-Questions/Recommendations-for-today/td-p/6632242)
- [Artist's Mixes / «Featuring» en la página de artista](https://community.spotify.com/t5/Android/Artist-s-Mixes/td-p/4594633)
- [Go to Song/artist radio missing](https://community.spotify.com/t5/Your-Library/Go-to-Song-artist-radio-missing/m-p/6412231/highlight/true)
- [Daily Mixes en Made For You de Home](https://community.spotify.com/t5/iOS-iPhone-iPad/Daily-mixes-only-one-visible-on-mobile/m-p/5260908/highlight/true)
- [Add all songs to playlist (idea implementada)](https://community.spotify.com/t5/Implemented-Ideas/Add-all-songs-to-playlist/idi-p/5259087/highlight/true)
- [Save Daily Mix as New Playlist (idea)](https://community.spotify.com/t5/Implemented-Ideas/Playlists-Save-Daily-Mix-as-New-Playlist/idi-p/5178649/page/3)
- [add to other playlist](https://community.spotify.com/t5/Your-Library/add-to-other-playlist/td-p/5304546)
- [Bug al añadir de una playlist a otra («add new ones»)](https://community.spotify.com/t5/Your-Library/Bug-When-adding-songs-from-one-playlist-to-another-add-new-ones/m-p/6231548/highlight/true)
- [Duplicate warning not working](https://community.spotify.com/t5/Desktop-Mac/Duplicate-warning-not-working/td-p/5079130/page/3)
- [No more warning when adding duplicate songs](https://community.spotify.com/t5/Desktop-Windows/No-more-warning-when-adding-duplicate-songs/td-p/5875134)
