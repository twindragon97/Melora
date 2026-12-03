/// Tabla `{inglés: español}` de [AppCatalog] (ADR-0045).
///
/// La clave es el texto inglés de `AppStrings`, idéntico al carácter. Las
/// cadenas con valores llevan un marcador `{nombre}` que `AppStrings`
/// rellena después. Voz: de tú, cercana y directa, como el diccionario del
/// diseño (`Melora App.dc.html`, bloque `es`).
library;

const Map<String, String> spanishTable = <String, String>{
  // Ajustes → Apariencia: el selector de idioma.
  'Language': 'Idioma',
  'Auto follows your device language. The Spanish translation is still in progress, so some text is still in English.':
      'Auto sigue el idioma de tu dispositivo. La traducción al español está en curso, así que parte del texto se ve todavía en inglés.',
  // Estructura compartida (tramo 2). «D» = diccionario del owner, «M» = mía.
  // Disponibilidad de pista.
  'On your server': 'En tu servidor', // D stAvailable
  'On server': 'En el servidor', // M (variante desktop de la anterior)
  'Downloading': 'Descargando', // D
  'Queued': 'En cola', // D
  'Matching…': 'Buscando coincidencia…', // M
  'Needs your pick': 'Elige una versión', // D stAwaiting
  'Failed': 'Falló', // D
  'Not on your server': 'No está en tu servidor', // D stUnavailable
  'Not on server': 'No está en el servidor', // M
  'No longer available': 'Ya no está disponible', // M
  // Recuentos de pistas por estado: concuerdan con el número, no con la fila.
  '{count} On your server': '{count} en tu servidor', // M
  '{count} On server': '{count} en el servidor', // M
  '{count} Downloading': '{count} descargando', // M
  '{count} Queued': '{count} en cola', // M
  '{count} Matching…': '{count} buscando coincidencia', // M
  '{count} Needs your pick': '{count} por elegir', // M
  '1 Failed': '1 fallida', // M
  '{count} Failed': '{count} fallidas', // M
  '1 Cancelled': '1 cancelada', // M
  '{count} Cancelled': '{count} canceladas', // M
  '1 Not on your server': '1 no está en tu servidor', // M
  '{count} Not on your server': '{count} no están en tu servidor', // M
  '1 Not on server': '1 no está en el servidor', // M
  '{count} Not on server': '{count} no están en el servidor', // M
  'Saved to your server, not your phone':
      'Se guardan en tu servidor, no en el móvil', // D toYourServer
  'Saved to your server, not this computer':
      'Se guardan en tu servidor, no en este ordenador', // M
  // Acciones de pista.
  'Play': 'Reproducir', // D
  'Play next': 'Reproducir a continuación', // M
  'Add to queue': 'Añadir a la cola', // M
  'Add to playlist': 'Añadir a playlist', // D
  'Like': 'Añadir a favoritos', // M (vocabulario de favAdded)
  'Unlike': 'Quitar de favoritos', // M (vocabulario de favRemoved)
  'Go to album': 'Ir al álbum', // M
  'Go to artist': 'Ir al artista', // M
  'Go to radio': 'Ir a la radio', // M
  'Download': 'Descargar', // D
  'Cancel download': 'Cancelar descarga', // M
  'Try again': 'Reintentar', // D retry
  'Choose version': 'Elegir versión', // M
  'Move up in queue': 'Subir en la cola', // M
  'Choose': 'Elegir', // D
  // Confianza de coincidencia.
  // Primitivas del design system.
  // NO sale del diseño, aunque el tramo 2 lo anotó como tal: su diccionario
  // traduce «Only you can see this» → «Solo tú ves esto», que es OTRA cadena.
  // Ésta es nuestra, por analogía con esa, y el owner puede corregirla.
  'Only yours': 'Solo tuyo',
  'Restricted': 'Restringido', // M
  "You don't have permission to view this section":
      'No tienes permiso para ver esta sección', // M
  'MB': 'MB', // M (símbolo, no cambia)
  'MB/s': 'MB/s', // M (símbolo, no cambia)
  '/': '/', // M (símbolo, no cambia)
  ' · ': ' · ', // M (símbolo, no cambia)
  '—': '—', // M (símbolo, no cambia)
  'ETA —': 'Quedan —', // M
  'ETA {seconds}s': 'Quedan {seconds}s', // M
  'ETA {minutes}m {seconds}s': 'Quedan {minutes}m {seconds}s', // M
  'Speed': 'Velocidad', // M
  'Server free space': 'Espacio libre en el servidor', // M
  // Filas y tarjetas.
  'Mix': 'Mix', // M (como «Mix diario»)
  '#': '#', // M (símbolo, no cambia)
  'Title': 'Título', // M
  'Album': 'Álbum', // D albumOf
  'State': 'Estado', // M
  'Time': 'Duración', // M
  // Navegación.
  'Search': 'Buscar', // D searchTitle
  'Library': 'Biblioteca', // M (D dice «Tu biblioteca» para otra cosa)
  'Downloads': 'Descargas', // D
  'Profile': 'Perfil', // M
  'Settings': 'Ajustes', // D
  'Administration': 'Administración', // M
  // 4. Home.
  'Home': 'Inicio',
  'Link Last.fm to get recommendations built from what you actually listen to':
      'Vincula Last.fm para recibir recomendaciones basadas en lo que de verdad escuchas',
  'Still learning your taste — recommendations will improve as you listen':
      'Aún estamos aprendiendo tus gustos: las recomendaciones mejorarán a medida que escuches',
  'This section could not be loaded': 'No se pudo cargar esta sección',
  'Nothing to show here yet': 'Aún no hay nada que mostrar',
  'Good morning': 'Buenos días',
  'Good afternoon': 'Buenas tardes',
  // El diseño del owner trae UN solo saludo (`Good evening` → «Buenas tardes»),
  // así que no decide los tres que tiene la app. Los tres naturales en español
  // son días/tardes/noches, y dejar «tardes» en los dos deja «noches» sin usar.
  'Good evening': 'Buenas noches',
  'Recently played': 'Escuchado hace poco',
  'Made for you': 'Hecho para ti',
  'Artist mixes': 'Mixes de artistas',
  'Genre mixes': 'Mixes de géneros',
  'Recommended radios': 'Radios recomendadas',
  'Quick picks': 'Elecciones rápidas',
  'Your playlists': 'Tus playlists',
  'Connect Last.fm': 'Conectar Last.fm',
  'From your library': 'De tu biblioteca',
  'Ready when you are, {name}': 'Cuando quieras, {name}',
  'Because you played {artist}': 'Porque escuchaste {artist}',
  'New': 'Nuevo',
  'Resume': 'Reanudar',
  'Personalise your Home': 'Personaliza tu Inicio',
  'Personalization warming up': 'La personalización se está preparando',
  'Daily mix': 'Mix diario',
  'Discovery': 'Descubrimiento',
  'Deep cuts': 'Joyas ocultas',
  'Artist mix': 'Mix de artista',
  'Genre mix': 'Mix de género',
  'Radio': 'Radio',
  // Los TÍTULOS de los mixes («Daily Mix 1», «AC/DC Mix») se quedan en inglés
  // por decisión del owner (D-416): son nombres propios. Y hay un motivo de
  // coherencia además del de estilo: el título que se ve lo construye el
  // SERVIDOR (`mix_publisher_store.py:170`), y `mixCardTitle` es sólo la
  // reserva de cuando no llega ninguno. Traducir la reserva daría un título en
  // español donde el resto están en inglés, que es peor que no traducir.
  //
  // Las etiquetas del TIPO —«Daily mix», «Artist mix», en minúscula— sí se
  // traducen arriba: ésas son descriptores del cliente, no nombres.
  "Couldn't open Last.fm. Try again in a moment.":
      'No se pudo abrir Last.fm. Inténtalo de nuevo en un momento.',
  '1 song': '1 canción',
  '{count} songs': '{count} canciones',
  // 5. Search. «D» = diccionario del owner (literal), «M» = mía.
  'Songs, artists, albums': 'Canciones, artistas, álbumes', // D searchPlaceholder
  'Recent searches': 'Búsquedas recientes', // D recentSearches
  'Clear': 'Vaciar', // D clearQueue (mismo inglés)
  'Remove "{query}" from recent searches':
      'Quitar «{query}» de las búsquedas recientes', // M
  'Browse': 'Explorar', // D browse
  'No results found': 'No se encontró nada', // M
  'Search failed. Try again': 'La búsqueda falló. Inténtalo de nuevo', // M
  'About': 'Acerca de', // M
  'More': 'Más', // M
  'Less': 'Menos', // M
  'Not on your server yet': 'Aún no está en tu servidor', // D notOnServer
  'Melora found these elsewhere. Download one and it lands on your server for good.':
      'Melora las encontró fuera. Descarga una y queda en tu servidor para siempre.', // D notOnServerSub
  'Import playlist': 'Importar playlist', // M
  // D, no M: el tramo 3 las dio por propias, pero el owner las escribió él en su
  // diseño, fuera del diccionario (`searchChips`). Coinciden palabra por
  // palabra — acertó, pero por casualidad. Ver
  // `docs/design/melora-claude-design/traducciones-del-owner.md`.
  'All': 'Todo',
  'Songs': 'Canciones',
  'Artists': 'Artistas',
  'Albums': 'Álbumes', // D albums
  'Results for “{query}”': 'Resultados para “{query}”', // M
  'Cover of {playlistName}': 'Portada de {playlistName}', // M
  'Search outside your server is unavailable right now. What is already on your server is shown above.':
      'La búsqueda fuera de tu servidor no está disponible ahora mismo. Lo que ya está en tu servidor aparece arriba.', // M
  'Too many searches outside your server. Try again in a moment.':
      'Demasiadas búsquedas fuera de tu servidor. Inténtalo de nuevo en un momento.', // M
  'That search is too long.': 'Esa búsqueda es demasiado larga.', // M
  // 9. Library (hub), 9b y 10-12.
  'Your library': 'Tu biblioteca', // D yourLibrary
  'Last 30 days': 'Últimos 30 días', // M
  '1 playlist': '1 playlist', // M
  '{count} playlists': '{count} playlists', // M
  '1 artist': '1 artista', // M
  '{count} artists': '{count} artistas', // M
  'Your library is empty': 'Tu biblioteca está vacía', // M
  'Like songs, save albums and follow artists, and they land here.':
      'Marca canciones como favoritas, guarda álbumes y sigue a artistas, y aparecerán aquí.', // M
  'Discover music': 'Descubrir música', // D discover
  'Liked songs': 'Favoritos', // D favorites (mismo inglés)
  'History': 'Historial', // M (D traduce «Listening history» → «Historial»)
  'Playlists': 'Playlists', // M
  'Recently added': 'Añadido hace poco', // D recentlyAdded
  'The server is unavailable right now. Try again later':
      'El servidor no está disponible ahora mismo. Inténtalo más tarde', // M
  'Coming soon: downloads from the real catalogue':
      'Próximamente: descargas del catálogo real', // M
  'Recent': 'Recientes', // M
  'A–Z': 'A–Z', // M (símbolo, no cambia)
  'By artist': 'Por artista', // M
  'Sort': 'Ordenar', // M
  'Sort this playlist': 'Ordenar esta playlist', // M
  'Only changes how you see it, not the saved order.':
      'Solo cambia cómo la ves, no el orden guardado.', // M
  'Custom order': 'Orden personalizado', // M
  'Date added': 'Fecha de añadido', // M
  'Duration': 'Duración', // M
  'Reverse order': 'Invertir orden', // M
  'Create playlist': 'Crear playlist', // M
  'New playlist': 'Nueva playlist', // M
  'You have no playlists yet': 'Aún no tienes playlists', // M
  'You have no saved albums yet': 'Aún no tienes álbumes guardados', // M
  "Couldn't load your saved albums":
      'No se pudieron cargar tus álbumes guardados', // M
  'You have no followed artists yet': 'Aún no sigues a ningún artista', // M
  "Couldn't load your followed artists":
      'No se pudieron cargar los artistas que sigues', // M
  // 6. Album, 7. Artist y 8. Playlist (tramo 4). «D» = diccionario del owner
  // (M = móvil, E = escritorio), «T» = su tabla en línea, «M» = mía. Se
  // reutilizan sin repetir: Play, Cancel download, Try again, Needs your pick,
  // More y Album.
  'Shuffle': 'Aleatorio', // D E shuffle
  'Download all': 'Descargar todo', // D E downloadAll
  'Save album': 'Guardar álbum', // M
  'Save': 'Guardar', // M
  'Saved': 'Guardado', // M
  'This album could not be found': 'No se encontró este álbum', // M
  'This album cannot be loaded from outside your server right now. Try again later':
      'Este álbum no se puede cargar desde fuera de tu servidor ahora mismo. Inténtalo más tarde', // M
  'Too many requests outside your server. Try again in a moment':
      'Demasiadas solicitudes fuera de tu servidor. Inténtalo de nuevo en un momento', // M
  'Genre': 'Género', // M
  'This genre could not be found': 'No se encontró este género', // M
  'No songs found for this genre':
      'No se encontraron canciones de este género', // M
  'This genre cannot be loaded from outside your server right now. Try again later':
      'Este género no se puede cargar desde fuera de tu servidor ahora mismo. Inténtalo más tarde', // M
  'Artist': 'Artista', // D M/E artistOf
  'Playlist': 'Playlist', // D M/E playlistOf
  'Liked Songs': 'Favoritos', // M (como «Liked songs»)
  'Imported playlist': 'Playlist importada', // M
  'Imported from Spotify': 'Importada de Spotify', // M
  'Saved from {title}': 'Guardada desde {title}', // M
  'Spotify link copied': 'Enlace de Spotify copiado', // M
  '{count} pending': '{count} pendientes', // M
  '{title} found': 'Se encontró {title}', // M
  '{count} songs found': 'Se encontraron {count} canciones', // M
  'Import finished': 'Importación terminada', // M
  'Import finished · {name}': 'Importación terminada · {name}', // M
  'Import failed': 'La importación falló', // M
  'Import failed · {name}': 'La importación falló · {name}', // M
  'Open playlist': 'Abrir playlist', // M (D M/E open: «Abrir»)
  'Reading from Spotify…': 'Leyendo desde Spotify…', // M
  'Finding songs · {done} of {total}':
      'Buscando canciones · {done} de {total}', // M
  'Finding songs…': 'Buscando canciones…', // M
  'Spotify playlist': 'Playlist de Spotify', // M
  'Looking for it…': 'Buscando…', // M
  'Not found': 'No se encontró', // M
  'Remove from playlist': 'Quitar de la playlist', // M
  '{minutes} min': '{minutes} min', // M (abreviatura, no cambia)
  '1 album': '1 álbum', // M
  '{count} albums': '{count} álbumes', // M
  'Made for {name}': 'Hecho para {name}', // M (D «Made for you» → «Hecho para ti»)
  'This mix has no tracks right now':
      'Este mix no tiene pistas ahora mismo', // M («pistas»: T Tracks)
  'Updated {date}': 'Actualizado {date}', // M
  'This album has no tracks': 'Este álbum no tiene pistas', // M
  'Single': 'Sencillo', // M
  'EP': 'EP', // M (sigla, no cambia)
  'Follow': 'Seguir', // M
  'Following': 'Siguiendo', // M
  'Discography': 'Discografía', // M
  // D, aunque el inglés NO coincida. El tramo 4 la descartó por eso y la regla
  // que se lo hizo descartar era mía: pedía el inglés «literal». Pero es el
  // MISMO ELEMENTO DE LA MISMA PANTALLA — el getter se llama
  // `artistSimilarArtists` y el diseño titula esa sección con `similarArtists`
  // (export, línea 391) —, así que manda su palabra. Y de paso es más corta,
  // que en una cabecera importa.
  'Fans also like': 'Artistas similares',
  'This artist could not be found': 'No se encontró este artista', // M
  'This artist cannot be loaded from outside your server right now. Try again later':
      'Este artista no se puede cargar desde fuera de tu servidor ahora mismo. Inténtalo más tarde', // M
  'Edit': 'Editar', // M
  'This mix could not be found': 'No se encontró este mix', // M
  "Couldn't load this mix": 'No se pudo cargar este mix', // M
  'Building your radio…': 'Creando tu radio…', // M
  'Not enough music to build this radio yet':
      'Aún no hay música suficiente para crear esta radio', // M
  'Starting radio…': 'Iniciando radio…', // M
  'Your radio is ready': 'Tu radio está lista', // M
  'More options': 'Más opciones', // M
  'Link your Last.fm account in Settings to start a radio':
      'Vincula tu cuenta de Last.fm en Ajustes para iniciar una radio', // M
  "This radio can't be started": 'Esta radio no se puede iniciar', // M
  'Too many radios requested. Try again in a moment':
      'Demasiadas radios solicitadas. Inténtalo de nuevo en un momento', // M
  "You've started a lot of new radios today. Try again later, or open one you already have.":
      'Hoy has iniciado muchas radios nuevas. Inténtalo más tarde o abre una que ya tengas.', // M
  "Couldn't start the radio. Try again":
      'No se pudo iniciar la radio. Inténtalo de nuevo', // M
  'Save as playlist': 'Guardar como playlist', // M
  'This playlist has no tracks yet': 'Esta playlist aún no tiene pistas', // M
  'This playlist could not be found': 'No se encontró esta playlist', // M
  "Your playlists couldn't be loaded":
      'No se pudieron cargar tus playlists', // M
  "This playlist couldn't be loaded. Try again":
      'No se pudo cargar esta playlist. Inténtalo de nuevo', // M
  'Saved to Your Library': 'Guardada en tu biblioteca', // M
  'Open': 'Abrir', // D M/E open
  'Retry': 'Reintentar', // D M retry
  'Saving playlist…': 'Guardando playlist…', // M
  "Couldn't save this mix as a playlist":
      'No se pudo guardar este mix como playlist', // M
  'This mix was refreshed. Review it and save again':
      'Este mix se actualizó. Revísalo y vuelve a guardarlo', // M
  "Couldn't confirm the save. Check your Library":
      'No se pudo confirmar el guardado. Revisa tu biblioteca', // M
  "You've reached the playlist limit": 'Has llegado al límite de playlists', // M
  // 13. Favoritos, 14. Historial y 15-16. Crear/Editar playlist (tramo 5).
  'Only you can see this': 'Solo tú ves esto', // D onlyYou
  'No liked songs yet': 'Aún no tienes favoritos', // M
  'Tap the heart on any track and it lands here.':
      'Toca el corazón en cualquier pista y aparecerá aquí.', // M
  "Couldn't load your liked songs":
      'No se pudieron cargar tus favoritos', // M
  'Sort Liked Songs': 'Ordenar favoritos', // M
  'Date liked': 'Fecha de favorito', // M
  'Your listening history will show up here':
      'Tu historial de escucha aparecerá aquí', // M
  'Today': 'Hoy', // D
  'Yesterday': 'Ayer', // D
  'Earlier this week': 'Esta semana', // D
  'Load more': 'Cargar más', // M
  "Couldn't load your history": 'No se pudo cargar tu historial', // M
  // Fecha de un día del historial. El español pone el día antes que el mes
  // y abrevia sin mayúscula ni punto: «lun, 5 oct».
  '{weekday}, {month} {day}': '{weekday}, {day} {month}', // M
  'Mon': 'lun', // M
  'Tue': 'mar', // M
  'Wed': 'mié', // M
  'Thu': 'jue', // M
  'Fri': 'vie', // M
  'Sat': 'sáb', // M
  'Sun': 'dom', // M
  'Jan': 'ene', // M
  'Feb': 'feb', // M
  'Mar': 'mar', // M
  'Apr': 'abr', // M
  'May': 'may', // M
  'Jun': 'jun', // M
  'Jul': 'jul', // M
  'Aug': 'ago', // M
  'Sep': 'sep', // M
  'Oct': 'oct', // M
  'Nov': 'nov', // M
  'Dec': 'dic', // M
  'Name': 'Nombre', // M
  'Description': 'Descripción', // M
  'Give your playlist a name': 'Ponle un nombre a tu playlist', // M
  'Names can be up to {max} characters':
      'Los nombres pueden tener hasta {max} caracteres', // M
  'Descriptions can be up to {max} characters':
      'Las descripciones pueden tener hasta {max} caracteres', // M
  "Couldn't create the playlist. Try again":
      'No se pudo crear la playlist. Inténtalo de nuevo', // M
  "Couldn't save the playlist. Try again":
      'No se pudo guardar la playlist. Inténtalo de nuevo', // M
  "That change couldn't be saved. Try again":
      'No se pudo guardar ese cambio. Inténtalo de nuevo', // M
  "Couldn't delete the playlist. Try again":
      'No se pudo eliminar la playlist. Inténtalo de nuevo', // M
  'This playlist changed somewhere else. It has been reloaded':
      'Esta playlist cambió en otro sitio. Se ha vuelto a cargar', // M
  "Couldn't update your library. Try again.":
      'No se pudo actualizar tu biblioteca. Inténtalo de nuevo.', // M
  "You've reached today's limit for adding albums.":
      'Has llegado al límite de hoy para añadir álbumes.', // M
  "This album can't be added.": 'Este álbum no se puede añadir.', // M
  'Playlist created': 'Playlist creada', // M
  'Playlist saved': 'Playlist guardada', // M
  'Playlist deleted': 'Playlist eliminada', // M
  'Delete playlist': 'Eliminar playlist', // M
  'Delete this playlist?': '¿Eliminar esta playlist?', // M
  '“{name}” will be removed from your library. This cannot be undone.':
      '«{name}» se quitará de tu biblioteca. No se puede deshacer.', // M
  'Drag to reorder': 'Arrastra para reordenar', // M
  // 17-20. Descargas, Elige una versión, Reproductor y Cola (tramo 6). Del
  // owner sólo se reutilizan «Downloads» y «Needs your pick» (tramo 2), «Clear»
  // (= vaciar la cola), «Open» y la frase de la hoja de versiones, que coincide
  // al carácter con una de su tabla en línea. El resto es mío, en su voz (tú).
  'Pause all': 'Pausar todo', // M
  'Resume all': 'Reanudar todo', // M
  'Nothing downloading': 'Nada en descarga', // T (dlEmptyTitle)
  'Search for a track that is not on your server and Melora will fetch it.':
      'Busca una pista que no esté en tu servidor y Melora la traerá.', // T (dlEmptySub)
  'Find music': 'Buscar música', // T (findMusic)
  'Downloads live on your server': 'Las descargas viven en tu servidor', // T (serverNote)
  // Su serverNoteSub dice «music.melora.io»; nuestro inglés dice «your server».
  'Every device signed into your server plays them straight away. No re-downloading.':
      'Cualquier dispositivo con sesión en tu servidor las reproduce al instante. Sin volver a descargar.', // T adaptada
  'Cancel request': 'Cancelar solicitud', // M
  // «track» es «pista» en su diccionario; «song» sigue siendo «canción».
  'Unknown track': 'Pista desconocida', // M
  // Esperas de una fila en cola: verbos en vez de participios, que en español
  // exigirían género y la fila puede ser una canción o un lote.
  'Paused by you': 'Pausaste las descargas', // M
  'Downloads are paused by the administrator':
      'El administrador pausó las descargas', // M
  "Downloads are paused for a few minutes so YouTube doesn't block this server":
      'Las descargas están en pausa unos minutos para que YouTube no bloquee este servidor', // M
  'Downloading one at a time for a while':
      'Descargando de una en una durante un rato', // M
  'You already have the maximum downloads running at once':
      'Ya tienes el máximo de descargas a la vez', // M
  'Waiting for other downloads on this server':
      'Esperando a otras descargas de este servidor', // M
  'Will be requested as yours finish':
      'Se pedirá cuando terminen las tuyas', // M
  'Waiting to start': 'Esperando para empezar', // M
  'Downloads resumed': 'Descargas reanudadas', // M
  'Downloads next': 'Se descargará a continuación', // M
  "Can't move this track right now":
      'No se puede mover esta pista ahora mismo', // M
  'Downloads paused': 'Descargas en pausa', // M
  'Live updates paused': 'Actualizaciones en vivo en pausa', // M
  'Couldn’t refresh. Showing the last list.':
      'No se pudo actualizar. Mostrando la última lista.', // M
  'Choose this version': 'Elegir esta versión', // M
  'We found several versions': 'Encontramos varias versiones', // M
  "We're not sure about this one": 'No estamos seguros de esta versión', // M
  'Melora found this version but it has something off. Confirm it, or say none of these.':
      'Melora encontró esta versión, pero algo no cuadra. Confírmala o di que ninguna sirve.', // M
  'Pick the one you want on your server. Melora downloads only that one.':
      'Elige la que quieres en tu servidor. Melora descargará solo esa.', // T
  'Cancel': 'Cancelar', // M
  'No versions to choose from right now':
      'No hay versiones para elegir ahora mismo', // M
  'High match': 'Coincidencia alta', // M
  'Medium match': 'Coincidencia media', // M
  'Low match': 'Coincidencia baja', // M
  'Melora found several versions of \u{201C}{title}\u{201D} and is not confident enough to pick one. Choose the right one.':
      'Melora encontró varias versiones de «{title}» y no está lo bastante segura para elegir una. Elige la correcta.', // M
  'Official Audio': 'Audio oficial', // M
  'Video': 'Vídeo', // M
  'None of these': 'Ninguna de estas', // M
  "Marked as none of these. Melora won't download any of them.":
      'Marcada como ninguna de estas. Melora no descargará ninguna.', // M
  'Hide 1 rejected version': 'Ocultar 1 versión rechazada', // M
  'Hide {count} rejected versions':
      'Ocultar {count} versiones rechazadas', // M
  'Show 1 rejected version': 'Mostrar 1 versión rechazada', // M
  'Show {count} rejected versions':
      'Mostrar {count} versiones rechazadas', // M
  // Por qué Melora duda de una versión. Van unidas con « · » en una línea.
  "its length isn't known": 'no se sabe cuánto dura', // M
  "the length doesn't match exactly": 'la duración no coincide exactamente', // M
  "the artist couldn't be verified": 'no se pudo verificar el artista', // M
  "it's a video, not the official audio":
      'es un vídeo, no el audio oficial', // M
  'explicit/clean mismatch': 'no coincide lo explícito con lo limpio', // M
  'it looks like a different version': 'parece otra versión', // M
  'found through the album, artist unchecked':
      'encontrada por el álbum, artista sin comprobar', // M
  'Melora is not fully sure about this one':
      'Melora no está del todo segura de esta', // M
  'Rejected: the title is different': 'Descartada: el título es distinto', // M
  'Rejected: the artist is different': 'Descartada: el artista es distinto', // M
  'Rejected: the length is too different':
      'Descartada: la duración es muy distinta', // M
  'Rejected: looks like a karaoke or cover':
      'Descartada: parece un karaoke o un cover', // M
  'Rejected: not available on this server':
      'Descartada: no está disponible en este servidor', // M
  'Rejected: incomplete result': 'Descartada: resultado incompleto', // M
  'Already used by another song on this server':
      'Ya la usa otra canción de este servidor', // M
  "Rejected by Melora's filters": 'Descartada por los filtros de Melora', // M
  'The suggested versions were dismissed.':
      'Se descartaron las versiones sugeridas.', // M
  'A version has already been chosen for this track.':
      'Ya se eligió una versión para esta pista.', // M
  'Version chosen.': 'Versión elegida.', // M
  'Melora identified this track on its own.':
      'Melora identificó esta pista por su cuenta.', // M
  'Someone already picked a version for this track.':
      'Alguien ya eligió una versión para esta pista.', // M
  "You don't have permission to request downloads on this server.":
      'No tienes permiso para pedir descargas en este servidor.', // M
  "Melora couldn't find any version of this track.":
      'Melora no encontró ninguna versión de esta pista.', // M
  'Your server had trouble reaching the music service. Try again.':
      'Tu servidor tuvo problemas para llegar al servicio de música. Inténtalo de nuevo.', // M
  "This track doesn't have enough information to search for it.":
      'Esta pista no tiene información suficiente para buscarla.', // M
  'That version already belongs to another song. Pick a different one.':
      'Esa versión ya es de otra canción. Elige una distinta.', // M
  'The versions found for this track are no longer available. Tap Download again to search anew.':
      'Las versiones encontradas para esta pista ya no están disponibles. Toca Descargar de nuevo para buscar otra vez.', // M
  "Couldn't reach your server. Check your connection and try again.":
      'No se pudo conectar con tu servidor. Revisa tu conexión e inténtalo de nuevo.', // M
  "Melora couldn't identify this track right now.":
      'Melora no pudo identificar esta pista ahora mismo.', // M
  // Reproductor y Cola.
  'Queue': 'Cola', // M (glosario del plan; «Ajustes de la cola» es del owner)
  'Now playing': 'Ahora suena', // M
  'Previous': 'Anterior', // M
  'Next': 'Siguiente', // M
  'Pause': 'Pausa', // M
  'Repeat': 'Repetir', // M
  'Nothing is playing right now': 'No suena nada ahora mismo', // M
  'File info': 'Información del archivo', // M
  'Stereo': 'Estéreo', // M
  '{count} ch': '{count} can.', // M
  'Next up': 'A continuación', // M
  'Playing from': 'Reproduciendo desde', // M
  'Your queue is empty': 'Tu cola está vacía', // M
  'Nothing queued': 'La cola está vacía', // T (queueEmptyTitle)
  'Use Add to queue on any song to line it up here.':
      'Usa «Añadir a la cola» en cualquier canción para ponerla aquí.', // M
  'Remove': 'Quitar', // M
  '{count} · {source}': '{count} · {source}', // M (símbolo, no cambia)
};
