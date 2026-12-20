/// Tabla `{inglés: español}` de [AppCatalog].
///
/// La clave es el texto inglés de `AppStrings`, idéntico al carácter. Las
/// cadenas con valores llevan un marcador `{nombre}` que `AppStrings`
/// rellena después. Voz: de tú, cercana y directa, como el diccionario del
/// diseño (`Melora App.dc.html`, bloque `es`).
library;

const Map<String, String> spanishTable = <String, String>{
  // Ajustes → Apariencia: el selector de idioma.
  'Language': 'Idioma',
  'Auto follows your device language.':
      'Auto sigue el idioma de tu dispositivo.', // M
  // Estructura compartida. Los sufijos marcan el origen de la traducción:
  // «D» = diccionario del diseño, «M» = propia.
  // Disponibilidad de pista.
  'On your server': 'En tu servidor', // D stAvailable
  'On server': 'En el servidor', // M (variante desktop de la anterior)
  'Downloading': 'Descargando', // D
  'Queued': 'En cola', // D
  'Matching…': 'Buscando coincidencia…', // M
  'Needs your pick': 'Elige una versión', // D stAwaiting
  'Failed': 'Falló', // D
  'Android device': 'Dispositivo Android', // M
  'iPhone or iPad': 'iPhone o iPad', // M
  'Windows PC': 'PC con Windows', // M
  'Mac': 'Mac', // M
  'Linux PC': 'PC con Linux', // M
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
  // NO sale del diseño: su diccionario traduce «Only you can see this» →
  // «Solo tú ves esto», que es OTRA cadena. Ésta es propia, por analogía con
  // esa.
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
  // El diseño trae UN solo saludo (`Good evening` → «Buenas tardes»),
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
  'Your mixes start here': 'Tus mixes empiezan aquí',
  'Listen to some music and your mixes will appear here':
      'Escucha música y aquí aparecerán tus mixes',
  'No mixes available': 'No hay mixes disponibles',
  'No recommendation service is active on this server right now':
      'Ahora mismo no hay ningún servicio de recomendación activo en este servidor',
  'From your library': 'De tu biblioteca',
  'Ready when you are, {name}': 'Cuando quieras, {name}',
  'Because you played {artist}': 'Porque escuchaste {artist}',
  'New': 'Nuevo',
  'Resume': 'Reanudar',
  'Personalise your Home': 'Personaliza tu Inicio',
  'Personalization warming up': 'La personalización se está preparando',
  'Recommendations paused': 'Recomendaciones en pausa',
  'Paused: Last.fm requires Pro on this server. Your scrobbles still arrive.':
      'En pausa: Last.fm requiere Pro en este servidor. Tus scrobbles siguen llegando.',
  'Daily mix': 'Mix diario',
  'Discovery': 'Descubrimiento',
  'Deep cuts': 'Joyas ocultas',
  'Artist mix': 'Mix de artista',
  'Genre mix': 'Mix de género',
  'Radio': 'Radio',
  // Los TÍTULOS de los mixes («Daily Mix 1», «AC/DC Mix») se quedan en inglés
  // porque son nombres propios. Y hay un motivo de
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
  // 5. Search. «D» = diccionario del diseño (literal), «M» = propia.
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
  // D, no M: están en el diseño, fuera del diccionario (`searchChips`).
  // Coinciden palabra por palabra.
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
  // 6. Album, 7. Artist y 8. Playlist. «D» = diccionario del diseño
  // (M = móvil, E = escritorio), «T» = su tabla en línea, «M» = propia. Se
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
  '1 pending': '1 pendiente', // M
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
  // D, aunque el inglés NO coincida: es el MISMO ELEMENTO DE LA MISMA
  // PANTALLA — el getter se llama `artistSimilarArtists` y el diseño titula
  // esa sección con `similarArtists` —, así que manda su palabra. Y de paso
  // es más corta, que en una cabecera importa.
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
  // 13. Favoritos, 14. Historial y 15-16. Crear/Editar playlist.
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
  // Día y mes sueltos (auditoría, invitaciones, ficha de usuario): «4 nov».
  '{month} {day}': '{day} {month}', // M
  '{month} {day}, {year}': '{day} {month} {year}', // M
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
  // 17-20. Descargas, Elige una versión, Reproductor y Cola. Del
  // diseño sólo se reutilizan «Downloads» y «Needs your pick», «Clear»
  // (= vaciar la cola), «Open» y la frase de la hoja de versiones, que coincide
  // al carácter con una de su tabla en línea. El resto es propio, en su voz
  // (tú).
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
  'Queue': 'Cola', // M (glosario; «Ajustes de la cola» es del diseño)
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
  // 24. Last.fm.
  'Recommendations': 'Recomendaciones',
  'Services that learn from what you play':
      'Servicios que aprenden de lo que escuchas',
  'No recommendation services are set up on this server yet.':
      'Este servidor aún no tiene servicios de recomendación configurados.',
  'Paused: Pro required': 'En pausa: requiere Pro',
  'A service run by this server. There is nothing to link and no account to sign in to.':
      'Un servicio de este servidor. No hay nada que vincular ni cuenta en la que iniciar sesión.',
  'Data from ListenBrainz and MusicBrainz (MetaBrainz Foundation); tags CC BY-NC-SA 3.0':
      'Datos de ListenBrainz y MusicBrainz (MetaBrainz Foundation); etiquetas CC BY-NC-SA 3.0',
  "Couldn't open the link. Try again in a moment.":
      'No se pudo abrir el enlace. Inténtalo de nuevo en un momento.',
  'Connect your Last.fm': 'Conecta tu Last.fm', // T
  'Scrobble what you play and get personalised mixes and recommendations.':
      'Haz scrobbling de lo que escuchas y recibe mezclas y recomendaciones personalizadas.', // M
  "Last.fm isn't set up on this server":
      'Last.fm no está configurado en este servidor', // M
  'Ask your server admin to add a Last.fm API key.':
      'Pide al administrador de tu servidor que añada una clave de API de Last.fm.', // M
  'Set {settings} on the server, then restart it.':
      'Configura {settings} en el servidor y reinícialo.', // M
  'Waiting for you to authorize Melora on Last.fm…':
      'Esperando a que autorices Melora en Last.fm…', // M
  "Authorize Melora in your browser, then come back and tap I've authorized.":
      'Autoriza Melora en tu navegador, vuelve y toca «Ya autoricé».', // M
  'Expires at {time}': 'Caduca a las {time}', // M
  'Connected as {username}': 'Conectado como {username}', // T
  'Melora sends every play to your profile.':
      'Melora envía cada escucha a tu perfil.', // T
  'Last.fm access was revoked or expired':
      'El acceso a Last.fm se revocó o caducó', // M
  'Reconnect to keep using your Last.fm account with Melora.':
      'Vuelve a conectar para seguir usando tu cuenta de Last.fm con Melora.', // M
  'Loading your Last.fm status…': 'Cargando el estado de tu Last.fm…', // M
  "Couldn't load your Last.fm status":
      'No se pudo cargar el estado de tu Last.fm', // M
  'Check your connection and try again.':
      'Revisa tu conexión e inténtalo de nuevo.', // M
  'Connect': 'Conectar', // T
  'Connecting…': 'Conectando…', // M
  "I've authorized": 'Ya autoricé', // M
  'Checking…': 'Comprobando…', // M
  'Open again': 'Abrir de nuevo', // M
  'Opening…': 'Abriendo…', // M
  'Cancelling…': 'Cancelando…', // M
  'Reconnect': 'Volver a conectar', // M
  'Disconnect': 'Desconectar', // T
  'Disconnecting…': 'Desconectando…', // M
  'OK': 'Aceptar', // M
  'Loading…': 'Cargando…', // M
  "Not authorized yet on Last.fm. Finish authorizing Melora there, then tap I've authorized again.":
      'Aún no está autorizado en Last.fm. Termina de autorizar Melora allí y vuelve a tocar «Ya autoricé».', // M
  'The link expired. Try again.': 'El enlace caducó. Inténtalo de nuevo.', // M
  'That Last.fm account is already linked to another user on this server.':
      'Esa cuenta de Last.fm ya está vinculada a otro usuario de este servidor.', // M
  "Last.fm didn't authorize Melora.": 'Last.fm no autorizó Melora.', // M
  "Last.fm couldn't be reached.": 'No se pudo conectar con Last.fm.', // M
  "Last.fm couldn't link your account. Try again.":
      'Last.fm no pudo vincular tu cuenta. Inténtalo de nuevo.', // M
  "Melora didn't open that link because it isn't a Last.fm address.":
      'Melora no abrió ese enlace porque no es una dirección de Last.fm.', // M
  "Couldn't open your browser. Copy the link and open it yourself.":
      'No se pudo abrir tu navegador. Copia el enlace y ábrelo tú.', // M
  'Copy link': 'Copiar enlace', // M
  'Link copied': 'Enlace copiado', // M
  'Last.fm disconnected. To revoke Melora on Last.fm too, manage your apps there.':
      'Last.fm desconectado. Para revocar también Melora en Last.fm, gestiona tus apps allí.', // M
  'Manage apps on Last.fm': 'Gestionar apps en Last.fm', // M
  "Last.fm isn't set up on this server.":
      'Last.fm no está configurado en este servidor.', // M
  'A Last.fm account is already linked.':
      'Ya hay una cuenta de Last.fm vinculada.', // M
  'That authorization is no longer pending. Try connecting again.':
      'Esa autorización ya no está pendiente. Prueba a conectar de nuevo.', // M
  "Last.fm couldn't be reached. Try again in a moment.":
      'No se pudo conectar con Last.fm. Inténtalo de nuevo en un momento.', // M
  "Last.fm rejected this server's API key.":
      'Last.fm rechazó la clave de API de este servidor.', // M
  'Too many attempts. Wait a moment and try again.':
      'Demasiados intentos. Espera un momento e inténtalo de nuevo.', // M
  "Couldn't reach the server. Check your connection.":
      'No se pudo conectar con el servidor. Revisa tu conexión.', // M
  'Something went wrong. Try again.':
      'Algo salió mal. Inténtalo de nuevo.', // M
  'Disconnect Last.fm from Melora?': '¿Desconectar Last.fm de Melora?', // M
  "Melora will delete its copy of your Last.fm access. To revoke Melora's access on Last.fm too, manage your apps there.":
      'Melora borrará su copia de tu acceso a Last.fm. Para revocar también el acceso de Melora en Last.fm, gestiona tus apps allí.', // M
  'Any scrobbles not yet confirmed by Last.fm will be discarded.':
      'Los scrobbles que Last.fm aún no haya confirmado se descartarán.', // M
  '1 scrobble not yet confirmed by Last.fm will be discarded.':
      '1 scrobble que Last.fm aún no ha confirmado se descartará.', // M
  '{count} scrobbles not yet confirmed by Last.fm will be discarded.':
      '{count} scrobbles que Last.fm aún no ha confirmado se descartarán.', // M
  'Automatic scrobbling': 'Scrobbling automático', // T
  'Recommendations on Home': 'Recomendaciones en Home', // T
  'Your loved tracks in sync': 'Tus favoritos sincronizados', // T
  'Coming soon': 'Próximamente', // M
  'on': 'activado', // M
  'off': 'desactivado', // M
  'Powered by Last.fm': 'Con tecnología de Last.fm', // M
  'Importing your loved tracks': 'Importando tus favoritos', // M
  'Syncing…': 'Sincronizando…', // M
  'Paused': 'En pausa', // M
  "Paused · Last.fm isn't responding": 'En pausa · Last.fm no responde', // M
  'Paused · Last.fm sent an incomplete list, retrying':
      'En pausa · Last.fm envió una lista incompleta, reintentando', // M
  'Paused · Last.fm requires Pro on this server':
      'En pausa · Last.fm requiere Pro en este servidor',
  "Last.fm recommendations and loved sync are paused for this server: its Last.fm key needs Last.fm Pro. Your scrobbles still arrive, and your likes will be sent when it's back.":
      'Las recomendaciones y la sincronización de «Me gusta» de Last.fm están en pausa en este servidor: su clave de Last.fm necesita Last.fm Pro. Tus scrobbles siguen llegando, y tus «Me gusta» se enviarán cuando vuelva.',
  'Importing your loved tracks · {done} of {total}':
      'Importando tus favoritos · {done} de {total}', // M
  'Up to date · 1 loved track': 'Al día · 1 favorito', // M
  'Up to date · {total} loved tracks': 'Al día · {total} favoritos', // M
  '1 needs your pick': '1 necesita que elijas', // M
  '{count} need your pick': '{count} necesitan que elijas', // M
  "1 couldn't be added": '1 no se pudo añadir', // M
  "{count} couldn't be added": '{count} no se pudieron añadir', // M
  'Sync now': 'Sincronizar ahora', // M
  "Couldn't start the sync. Try again.":
      'No se pudo iniciar la sincronización. Inténtalo de nuevo.', // M
  'Available in {minutes} min': 'Disponible en {minutes} min', // M
  '1 scrobble unconfirmed': '1 scrobble sin confirmar', // M
  '{count} scrobbles unconfirmed': '{count} scrobbles sin confirmar', // M
  '1 discarded': '1 descartado', // M
  '{count} discarded': '{count} descartados', // M
  '1 scrobble discarded': '1 scrobble descartado', // M
  '{count} scrobbles discarded': '{count} scrobbles descartados', // M
  'Retrying…': 'Reintentando…', // M
  'Retry 1 scrobble?': '¿Reintentar 1 scrobble?', // M
  'Retry {count} scrobbles?': '¿Reintentar {count} scrobbles?', // M
  "They may already be on Last.fm. Retrying could duplicate them, and Melora can't remove duplicates.":
      'Puede que ya estén en Last.fm. Reintentar podría duplicarlos, y Melora no puede eliminar duplicados.', // M
  'Retry anyway': 'Reintentar igualmente', // M
  'Recently scrobbled': 'Scrobbles recientes', // T
  "Couldn't retry. Try again.": 'No se pudo reintentar. Inténtalo de nuevo.', // M
  "Couldn't load scrobbling status":
      'No se pudo cargar el estado del scrobbling', // M
  '1 scrobble queued to retry': '1 scrobble en cola para reintentar', // M
  '{count} scrobbles queued to retry':
      '{count} scrobbles en cola para reintentar', // M
  // 25. Importar de Spotify. Reutilizadas de antes: «Try again»,
  // «Import playlist», «Import finished», «Open playlist», «Needs your pick»,
  // «Not found», «Failed», «Import failed», «Reading from Spotify…»,
  // «Finding songs · {done} of {total}» y «Something went wrong. Try again.».
  'Import from Spotify': 'Importar de Spotify', // M
  'Spotify link': 'Enlace de Spotify', // M
  'That does not look like a Spotify link':
      'Eso no parece un enlace de Spotify', // M
  'Melora copies the playlist into your library and fetches any songs that are not on your server yet. It is a one-off copy, not a sync.':
      'Melora copia la playlist en tu biblioteca y descarga las canciones que aún no están en tu servidor. Es una copia única, no una sincronización.', // M
  'Download missing songs': 'Descargar las canciones que faltan', // M
  'Your account cannot download songs. The playlist will still be imported.':
      'Tu cuenta no puede descargar canciones. La playlist se importará igualmente.', // M
  'Look up playlist': 'Buscar playlist', // M
  'Starting…': 'Empezando…', // M
  'Continue in background': 'Continuar en segundo plano', // M
  'The import keeps running on your server if you leave.':
      'La importación sigue en tu servidor si sales.', // M
  'Review 1 pick': 'Revisar 1 elección', // M
  'Review {count} picks': 'Revisar {count} elecciones', // M
  'Lost contact with your server. The import keeps running there.':
      'Se perdió el contacto con tu servidor. La importación sigue allí.', // M
  'Check again': 'Comprobar de nuevo', // M
  'by': 'de', // M
  'Personalized mix': 'Mix personalizado', // M
  "Spotify makes this mix for each listener. You'll get the generic version, not yours.":
      'Spotify crea este mix para cada oyente. Recibirás la versión genérica, no la tuya.', // M
  'Name or description cut': 'Nombre o descripción recortados', // M
  'Long names and descriptions are shortened when imported.':
      'Los nombres y las descripciones largos se acortan al importar.', // M
  'Some items are skipped': 'Se omiten algunos elementos', // M
  "Local files and podcast episodes aren't imported.":
      'Los archivos locales y los episodios de pódcast no se importan.', // M
  'At least 1 local file and 1 episode will be left out.':
      'Quedarán fuera, como mínimo, 1 archivo local y 1 episodio.', // M
  'At least 1 local file and {episodes} episodes will be left out.':
      'Quedarán fuera, como mínimo, 1 archivo local y {episodes} episodios.', // M
  'At least {local} local files and 1 episode will be left out.':
      'Quedarán fuera, como mínimo, {local} archivos locales y 1 episodio.', // M
  'At least {local} local files and {episodes} episodes will be left out.':
      'Quedarán fuera, como mínimo, {local} archivos locales y {episodes} episodios.', // M
  'At least 1 local file will be left out.':
      'Quedará fuera, como mínimo, 1 archivo local.', // M
  'At least {local} local files will be left out.':
      'Quedarán fuera, como mínimo, {local} archivos locales.', // M
  'At least 1 episode will be left out.':
      'Quedará fuera, como mínimo, 1 episodio.', // M
  'At least {episodes} episodes will be left out.':
      'Quedarán fuera, como mínimo, {episodes} episodios.', // M
  'You already imported this': 'Ya importaste esta playlist', // M
  'Pick what to do when you import.': 'Elige qué hacer al importar.', // M
  'Already imported': 'Ya importada', // M
  'This Spotify playlist is already in your library.':
      'Esta playlist de Spotify ya está en tu biblioteca.', // M
  'Open it': 'Abrir', // M (D M/E open: «Abrir»)
  'Import another copy': 'Importar otra copia', // M
  'Looking for the song…': 'Buscando la canción…', // M
  'Found it': 'Encontrada', // M
  "Nothing was downloaded. Use the song's actions below when you want to.":
      'No se descargó nada. Usa las acciones de la canción, abajo, cuando quieras.', // M
  'Which version is it?': '¿Qué versión es?', // M
  'We found more than one match. Choose the right version to open the song.':
      'Encontramos más de una coincidencia. Elige la versión correcta para abrir la canción.', // M
  'Choose a version': 'Elegir una versión', // M
  "We couldn't find that song on YouTube Music.":
      'No encontramos esa canción en YouTube Music.', // M
  'Looking for the album…': 'Buscando el álbum…', // M
  'Saved to your library': 'Guardado en tu biblioteca', // M
  'Which album is it?': '¿Qué álbum es?', // M
  "We couldn't tell for sure. Pick the right one to save it to your library.":
      'No lo tenemos claro. Elige el correcto para guardarlo en tu biblioteca.', // M
  'Saving…': 'Guardando…', // M
  "We couldn't find that album on YouTube Music.":
      'No encontramos ese álbum en YouTube Music.', // M
  'YouTube Music is busy right now. Try again in a moment.':
      'YouTube Music está saturado ahora mismo. Inténtalo de nuevo en un momento.', // M
  "YouTube Music isn't answering. Try again in a moment.":
      'YouTube Music no responde. Inténtalo de nuevo en un momento.', // M
  // Rótulos bajo un recuento (contexto 'count'), en plural.
  'Found@@count': 'Encontradas', // M
  'Downloaded@@count': 'Descargadas', // M
  'Already on your server@@count': 'Ya en tu servidor', // M
  'Pending@@count': 'Pendientes', // M
  'Needs your pick@@count': 'Por elegir', // D
  'Not found@@count': 'Sin encontrar', // M
  'Failed@@count': 'Fallidas', // D
  "We couldn't find that playlist, or it isn't public.":
      'No encontramos esa playlist, o no es pública.', // M
  'Importing from Spotify is temporarily unavailable.':
      'Importar de Spotify no está disponible por ahora.', // M
  'Spotify stopped answering halfway. Nothing was imported — try again.':
      'Spotify dejó de responder a medias. No se importó nada: inténtalo de nuevo.', // M
  'Spotify is limiting requests. Try again in a few minutes.':
      'Spotify está limitando las peticiones. Inténtalo de nuevo en unos minutos.', // M
  "Spotify isn't responding. Try again.":
      'Spotify no responde. Inténtalo de nuevo.', // M
  'This playlist has more than 10,000 songs.':
      'Esta playlist tiene más de 10.000 canciones.', // M
  'The import was interrupted. Try again.':
      'La importación se interrumpió. Inténtalo de nuevo.', // M
  'Too many requests. Wait a moment and try again.':
      'Demasiadas peticiones. Espera un momento e inténtalo de nuevo.', // M
  'You already have imports running. Wait for one to finish.':
      'Ya tienes importaciones en marcha. Espera a que termine una.', // M
  'Daily limit reached. Try again tomorrow.':
      'Has llegado al límite diario. Inténtalo de nuevo mañana.', // M
  'Your account cannot download songs. Turn off the download option and try again.':
      'Tu cuenta no puede descargar canciones. Desactiva la opción de descarga e inténtalo de nuevo.', // M
  'You have reached the maximum number of playlists.':
      'Has llegado al número máximo de playlists.', // M
  "Couldn't reach your Melora server. Check the connection and try again.":
      'No se pudo conectar con tu servidor de Melora. Revisa la conexión e inténtalo de nuevo.', // M
  // 21-23. Perfil (primer trozo) y Ajustes.
  'Your server': 'Tu servidor', // M
  'Version {version}': 'Versión {version}', // M (el diseño: «Versión 1.6»)
  'Edit profile': 'Editar perfil', // T editProfile
  'Your account': 'Tu cuenta', // M (el diseño: «Cuenta y seguridad», otra fila)
  'Appearance': 'Apariencia', // T appearance
  'Notifications': 'Notificaciones', // T notifs
  'Privacy': 'Privacidad', // T privacy
  'Your listening data may be sent to Last.fm if you link your account':
      'Tus datos de escucha pueden enviarse a Last.fm si vinculas tu cuenta', // M
  'Devices': 'Dispositivos', // M
  'Sign out of this device': 'Cerrar sesión en este dispositivo', // M
  'Sign out of other devices': 'Cerrar sesión en los demás dispositivos', // M
  'Sign out of all devices': 'Cerrar sesión en todos los dispositivos', // M
  'Help and about': 'Ayuda y acerca de', // T helpAbout
  // Su profileMeta dice «Oyente desde 2023 · 12.480 pistas»: mismo elemento,
  // su palabra; el recuento es de favoritos en el nuestro, no de pistas.
  'Member since {year}': 'Oyente desde {year}', // T adaptada (profileMeta)
  'Member since {year} · 1 liked song': 'Oyente desde {year} · 1 favorito', // T adaptada
  'Member since {year} · {count} liked songs':
      'Oyente desde {year} · {count} favoritos', // T adaptada
  'Online': 'En línea', // T (online)
  'tracks': 'pistas', // T
  'albums': 'álbumes', // M
  'on disk': 'en disco', // T
  'No music yet': 'Aún no hay música', // M
  '0 tracks · 0 albums': '0 pistas · 0 álbumes', // M
  'search for something to download': 'busca algo para descargar', // M
  "Couldn't load the server figures":
      'No se pudieron cargar las cifras del servidor', // M
  'Tap to retry': 'Toca para reintentar', // M
  "Couldn't load server details":
      'No se pudieron cargar los datos del servidor', // M
  'Loading server figures': 'Cargando las cifras del servidor', // M
  'used of {total}': 'usado de {total}', // M
  'Server': 'Servidor', // T
  'Change server': 'Cambiar de servidor', // M
  'Signing out and changing server…':
      'Cerrando sesión y cambiando de servidor…', // M
  'Signing out…': 'Cerrando sesión…', // M
  'Signing out everywhere…':
      'Cerrando sesión en todos los dispositivos…', // M
  "Couldn't sign out everywhere. Your other devices are still signed in. Try again.":
      'No se pudo cerrar sesión en todos los dispositivos. Tus otros dispositivos siguen con la sesión iniciada. Inténtalo de nuevo.', // M
  'Signs you out of this server on this device.':
      'Cierra tu sesión en este servidor, en este dispositivo.', // M
  'Connected': 'Conectado', // T
  'Not connected': 'Desconectado', // T
  'Server administration': 'Administración del servidor', // M
  'These controls affect every account on your server.':
      'Estos controles afectan a todas las cuentas de tu servidor.', // M (el diseño: «Afecta a todas las cuentas»)
  'Playback': 'Reproducción', // T
  'Streaming quality': 'Calidad de reproducción', // T streamQuality
  'Automatic': 'Automática', // M
  'Gapless playback': 'Sin pausas', // T
  'This section will be completed alongside the feature it configures.':
      'Esta sección se completará junto con la función que configura.', // M
  'This device': 'Este dispositivo', // T device
  'Force effective role': 'Forzar el rol efectivo', // M
  'Force Home state': 'Forzar el estado de Inicio', // M
  'Force Search state': 'Forzar el estado de Búsqueda', // M
  'Force Library state': 'Forzar el estado de Biblioteca', // M
  'Active': 'Activo', // M (el diseño: «activo»)
  'Reset all demo states': 'Restablecer todos los estados de demostración', // M
  'General': 'General', // T
  'Demo states': 'Estados de demostración', // M
  'Development tool: forces states that have no real backend yet. Removed once real data is available':
      'Herramienta de desarrollo: fuerza estados que aún no tienen servidor real. Se retira cuando haya datos reales', // M
  'Sign out': 'Cerrar sesión', // T signOut
  'Sign out?': '¿Cerrar sesión?', // M
  'Sign out everywhere?': '¿Cerrar sesión en todos los dispositivos?', // M
  'Change server?': '¿Cambiar de servidor?', // M
  'Sign out anyway': 'Cerrar sesión de todos modos', // M
  'Change server anyway': 'Cambiar de servidor de todos modos', // M
  '1 listen not sent yet will be deleted.':
      'Se borrará 1 escucha que aún no se ha enviado.', // M
  '{count} listens not sent yet will be deleted.':
      'Se borrarán {count} escuchas que aún no se han enviado.', // M
  // 21-22. Perfil, subvistas.
  'Display name and avatar for this server.':
      'Nombre visible y avatar para este servidor.', // M
  'PNG or JPG, up to 2 MB': 'PNG o JPG, hasta 2 MB', // M
  'Change': 'Cambiar', // T
  'Display name': 'Nombre visible', // T displayName
  'Email': 'Correo electrónico', // M
  'Password and the devices signed in.':
      'Contraseña y dispositivos con sesión iniciada.', // M
  'Sign-in': 'Acceso', // T
  'Security': 'Seguridad', // M
  'Two-factor authentication': 'Verificación en dos pasos', // T twoFa
  'Use my history': 'Usar mi historial', // T adaptada (privRecs)
  'Shape mixes and recommendations':
      'Da forma a tus mixes y recomendaciones', // M
  'Change password': 'Cambiar contraseña', // T changePwd
  'Current password': 'Contraseña actual', // M
  'New password': 'Contraseña nueva', // M
  'Confirm new password': 'Confirma la contraseña nueva', // M
  'At least 10 characters.': 'Mínimo 10 caracteres.', // M
  "You'll be signed out on your other devices.":
      'Se cerrará la sesión en tus otros dispositivos.', // M
  'Save password': 'Guardar contraseña', // M
  'Password changed': 'Contraseña cambiada', // M
  "The passwords don't match.": 'Las contraseñas no coinciden.', // M
  'Enter your current password.': 'Escribe tu contraseña actual.', // M
  'Wrong password.': 'Contraseña incorrecta.', // M
  "Use 10–256 characters. Avoid common passwords and the server's name.":
      'Usa entre 10 y 256 caracteres. Evita contraseñas comunes y el nombre del servidor.', // M
  'Password not changed. Check your connection and try again.':
      'La contraseña no se ha cambiado. Comprueba tu conexión e inténtalo de nuevo.', // M
  'Change email': 'Cambiar correo', // M
  'Add email': 'Añadir correo', // M
  'New email': 'Correo nuevo', // M
  'Leave empty to remove your email.':
      'Déjalo vacío para quitar tu correo.', // M
  'Save email': 'Guardar correo', // M
  'Email updated': 'Correo actualizado', // M
  'Email removed': 'Correo quitado', // M
  'Email not changed. Check your password and try again.':
      'El correo no se ha cambiado. Comprueba tu contraseña e inténtalo de nuevo.', // M
  'Enter a valid email address.': 'Escribe un correo válido.', // M
  'That email is already used by another account.':
      'Ese correo ya lo usa otra cuenta.', // M
  'Email not changed. The server is busy; try again in a moment.':
      'El correo no se ha cambiado. El servidor está ocupado; inténtalo de nuevo en un momento.', // M
  'Email not changed. Check your connection and try again.':
      'El correo no se ha cambiado. Comprueba tu conexión e inténtalo de nuevo.', // M
  "Confirm it's you": 'Confirma que eres tú', // M
  'Enter your password to continue.': 'Escribe tu contraseña para continuar.', // M
  'Your password': 'Tu contraseña', // M
  'Continue': 'Continuar', // M
  'Enter your password.': 'Escribe tu contraseña.', // M
  "That password isn't right.": 'Esa contraseña no es correcta.', // M
  'The server is busy. Try again in a moment.':
      'El servidor está ocupado. Inténtalo de nuevo en un momento.', // M
  'Could not check your password. Check your connection and try again.':
      'No se ha podido comprobar tu contraseña. Comprueba tu conexión e inténtalo de nuevo.', // M
  'Too many attempts. Try again in {seconds} s.':
      'Demasiados intentos. Inténtalo de nuevo en {seconds} s.', // M

  // 21-22. Perfil, editar perfil.
  'Change photo': 'Cambiar foto', // M
  'Remove photo': 'Quitar foto', // M
  'Leave empty to use your username.':
      'Déjalo vacío para usar tu nombre de usuario.', // M
  'Profile updated': 'Perfil actualizado', // M
  'Photo updated': 'Foto actualizada', // M
  'Photo removed': 'Foto quitada', // M
  'Use 1 to 64 characters, without control or invisible characters.':
      'Usa entre 1 y 64 caracteres, sin caracteres de control ni invisibles.', // M
  'That photo is too large. Choose one under 2 MB.':
      'Esa foto es demasiado grande. Elige una de menos de 2 MB.', // M
  'Only PNG and JPEG photos are supported.':
      'Solo se admiten fotos PNG y JPEG.', // M
  'That photo has too many pixels. Choose a smaller image.':
      'Esa foto tiene demasiados píxeles. Elige una imagen más pequeña.', // M
  'Not saved. The server is busy; try again in a moment.':
      'No se ha guardado. El servidor está ocupado; inténtalo de nuevo en un momento.', // M
  'Not saved. Check your connection and try again.':
      'No se ha guardado. Comprueba tu conexión e inténtalo de nuevo.', // M
  'Photo saved. Name not saved; try again.':
      'Foto guardada. El nombre no se ha guardado; inténtalo de nuevo.', // M
  'Active sessions': 'Sesiones activas', // T sessions
  'Current': 'Actual', // T
  'Sign out everywhere': 'Cerrar sesión en todo', // T signOutAll
  'Session signed out': 'Sesión cerrada', // T adaptada (Signed out)
  "Couldn't sign out that device. Check your connection and try again.":
      'No se ha podido cerrar la sesión en ese dispositivo. Comprueba tu conexión e inténtalo de nuevo.', // M
  "Couldn't remove your saved sign-in from this device. Melora may sign you back in the next time it opens.":
      'No se ha podido quitar tu acceso guardado de este dispositivo. Puede que Melora vuelva a iniciar tu sesión la próxima vez que se abra.', // M
  "This device couldn't be remembered: secure storage isn't available here. You'll need to sign in again next time.":
      'No se ha podido recordar este dispositivo: aquí no hay almacenamiento seguro disponible. Tendrás que iniciar sesión de nuevo la próxima vez.', // M
  'Unidentified sign-in': 'Acceso sin identificar', // M
  "Didn't say what it was · {when}": 'No dijo qué era · {when}', // M
  'now': 'ahora', // T adaptada (Madrid · now)
  '{minutes} min ago': 'hace {minutes} min', // T adaptada (Madrid · 2 h ago)
  '{hours} h ago': 'hace {hours} h', // T adaptada (Madrid · 2 h ago)
  'yesterday': 'ayer', // T adaptada (Madrid · yesterday)
  '{days} days ago': 'hace {days} días', // T adaptada (3 days ago)
  'Theme, motion and language.': 'Tema, movimiento e idioma.', // M
  'Theme': 'Tema', // T theme
  'Dark': 'Oscuro', // T
  'Light': 'Claro', // T
  'Auto': 'Automático', // M
  'Reduced motion': 'Reducir movimiento', // T animations
  'Tones down movement in the app: spinners, fades and sliding panels become still or appear instantly.':
      'Reduce el movimiento de la app: los indicadores de carga, los fundidos y los paneles deslizantes se quedan quietos o aparecen al instante.', // M
  'Downloads and server alerts.': 'Descargas y avisos del servidor.', // M
  'Download finished': 'Descarga terminada', // T notifDl
  'When the server finishes a track':
      'Cuando el servidor termina una pista', // T
  'Server problems': 'Problemas del servidor', // T notifServer
  'Server offline or disk full': 'Servidor caído o disco lleno', // T
  'What Melora keeps about your listening on this server.':
      'Lo que Melora guarda de lo que escuchas en este servidor.', // M
  'Private session': 'Sesión privada', // M
  'Private session, on': 'Sesión privada, activada', // M
  'Private session, off': 'Sesión privada, desactivada', // M
  'Spotify import': 'Importación de Spotify', // M
  'Hide what you play on this device for 6 hours':
      'Oculta lo que reproduces en este dispositivo durante 6 horas', // M
  'Ends at {time}': 'Termina a las {time}', // M
  'Use my history for recommendations':
      'Usar mi historial para recomendaciones', // T privRecs
  "Couldn't save that setting. It was put back.":
      'No se ha podido guardar ese ajuste. Se ha dejado como estaba.', // M
  "Couldn't load this setting from the server.":
      'No se ha podido cargar este ajuste desde el servidor.', // M
  "Couldn't confirm that setting was saved. Check it again later.":
      'No se ha podido confirmar que el ajuste se guardara. Compruébalo más tarde.', // M
  'Ends your session on every device':
      'Cierra tu sesión en todos los dispositivos', // M
  'Server administrators can see who requested each download.':
      'Los administradores del servidor pueden ver quién ha pedido cada descarga.', // M
  'Version, guides and diagnostics.': 'Versión, guías y diagnóstico.', // T adaptada (helpAboutSub)
  'Server version': 'Versión del servidor', // M
  'Open source licenses': 'Licencias de código abierto', // T licenses
  // 1-3. Arranque, Conectar, Entrar e invitación.
  'Your music, your way': 'Tu música, a tu manera', // T tagline
  'Connect to your server': 'Conecta con tu servidor', // T welcome
  'Melora streams from the library on your own machine. Point it at your server to begin.':
      'Melora reproduce la biblioteca de tu propia máquina. Indica tu servidor para empezar.', // T welcomeSub
  'Server URL': 'URL del servidor', // T serverUrl
  'or': 'o', // T or
  'Reaching your server': 'Contactando con tu servidor', // T srvConnecting
  'Checking the address over your network.':
      'Comprobando la dirección en tu red.', // T adaptada (srvConnectingSub: «Comprobando melora.io en tu red.»)
  'Server found': 'Servidor encontrado', // T srvOk
  'A Melora server is answering.': 'Un servidor Melora está respondiendo.', // M
  'Authentication required': 'Se requiere autenticación', // T srvAuth
  'This server asks every device to sign in.':
      'Este servidor pide iniciar sesión en cada dispositivo.', // T srvAuthSub
  'That address is not a Melora server':
      'Esa dirección no es un servidor Melora', // T srvInvalid
  'Melora expects a server running a compatible version.':
      'Melora necesita un servidor con una versión compatible.', // T adaptada (srvInvalidSub: «…con la versión 1.4 o superior.»)
  "Couldn't connect to your server":
      'No se pudo conectar con tu servidor', // T srvOffline
  'Check your connection or try again.':
      'Revisa tu conexión o inténtalo de nuevo.', // T srvOfflineSub
  "Couldn't check your saved sign-in":
      'No se pudo comprobar tu acceso guardado', // M
  "Your device's secure storage didn't respond. Your session hasn't been removed. Try again.":
      'El almacenamiento seguro de tu dispositivo no ha respondido. Tu sesión no se ha borrado. Inténtalo de nuevo.', // M
  'This connection is not encrypted': 'Esta conexión no está cifrada', // M
  'Plain HTTP is only allowed on your local network. Use it only on a network you trust.':
      'El HTTP sin cifrar solo se permite en tu red local. Úsalo solo en una red de confianza.', // M
  'Remote servers need HTTPS': 'Los servidores remotos necesitan HTTPS', // M
  'Melora only allows plain HTTP on your local network.':
      'Melora solo permite HTTP sin cifrar en tu red local.', // M
  'Scan QR code': 'Escanear código QR', // T scanQr
  'Coming in a later milestone: scan a QR code from another signed-in device to fill in the address.':
      'Llegará más adelante: escanea un código QR desde otro dispositivo con sesión para rellenar la dirección.', // M
  'Welcome back': 'Bienvenido de nuevo', // T welcomeBack
  'Sign in to your account on this server.':
      'Entra con tu cuenta de este servidor.', // T loginSub
  'Username': 'Usuario', // T username
  'Password': 'Contraseña', // T password
  'Remember this device': 'Recordar este dispositivo', // T remember
  'Sign in': 'Entrar', // T signIn
  'Incorrect username or password': 'Usuario o contraseña incorrectos', // M
  'Enter your username': 'Escribe tu usuario', // M
  'Enter your password': 'Escribe tu contraseña', // M
  'Show@@password': 'Ver', // T show
  'Hide@@password': 'Ocultar', // M
  'Connected to': 'Conectado a', // T adaptada («Conectado a music.melora.io»)
  'Accept invite': 'Aceptar invitación', // M
  'Accept an invite': 'Aceptar una invitación', // M
  'Paste the invite code or the whole invite link you were sent.':
      'Pega el código de invitación o el enlace completo que te enviaron.', // M
  'Invite code or link': 'Código o enlace de invitación', // M
  'Back to sign in': 'Volver a entrar', // M
  'Use a different code': 'Usar otro código', // M
  "This invite code isn't valid": 'Este código de invitación no es válido', // M
  'This invite has expired or was revoked':
      'Esta invitación ha caducado o se ha revocado', // M
  'This invite has already been used': 'Esta invitación ya se ha usado', // M
  "Couldn't check the invite. Check your connection and try again.":
      'No se pudo comprobar la invitación. Revisa tu conexión e inténtalo de nuevo.', // M
  'Checking invite': 'Comprobando invitación', // M
  'Join {server}': 'Unirte a {server}', // M
  '{inviter} invited you as an ': '{inviter} te ha invitado como ', // M
  '{inviter} invited you as a ': '{inviter} te ha invitado como ', // M
  // El rol que no es administrador: su diseño lo llama «Listener / Oyente».
  'User@@role': 'Oyente', // T adaptada (listener)
  'Admin': 'Admin', // T admin
  'Choose how you will sign in.': 'Elige cómo vas a entrar.', // M
  'Letters, numbers, dots, dashes and underscores.':
      'Letras, números, puntos, guiones y guiones bajos.', // M
  'Use 1–64 letters, numbers, dots, dashes or underscores. Not only numbers.':
      'Usa de 1 a 64 letras, números, puntos, guiones o guiones bajos. No solo números.', // M
  'That username is taken': 'Ese usuario ya está en uso', // M
  'Creating account…': 'Creando cuenta…', // M
  'This invite is no longer valid': 'Esta invitación ya no es válida', // M
  "The server can't create accounts right now. Try again later.":
      'El servidor no puede crear cuentas ahora mismo. Inténtalo más tarde.', // M
  "Couldn't create the account. Check your connection and try again.":
      'No se pudo crear la cuenta. Revisa tu conexión e inténtalo de nuevo.', // M
  "Your account was created, but we couldn't sign you in. Go back to sign in.":
      'Tu cuenta se ha creado, pero no hemos podido iniciar tu sesión. Vuelve a entrar.', // M
  'Confirm password': 'Confirmar contraseña', // M
  'Passwords do not match.': 'Las contraseñas no coinciden.', // M
  'Create account': 'Crear cuenta', // M
  // 3 y 27-28. Restablecer contraseña y acciones de pista.
  // Reutilizadas de antes: «New password», «Confirm password», «Add to
  // playlist», «New playlist», «Download», «Cancel», «Retry» y «{count} songs».
  'Reset password': 'Restablecer contraseña', // M
  'Paste the reset code or the whole reset link your admin sent you, then choose a new password.':
      'Pega el código de restablecimiento o el enlace completo que te envió tu administrador y elige una contraseña nueva.', // M
  'Reset code or link': 'Código o enlace de restablecimiento', // M
  'Set new password': 'Establecer contraseña nueva', // M
  'Setting password…': 'Estableciendo contraseña…', // M
  'Paste the reset code or link.':
      'Pega el código o el enlace de restablecimiento.', // M
  "This reset link isn't valid. It may have expired, been used or been replaced. Ask your admin for a new one.":
      'Este enlace de restablecimiento no es válido. Puede haber caducado, haberse usado o haberse sustituido por otro. Pide uno nuevo a tu administrador.', // M
  "The server can't reset passwords right now. Try again later.":
      'El servidor no puede restablecer contraseñas ahora mismo. Inténtalo más tarde.', // M
  "Couldn't set the new password. Check your connection and try again.":
      'No se pudo establecer la contraseña nueva. Revisa tu conexión e inténtalo de nuevo.', // M
  'Too many attempts. Wait {seconds} s and try again.':
      'Demasiados intentos. Espera {seconds} s e inténtalo de nuevo.', // M
  'Your password was changed. Sign in with your new password.':
      'Tu contraseña se ha cambiado. Entra con tu contraseña nueva.', // M
  "Couldn't reach the server. Check your connection and try again.":
      'No se pudo conectar con el servidor. Revisa tu conexión e inténtalo de nuevo.', // M
  'Your session ended. Sign in again.':
      'Tu sesión ha terminado. Vuelve a entrar.', // M
  'Your account has been disabled. Contact the administrator.':
      'Tu cuenta se ha desactivado. Contacta con el administrador.', // M
  'Your password was changed. Sign in again.':
      'Tu contraseña se ha cambiado. Vuelve a entrar.', // M
  'This session was signed out from another device. Sign in again.':
      'Esta sesión se cerró desde otro dispositivo. Vuelve a entrar.', // M
  "Signed in, but your profile couldn't be loaded. Try again.":
      'Has entrado, pero no se pudo cargar tu perfil. Inténtalo de nuevo.', // M
  'Your account was created. Sign in to continue.':
      'Tu cuenta se ha creado. Entra para continuar.', // M
  'Too many attempts. Try again in {seconds}s.':
      'Demasiados intentos. Inténtalo de nuevo en {seconds} s.', // M
  'Track options': 'Opciones de la pista', // M
  'Your playlists are private. Nobody else on the server sees them.':
      'Tus playlists son privadas. Nadie más en el servidor las ve.', // T
  '{count} · private': '{count} · privada', // T (private → privada)
  'Added to {name}': 'Añadida a {name}', // M
  "Couldn't add the track to the playlist. Try again":
      'No se pudo añadir la pista a la playlist. Inténtalo de nuevo', // M
  'Already added': 'Ya añadida', // M
  'This track is already in “{name}”.':
      'Esta pista ya está en «{name}».', // M
  'Add anyway': 'Añadir de todos modos', // M
  "Don't add": 'No añadir', // M
  'Download this track?': '¿Descargar esta pista?', // M
  '“{title}” is not on your server yet. Melora will download it so you can play it.':
      '«{title}» aún no está en tu servidor. Melora la descargará para que puedas reproducirla.', // M
  'Try downloading again?': '¿Volver a intentar la descarga?', // M
  '“{title}” failed to download before. Melora will try to download it again.':
      'La descarga de «{title}» falló antes. Melora volverá a intentarla.', // M
  'Added to your downloads': 'Añadida a tus descargas', // M
  'Requested · {title}': 'Solicitada · {title}', // M
  'Download started · {title}': 'Descarga iniciada · {title}', // M
  '“{title}” is already on your server':
      '«{title}» ya está en tu servidor', // M
  '“{title}” failed before. Use “Try again” to retry it.':
      '«{title}» falló antes. Usa «Reintentar» para volver a probar.', // M (Try again = Reintentar, D)
  "This server doesn't recognize that track.":
      'Este servidor no reconoce esa pista.', // M
  "This server doesn't support downloads yet. It may need an update.":
      'Este servidor aún no admite descargas. Puede que necesite una actualización.', // M
  "This track's identity isn't confirmed yet. Try again in a moment.":
      'La identidad de esta pista aún no está confirmada. Inténtalo de nuevo en un momento.', // M
  "Melora couldn't process that download request.":
      'Melora no pudo procesar esa solicitud de descarga.', // M
  'Too many downloads are active right now. Try again shortly.':
      'Hay demasiadas descargas activas ahora mismo. Inténtalo de nuevo en breve.', // M
  "Melora couldn't reach the server to request this download.":
      'Melora no pudo conectar con el servidor para solicitar esta descarga.', // M
  'Another download from search is still being set up. Try again in a moment.':
      'Otra descarga desde la búsqueda aún se está preparando. Inténtalo de nuevo en un momento.', // M
  "You've reached today's limit for downloads from search results. Try again tomorrow.":
      'Has llegado al límite de hoy para descargas desde los resultados de búsqueda. Inténtalo de nuevo mañana.', // M
  'You already have too many downloads in progress. Try again when some finish.':
      'Ya tienes demasiadas descargas en curso. Inténtalo de nuevo cuando terminen algunas.', // M
  "You're downloading from search too fast. Wait a few seconds.":
      'Estás descargando desde la búsqueda demasiado rápido. Espera unos segundos.', // M
  "Only official songs can be downloaded from search results. This one isn't.":
      'Desde los resultados de búsqueda solo se pueden descargar canciones oficiales. Esta no lo es.', // M
  'Only the audio version of a song can be downloaded. This one is a music video.':
      'Solo se puede descargar la versión de audio de una canción. Esta es un videoclip.', // M
  "This result has no duration, so it can't be downloaded.":
      'Este resultado no tiene duración, así que no se puede descargar.', // M
  "This result is missing its title or artist, so it can't be downloaded.":
      'A este resultado le falta el título o el artista, así que no se puede descargar.', // M
  'The music provider is not responding right now. Try again shortly.':
      'El proveedor de música no responde ahora mismo. Inténtalo de nuevo en breve.', // M
  'Your server is busy right now. Try again shortly.':
      'Tu servidor está ocupado ahora mismo. Inténtalo de nuevo en breve.', // M
  'The server answered with something Melora did not understand.':
      'El servidor respondió algo que Melora no entendió.', // M
  // Los dos de móvil dicen «Liked Songs» y los de escritorio «liked songs»;
  // el diseño tiene una sola frase para el elemento, la de escritorio.
  'Added to your Liked Songs': 'Añadida a tus favoritos', // T adaptada (favAdded)
  'Removed from Liked Songs': 'Quitada de favoritos', // T adaptada (favRemoved)
  'Added to your liked songs': 'Añadida a tus favoritos', // T (favAdded)
  'Removed from liked songs': 'Quitada de favoritos', // T (favRemoved)
  'Tracks download in the order you see them. Tap a queued track to download it next.':
      'Las pistas se descargan en el orden que ves. Toca una pista en cola para descargarla la siguiente.', // M
  'Missing tracks added to your downloads':
      'Pistas que faltan añadidas a tus descargas', // M
  'Everything here is already on your server':
      'Todo lo de aquí ya está en tu servidor', // M
  'Download request cancelled': 'Solicitud de descarga cancelada', // M
  'Daily download limit': 'Límite diario de descargas', // M
  // Los cuatro casos de 1 / varias: el inglés es el mismo en todos.
  '{fitsToday} songs will download now. The other {later} will start automatically as your daily limit frees up.':
      '{fitsToday} canciones se descargarán ahora. Las otras {later} empezarán automáticamente cuando se libere tu límite diario.', // M
  '{fitsToday} songs will download now. The other {later} will start automatically as your daily limit frees up.@@one one':
      '{fitsToday} canción se descargará ahora. {later} más empezará automáticamente cuando se libere tu límite diario.', // M
  '{fitsToday} songs will download now. The other {later} will start automatically as your daily limit frees up.@@one many':
      '{fitsToday} canción se descargará ahora. Las otras {later} empezarán automáticamente cuando se libere tu límite diario.', // M
  '{fitsToday} songs will download now. The other {later} will start automatically as your daily limit frees up.@@many one':
      '{fitsToday} canciones se descargarán ahora. {later} más empezará automáticamente cuando se libere tu límite diario.', // M
  "There's no active download of yours to cancel.":
      'No tienes ninguna descarga activa que cancelar.', // M
  "You don't have permission to cancel downloads.":
      'No tienes permiso para cancelar descargas.', // M
  "This server doesn't support cancelling downloads yet. It may need an update.":
      'Este servidor aún no admite cancelar descargas. Puede que necesite una actualización.', // M
  "Melora couldn't reach the server to cancel this download.":
      'Melora no pudo conectar con el servidor para cancelar esta descarga.', // M
  'This track is already downloading': 'Esta pista ya se está descargando', // M
  'Playing next': 'Se reproducirá a continuación', // M
  'Added to queue': 'Añadida a la cola', // M
  'On your server · {subject}': 'En tu servidor · {subject}', // D stAvailable
  '{available} of {total} on your server · {subject}':
      '{available} de {total} en tu servidor · {subject}', // M
  '{count} songs@@one': '{count} canción', // M
  'Nothing here is on your server yet. Download something first.':
      'Aún no hay nada de esto en tu servidor. Descarga algo primero.', // M
  "Melora couldn't play this track. Try again in a moment.":
      'Melora no pudo reproducir esta pista. Inténtalo de nuevo en un momento.', // M
  'Confirm': 'Confirmar', // M
  'Close': 'Cerrar', // M
  // 27-28. Shells, navegación y listas de duplicados.
  // Reutilizadas de antes: «Your playlists», «Administration», «Album»,
  // «Artist», «Playlist», «Mix», «Queue», «Go to artist», «Artists»,
  // «Try again».
  'Back (Alt+Left)': 'Atrás (Alt+Izquierda)', // M
  'Forward (Alt+Right)': 'Adelante (Alt+Derecha)', // M
  'Search songs, artists, albums':
      'Busca canciones, artistas, álbumes', // T adaptada (searchPlaceholder, sin «…»)
  'Clear search': 'Borrar búsqueda', // M
  '{count} · downloads': '{count} · descargas', // M
  'Download queue': 'Cola de descargas', // M
  'Library, downloads and history live on your server.':
      'Biblioteca, descargas e historial viven en tu servidor.', // T (serverSideline)
  'Hide panel': 'Ocultar panel', // M
  'Length': 'Duración', // T adaptada (colTime)
  'Format': 'Formato', // T (factFormat)
  'Quality': 'Calidad', // M
  'Mute': 'Silenciar', // M
  'Account': 'Cuenta', // M
  'Player': 'Reproductor', // M
  'Edit playlist': 'Editar playlist', // M
  'Scaffold screen — replaced by the real UI':
      'Pantalla provisional: la sustituye la interfaz real', // M
  'Duplicates': 'Duplicados', // M
  'No duplicates found': 'No se han encontrado duplicados', // M
  '1 possible duplicate': '1 posible duplicado', // M
  '{count} possible duplicates': '{count} posibles duplicados', // M
  'Melora proposes pairs that look like the same track or artist. Nothing is merged unless you confirm it.':
      'Melora propone pares que parecen la misma pista o el mismo artista. No se fusiona nada si no lo confirmas.', // M
  'Tracks': 'Pistas', // T
  'Merge history': 'Historial de fusiones', // M
  'Compare': 'Comparar', // M
  'Not a duplicate': 'No es un duplicado', // M
  'More actions': 'Más acciones', // M
  'No possible duplicates': 'No hay posibles duplicados', // M
  'Melora proposes pairs with the same title, artist and a similar length.':
      'Melora propone pares con el mismo título, el mismo artista y una duración parecida.', // M
  "Couldn't load the list.": 'No se pudo cargar la lista.', // M
  ' Check your connection and try again. Nothing was changed.':
      ' Comprueba tu conexión e inténtalo de nuevo. No se ha cambiado nada.', // M
  'Loading possible duplicates': 'Cargando posibles duplicados', // M
  'Marked as not a duplicate': 'Marcado como no duplicado', // M
  'Undo': 'Deshacer', // M
  'This pair changed.': 'Este par ha cambiado.', // M
  ' Refresh the list.': ' Actualiza la lista.', // M
  'Refresh': 'Actualizar', // M
  "Couldn't mark this pair as not a duplicate. Nothing was changed.":
      'No se pudo marcar este par como no duplicado. No se ha cambiado nada.', // M
  "Couldn't undo. This pair is still marked as not a duplicate.":
      'No se pudo deshacer. Este par sigue marcado como no duplicado.', // M
  'Pair no longer available': 'Este par ya no está disponible', // M
  'Refresh the list': 'Actualiza la lista', // M
  'Track A': 'Pista A', // M
  'Track B': 'Pista B', // M
  'Why proposed': 'Por qué se propone', // M
  'Pairs': 'Pares', // M
  "Couldn't load duplicates": 'No se pudieron cargar los duplicados', // M
  'leaving the list…': 'saliendo de la lista…', // M
  'Same title · same artist · Δ {delta}':
      'Mismo título · mismo artista · Δ {delta}', // M
  '2 artists': '2 artistas', // T (artists)
  'Artist A': 'Artista A', // M
  'Artist B': 'Artista B', // M
  '1 track': '1 pista', // T (tracks)
  '{count} tracks': '{count} pistas', // T (tracks)
  'Melora proposes artists with the same name or the same MusicBrainz ID.':
      'Melora propone artistas con el mismo nombre o el mismo MusicBrainz ID.', // M
  "You don't have permission to correct the catalog.":
      'No tienes permiso para corregir el catálogo.', // M
  ' Ask the Owner to give you access.':
      ' Pídele al Propietario que te dé acceso.', // M (Owner = Propietario, aprobado)
  'Same name · same MusicBrainz ID':
      'Mismo nombre · mismo MusicBrainz ID', // M
  'Same name': 'Mismo nombre', // M
  'Same MusicBrainz ID': 'Mismo MusicBrainz ID', // M

  // Comparar y fusionar duplicados.
  'Catalog data only. Pick the one to keep; the other is merged into it.':
      'Solo datos del catálogo. Elige cuál conservar; el otro se fusiona con él.', // M
  'Keeps': 'Se queda', // M
  'Will be merged': 'Se fusionará', // M
  'Keep this one': 'Conservar esta opción', // M (sirve a pistas y artistas: sin género)
  'Merge': 'Fusionar', // M
  // Cabecera de columna del registro de fusiones: sustantivo, no verbo.
  'Merge@@column': 'Fusión', // M
  'Merging…': 'Fusionando…', // M
  'Version': 'Versión', // M
  'Content': 'Contenido', // M
  'Recording': 'Grabación', // M
  'Audio': 'Audio', // M
  'Added': 'Añadido', // M
  'No album': 'Sin álbum', // M
  'No recording': 'Sin grabación', // M
  'Audio available': 'Audio disponible', // M
  'No audio': 'Sin audio', // M
  'Downloading…': 'Descargando…', // M
  'Explicit': 'Explícito', // M
  'Clean': 'Limpio', // M
  'Loading the comparison': 'Cargando la comparación', // M
  "Couldn't load the comparison.": 'No se pudo cargar la comparación.', // M
  ' Nothing was changed.': ' No se ha cambiado nada.', // M
  'Length differs by {delta}.': 'La duración difiere en {delta}.', // M
  ' These may be different versions.': ' Pueden ser versiones distintas.', // M
  'Different version tags.': 'Etiquetas de versión distintas.', // M
  'In the catalog': 'En el catálogo', // M
  'No YouTube Music link': 'Sin enlace de YouTube Music', // M
  'No MusicBrainz ID': 'Sin MusicBrainz ID', // M
  'These artists have different MusicBrainz IDs, so they are different artists.':
      'Estos artistas tienen MusicBrainz ID distintos, así que son artistas diferentes.', // M
  'Merge these artists?': '¿Fusionar estos artistas?', // M
  " Likes, follows and other listener data move to the one that stays. Nobody's data is shown to you.":
      ' Favoritos, seguidos y otros datos de los oyentes pasan al que se queda. No se te muestran los datos de nadie.', // M
  'MusicBrainz and YouTube Music links':
      'enlaces de MusicBrainz y YouTube Music', // M
  'MusicBrainz link': 'enlace de MusicBrainz', // M
  'YouTube Music link': 'enlace de YouTube Music', // M
  'no links': 'sin enlaces', // M
  'Melora is busy with these artists.':
      'Melora está ocupada con estos artistas.', // M
  'Merged into «{name}»': 'Fusionado en «{name}»', // M
  'Merge these tracks?': '¿Fusionar estas pistas?', // M
  " Likes, playlists and other listener data move to the one that stays. Nobody's data is shown to you.":
      ' Favoritos, playlists y otros datos de los oyentes pasan a la que se queda. No se te muestran los datos de nadie.', // M
  'with audio': 'con audio', // M
  'no audio': 'sin audio', // M
  'downloading': 'descargando', // M
  'The kept track keeps its audio.':
      'La pista que se queda conserva su audio.', // M
  'The kept track takes the audio of the other one.':
      'La pista que se queda toma el audio de la otra.', // M
  'Neither track has audio.': 'Ninguna de las dos pistas tiene audio.', // M
  'The download of ': 'La descarga de ', // M
  ' will be cancelled.': ' se cancelará.', // M
  'You can undo this from Merge history. Changes listeners make after the merge are kept.':
      'Puedes deshacerlo desde el Historial de fusiones. Los cambios que hagan los oyentes después de la fusión se conservan.', // M
  'You can undo this from Merge history. A cancelled download is not restarted, and changes listeners make after the merge are kept.':
      'Puedes deshacerlo desde el Historial de fusiones. Una descarga cancelada no se reinicia, y los cambios que hagan los oyentes después de la fusión se conservan.', // M
  'Reason (optional)': 'Motivo (opcional)', // M
  'Why are you merging these?': '¿Por qué los fusionas?', // M
  "Please don't write personal data.":
      'Por favor, no escribas datos personales.', // M
  "The reason can't be longer than 500 characters.":
      'El motivo no puede superar los 500 caracteres.', // M
  'This pair changed while you were looking.':
      'Este par cambió mientras lo mirabas.', // M
  ' Refresh.': ' Actualiza.', // M
  'Melora is busy with these tracks.':
      'Melora está ocupada con estas pistas.', // M
  ' Try again in a moment.': ' Inténtalo de nuevo en un momento.', // M
  "Couldn't merge.": 'No se pudo fusionar.', // M
  'Merged into {title}': 'Fusionado en {title}', // M
  'Undoing the merge…': 'Deshaciendo la fusión…', // M
  'Merge undone': 'Fusión deshecha', // M

  // Registro de merges y 26. Administración, portada.
  'Users': 'Usuarios', // M
  'Invite user': 'Invitar usuario', // T (inviteUser)
  'Disable': 'Desactivar', // M
  'Change role': 'Cambiar rol', // M
  'Transfer ownership': 'Transferir la propiedad', // M
  'Invitations': 'Invitaciones', // M
  'Requested by': 'Solicitado por', // M
  'Storage': 'Almacenamiento', // M (el diseño: «Almacenamiento y copias»)
  'Sources': 'Fuentes', // M (el diseño: «Fuentes de descarga»)
  'Pick a section from Profile to manage this instance.':
      'Elige una sección en Perfil para administrar esta instancia.', // M
  'Owner': 'Propietario', // T (owner); glosario aprobado
  'Listener': 'Oyente', // T (listener)
  'Users and access': 'Usuarios y accesos', // T (admUsersTitle)
  'Accounts that can sign in to your server.':
      'Cuentas que pueden entrar en tu servidor.', // T adaptada (admUsersLead)
  '1 account': '1 cuenta', // T adaptada (accounts)
  '{count} accounts': '{count} cuentas', // T adaptada (accounts)
  'Accounts and roles': 'Cuentas y roles', // M
  'Loading accounts…': 'Cargando las cuentas…', // M
  'The server is busy right now. Try again in a moment.':
      'El servidor está ocupado ahora mismo. Inténtalo de nuevo en un momento.', // M
  'Could not load the accounts.': 'No se pudieron cargar las cuentas.', // M
  'You no longer have access to the accounts.':
      'Ya no tienes acceso a las cuentas.', // M
  '(you)': '(tú)', // M
  'never signed in': 'nunca ha entrado', // M
  'User': 'Usuario', // M (columna; el rol es 'User@@role')
  'Role': 'Rol', // M
  'Last seen': 'Visto por última vez', // M

  'Loading the merge history': 'Cargando el historial de fusiones', // M
  'No merges yet': 'Aún no hay fusiones', // M
  'Merges you confirm will be listed here so you can undo them.':
      'Las fusiones que confirmes aparecerán aquí para que puedas deshacerlas.', // M
  "Couldn't load the merge history.":
      'No se pudo cargar el historial de fusiones.', // M
  'Merged': 'Fusionado', // M
  'Undo merge': 'Deshacer fusión', // M
  'Undoing…': 'Deshaciendo…', // M
  'The pair is back in Duplicates.': 'El par ha vuelto a Duplicados.', // M
  'Undone today': 'Deshecha hoy', // M
  'Undone {day} {month}': 'Deshecha el {day} {month}', // M
  'Undo the later merge into «{title}» first':
      'Deshaz antes la fusión posterior en «{title}»', // M
  '«{title}» has new audio since the merge':
      '«{title}» tiene audio nuevo desde la fusión', // M
  'This merge was already undone': 'Esta fusión ya se deshizo', // M
  "This merge can't be undone right now":
      'Esta fusión no se puede deshacer ahora mismo', // M
  "Couldn't undo: {reason}.": 'No se pudo deshacer. {reason}.', // M
  "Couldn't undo: this merge no longer exists.":
      'No se pudo deshacer: esta fusión ya no existe.', // M
  "Couldn't undo. Nothing was changed.":
      'No se pudo deshacer. No se ha cambiado nada.', // M
  'Undo the later merge into «{name}» first':
      'Deshaz antes la fusión posterior en «{name}»', // M
  'Video: {id}': 'Vídeo: {id}', // M
  'Added {date}': 'Añadido el {date}', // M
  '✓ Keeps': '✓ Se queda', // M
  '⚠ Duration differs by {delta}.': '⚠ La duración difiere en {delta}.', // M
  '⚠ Different version tags': '⚠ Etiquetas de versión distintas', // M
  ' — check it is the same recording before merging.':
      ' — comprueba que es la misma grabación antes de fusionar.', // M
  '«{title}» (added {added}, {audio})':
      '«{title}» (añadido el {added}, {audio})', // M
  ' will be merged into ': ' se fusionará con ', // M
  '⚠ The download of the track that is merged will be cancelled.':
      '⚠ Se cancelará la descarga de la pista que se fusiona.', // M
  'Why are you merging these two?': '¿Por qué fusionas estos dos?', // M
  "Up to 500 characters. Don't write personal data.":
      'Hasta 500 caracteres. No escribas datos personales.', // M
  "Couldn't merge": 'No se pudo fusionar', // M
  'This pair changed while you were looking. Refresh.':
      'Este par cambió mientras lo mirabas. Actualiza.', // M
  'Duplicates ›': 'Duplicados ›', // M
  'When': 'Cuándo', // M
  'By': 'Por', // M
  'Status': 'Estado', // M
  '✓ Merged': '✓ Fusionado', // M
  '↶ Undone {date}': '↶ Deshecha el {date}', // M
  'Track · {artist}': 'Pista · {artist}', // M
  'The pair is back in the list': 'El par ha vuelto a la lista', // M
  "Couldn't load the merge history": 'No se pudo cargar el historial de fusiones', // M
  'In the catalogue': 'En el catálogo', // M
  'These artists have different MusicBrainz IDs, so they are different artists':
      'Estos artistas tienen MusicBrainz ID distintos, así que son artistas diferentes', // M

  // 26. Administración: auditoría, invitaciones y detalle de cuenta.
  'Audit log': 'Registro de auditoría', // M
  'Who did what, and when': 'Quién hizo qué y cuándo', // M
  'Who did what, and when. Read-only.':
      'Quién hizo qué y cuándo. Solo lectura.', // M
  'Invites': 'Invitaciones', // M
  'Accounts': 'Cuentas', // M
  'Sign-ins': 'Accesos', // T adaptada (Sign-in = Acceso)
  'Last 7 days': 'Últimos 7 días', // T adaptada (Last 30 days = Últimos 30 días)
  'Loading the audit log…': 'Cargando el registro de auditoría…', // M
  'No events to show.': 'No hay eventos que mostrar.', // M
  'Could not load the audit log.':
      'No se pudo cargar el registro de auditoría.', // M
  'You no longer have access to the audit log.':
      'Ya no tienes acceso al registro de auditoría.', // M
  'Loading more…': 'Cargando más…', // M
  'Could not load more events.': 'No se pudieron cargar más eventos.', // M
  'Event': 'Evento', // M
  'Actor': 'Autor', // M
  'Target': 'Objetivo', // M
  'Unknown user': 'Usuario desconocido', // M
  'The system': 'El sistema', // M
  '{pseudonym} (pseudonymized)': '{pseudonym} (seudonimizado)', // M
  '{actor} disabled account {target}':
      '{actor} desactivó la cuenta {target}', // M
  '{actor} enabled account {target}': '{actor} activó la cuenta {target}', // M
  '{actor} changed the role of {target} from {before} to {after}':
      '{actor} cambió el rol de {target} de {before} a {after}', // M
  '{actor} changed the role of {target}':
      '{actor} cambió el rol de {target}', // M
  '{actor} changed the permissions of {target} ({revoked} removed, {restored} restored)':
      '{actor} cambió los permisos de {target} (quitados: {revoked}, restaurados: {restored})', // M
  '{actor} changed the permissions of {target}':
      '{actor} cambió los permisos de {target}', // M
  '{actor} changed their email': '{actor} cambió su correo', // M
  '{actor} changed their password': '{actor} cambió su contraseña', // M
  '{actor} changed their display name':
      '{actor} cambió su nombre visible', // M
  '{actor} changed their profile photo':
      '{actor} cambió su foto de perfil', // M
  '{actor} changed their profile': '{actor} cambió su perfil', // M
  '{actor} created an account': '{actor} creó una cuenta', // M
  '{actor} created account {target}': '{actor} creó la cuenta {target}', // M
  '{actor} deleted an account': '{actor} eliminó una cuenta', // M
  '{actor} deleted account {target}': '{actor} eliminó la cuenta {target}', // M
  '{actor} had a session revoked': 'Se revocó una sesión de {actor}', // M
  '{actor} signed out 1 session': '{actor} cerró 1 sesión', // M
  '{actor} signed out {count} sessions':
      '{actor} cerró {count} sesiones', // M
  '{actor} created a User invite':
      '{actor} creó una invitación de Oyente', // M
  '{actor} created an Admin invite':
      '{actor} creó una invitación de Admin', // M
  '{actor} created an invite': '{actor} creó una invitación', // M
  '{actor} revoked a User invite when its creator lost access':
      '{actor} revocó una invitación de Oyente cuando su creador perdió el acceso', // M
  '{actor} revoked an Admin invite when its creator lost access':
      '{actor} revocó una invitación de Admin cuando su creador perdió el acceso', // M
  '{actor} revoked an invite when its creator lost access':
      '{actor} revocó una invitación cuando su creador perdió el acceso', // M
  'A User invite was revoked after too many failed attempts':
      'Se revocó una invitación de Oyente tras demasiados intentos fallidos', // M
  'An Admin invite was revoked after too many failed attempts':
      'Se revocó una invitación de Admin tras demasiados intentos fallidos', // M
  'An invite was revoked after too many failed attempts':
      'Se revocó una invitación tras demasiados intentos fallidos', // M
  '{actor} revoked a User invite': '{actor} revocó una invitación de Oyente', // M
  '{actor} revoked an Admin invite':
      '{actor} revocó una invitación de Admin', // M
  '{actor} revoked an invite': '{actor} revocó una invitación', // M
  '{actor} accepted an invite': '{actor} aceptó una invitación', // M
  '{when} · actor {actor}': '{when} · autor {actor}', // M
  '{when} · actor {actor} · target {target}':
      '{when} · autor {actor} · objetivo {target}', // M

  // Detalle de cuenta.
  'Account active': 'Cuenta activa', // M
  'Disabled accounts cannot sign in':
      'Las cuentas desactivadas no pueden entrar', // M
  'Permissions': 'Permisos', // M
  'Creates a one-time link': 'Crea un enlace de un solo uso', // M
  "When {name} uses this link, they'll be signed out of every device. This link is shown only once.":
      'Cuando {name} use este enlace, se cerrará su sesión en todos los dispositivos. Este enlace solo se muestra una vez.', // M
  '1 hour': '1 hora', // M
  '{hours} hours': '{hours} horas', // M
  '{days} days': '{days} días', // M
  'Single use. It expires in {span}. Send it to {name} over a channel you trust.':
      'Un solo uso. Caduca en {span}. Envíaselo a {name} por un canal en el que confíes.', // M
  'Make owner': 'Hacer propietario', // M (Owner = Propietario)
  'Transfers ownership to {name}': 'Transfiere la propiedad a {name}', // M
  'Delete user…': 'Eliminar usuario…', // M
  'Delete {name}?': '¿Eliminar a {name}?', // M
  'Delete {name}': 'Eliminar a {name}', // M
  'Deleting…': 'Eliminando…', // M
  '{name} was deleted': '{name} se ha eliminado', // M
  'Password not confirmed. Nothing was deleted.':
      'Contraseña no confirmada. No se ha eliminado nada.', // M
  'This is the last Owner. Make another account Owner before deleting it.':
      'Es el último Propietario. Haz Propietario a otra cuenta antes de eliminarla.', // M
  'This account no longer exists. Nothing was deleted.':
      'Esta cuenta ya no existe. No se ha eliminado nada.', // M
  "The server can't record this right now. Nothing was deleted. Try again.":
      'El servidor no puede registrarlo ahora mismo. No se ha eliminado nada. Inténtalo de nuevo.', // M
  'Will be deleted': 'Se eliminará', // M
  'Will be kept': 'Se conservará', // M
  'Library: liked songs, saved albums, followed artists':
      'Biblioteca: favoritos, álbumes guardados, artistas seguidos', // M (favoritos: palabra del diseño)
  'All playlists created by {name}':
      'Todas las playlists creadas por {name}', // M
  'Listening history and Last.fm link':
      'Historial de escucha y vínculo con Last.fm', // M
  'Shared audio files on the server (other users may have them)':
      'Archivos de audio compartidos en el servidor (otros usuarios pueden tenerlos)', // M
  'Audit log entries, with the name pseudonymized':
      'Entradas del registro de auditoría, con el nombre seudonimizado', // M
  'This cannot be undone.': 'Esto no se puede deshacer.', // M
  "Couldn't delete the account. Try again.":
      'No se pudo eliminar la cuenta. Inténtalo de nuevo.', // M
  'Make {name} the owner?': '¿Hacer propietario a {name}?', // M
  '{name} becomes the only Owner. You will become an Admin and lose the ability to change other admins or transfer ownership.':
      '{name} pasará a ser el único Propietario. Tú pasarás a ser Admin y perderás la posibilidad de cambiar a otros admins o transferir la propiedad.', // M
  'Transferring…': 'Transfiriendo…', // M
  '{name} is now the owner': '{name} es ahora el propietario', // M
  "That password isn't right": 'Esa contraseña no es correcta', // M
  'Only an active admin can become the owner':
      'Solo un admin activo puede ser el propietario', // M
  'This account no longer exists. Nothing changed.':
      'Esta cuenta ya no existe. No ha cambiado nada.', // M
  "The server can't record this right now. Nothing changed. Try again.":
      'El servidor no puede registrarlo ahora mismo. No ha cambiado nada. Inténtalo de nuevo.', // M
  "Couldn't transfer ownership. Try again.":
      'No se pudo transferir la propiedad. Inténtalo de nuevo.', // M
  'Loading account…': 'Cargando la cuenta…', // M
  'Never signed in': 'Nunca ha entrado', // M
  'joined {date}': 'se unió el {date}', // M
  'no email': 'sin correo', // M
  'Last seen {when}': 'Visto por última vez {when}', // M
  'This account no longer exists.': 'Esta cuenta ya no existe.', // M
  'Not available yet': 'Aún no está disponible', // M
  'Account disabled': 'Cuenta desactivada', // M
  'Account enabled': 'Cuenta activada', // M
  'Role changed to {role}': 'Rol cambiado a {role}', // M
  'Permissions updated': 'Permisos actualizados', // M
  'This account was changed somewhere else. Showing its current state.':
      'Esta cuenta se cambió en otro sitio. Mostrando su estado actual.', // M
  'Could not complete that. Try again.':
      'No se pudo completar. Inténtalo de nuevo.', // M

  // 26. Administración: invitaciones pendientes, crear invitación y cola.
  'Pending invites': 'Invitaciones pendientes', // M
  'User invite': 'Invitación de Oyente', // M
  'Admin invite': 'Invitación de Admin', // M
  'Invite@@column': 'Invitación', // M
  'Created by / expires': 'Creada por / caduca', // M
  'Could not load the pending invites.':
      'No se pudieron cargar las invitaciones pendientes.', // M
  'You no longer have permission to see invites.':
      'Ya no tienes permiso para ver las invitaciones.', // M
  'Created by {createdBy} · expires {expiresIn}':
      'Creada por {createdBy} · caduca {expiresIn}', // M
  '{createdBy} · expires {expiresIn}':
      '{createdBy} · caduca {expiresIn}', // M
  'Pending invite': 'Invitación pendiente', // M
  'Created by': 'Creada por', // M
  'Created': 'Creada', // M
  'Expires': 'Caduca', // M
  'For security the link cannot be shown again. If it was lost, revoke this invite and create a new one.':
      'Por seguridad, el enlace no se puede volver a mostrar. Si se perdió, revoca esta invitación y crea una nueva.', // M
  'Revoke invite': 'Revocar invitación', // M
  'Revoking…': 'Revocando…', // M
  'Revoke this invite?': '¿Revocar esta invitación?', // M
  'The link stops working right away. This cannot be undone.':
      'El enlace deja de funcionar de inmediato. Esto no se puede deshacer.', // M
  'Invite revoked': 'Invitación revocada', // M
  'This invite is no longer pending, or it is not yours to revoke. The list has been refreshed.':
      'Esta invitación ya no está pendiente, o no te corresponde revocarla. Se ha actualizado la lista.', // M
  'Could not revoke the invite. Try again.':
      'No se pudo revocar la invitación. Inténtalo de nuevo.', // M
  'Invite a user': 'Invitar usuario', // T adaptada (inviteUser)
  'Creates a single-use link. The person picks their own username and password.':
      'Crea un enlace de un solo uso. La persona elige su propio nombre de usuario y contraseña.', // M
  'Users can listen, build a library and request downloads.':
      'Los oyentes pueden escuchar, crear una biblioteca y pedir descargas.', // M
  'Admins can also manage users and invites.':
      'Los admins también pueden gestionar usuarios e invitaciones.', // M
  'Link expires after': 'El enlace caduca después de', // M
  '24 hours': '24 horas', // M
  '7 days': '7 días', // M
  '30 days': '30 días', // M
  'Create invite': 'Crear invitación', // M
  'Creating…': 'Creando…', // M
  'Invite created': 'Invitación creada', // M
  'This link is shown only once. Copy it now: you will not be able to see it again.':
      'Este enlace se muestra una sola vez. Cópialo ahora: no podrás volver a verlo.', // M
  'Code': 'Código', // M
  'Copy code': 'Copiar código', // M
  'Copy': 'Copiar', // M
  'Share': 'Compartir', // M
  'Could not open the share sheet. The link is still here: copy it instead.':
      'No se pudo abrir el menú de compartir. El enlace sigue aquí: cópialo en su lugar.', // M
  'Done': 'Listo', // M
  'Code copied': 'Código copiado', // M
  'You can revoke the invite at any time from Pending invites.':
      'Puedes revocar la invitación cuando quieras desde Invitaciones pendientes.', // M
  'Link uses this server address: {address}':
      'El enlace usa esta dirección del servidor: {address}', // M
  'in 24 h · single use': 'en 24 h · de un solo uso', // M
  'in {days} days · single use': 'en {days} días · de un solo uso', // M
  'The server address is not valid for invite links, so no invite was created. Check the server address and try again.':
      'La dirección del servidor no es válida para los enlaces de invitación, así que no se creó ninguna invitación. Revisa la dirección del servidor e inténtalo de nuevo.', // M
  'You cannot invite someone with that role. No invite was created.':
      'No puedes invitar a alguien con ese rol. No se creó ninguna invitación.', // M
  'The server cannot record invites right now, so no invite was created. Try again in a moment.':
      'El servidor no puede registrar invitaciones ahora mismo, así que no se creó ninguna invitación. Inténtalo de nuevo en un momento.', // M
  'Could not create the invite. Try again.':
      'No se pudo crear la invitación. Inténtalo de nuevo.', // M
  'in under a minute': 'en menos de un minuto', // M
  'in {minutes} min': 'en {minutes} min', // M
  'in {hours} h': 'en {hours} h', // M
  'in 1 day': 'en 1 día', // M
  'in {days} days': 'en {days} días', // M
  'Request downloads': 'Pedir descargas', // M
  "That's you": 'Eres tú', // M
  "The owner can't be changed": 'No se puede cambiar al propietario', // M
  'Only the owner can change another admin':
      'Solo el propietario puede cambiar a otro admin', // M
  "That role can't be assigned here": 'Ese rol no se puede asignar aquí', // M
  "That permission can't be revoked": 'Ese permiso no se puede revocar', // M
  "This person doesn't have that permission":
      'Esta persona no tiene ese permiso', // M
  'This account is disabled': 'Esta cuenta está desactivada', // M
  'This account is already active': 'Esta cuenta ya está activa', // M
  "You don't have permission to do this":
      'No tienes permiso para hacer esto', // M
  'The audit log is unavailable, so nothing was changed. Try again in a moment.':
      'El registro de auditoría no está disponible, así que no se ha cambiado nada. Inténtalo de nuevo en un momento.', // M
  "This server's address can't be used in a reset link. Ask the owner to set the server's public address.":
      'La dirección de este servidor no se puede usar en un enlace de restablecimiento. Pide al propietario que fije la dirección pública del servidor.', // M
  'last seen {when}': 'visto por última vez {when}', // M
  'Invited': 'Invitado', // T (invited)
  'Invitation created': 'Invitación creada', // M
  'Server download queue': 'Cola de descargas del servidor', // T
  'Every job the server is working on, across all accounts.':
      'Todos los trabajos del servidor, de todas las cuentas.', // T adaptada (admQueueLead)
  'The server queue is empty': 'La cola del servidor está vacía', // T
  'Nothing is downloading for any account right now.':
      'Ahora mismo no se descarga nada para ninguna cuenta.', // T
  'All users · 1 job': 'Todos los usuarios · 1 trabajo', // T adaptada (All users · )
  'All users · {jobs} jobs':
      'Todos los usuarios · {jobs} trabajos', // T adaptada (All users · )
  'Jobs by account': 'Trabajos por cuenta', // T
  'Jobs': 'Trabajos', // M
  '1 job': '1 trabajo', // M
  '{jobs} jobs': '{jobs} trabajos', // M
  'active': 'activo', // T
  'queued': 'en cola', // T adaptada (queued)
  'Queue settings': 'Ajustes de la cola', // T
  'Pause the whole queue': 'Pausar toda la cola', // T adaptada (pauseQueue)
  'Affects every account': 'Afecta a todas las cuentas', // T
  'Affects every account · paused by {name} at {time}':
      'Afecta a todas las cuentas · en pausa por {name} desde las {time}', // M
  'a deleted account': 'una cuenta eliminada', // M
  // 26. Administración: pausas y avisos de la cola.
  'Affects every account · paused at {time}':
      'Afecta a todas las cuentas · en pausa desde las {time}', // M
  'Downloads are paused for every account.':
      'Las descargas están en pausa para todas las cuentas.', // M
  'Turn off «Pause the whole queue» to resume.':
      'Desactiva «Pausar toda la cola» para reanudar.', // M
  'Pause downloads for every account?':
      '¿Pausar las descargas de todas las cuentas?', // M
  'No account will start new downloads until you turn the queue back on. '
          'Downloads already running will finish. Each account will see '
          '«Downloads are paused by the administrator».':
      'Ninguna cuenta empezará descargas nuevas hasta que vuelvas a activar la cola. '
          'Las descargas que ya están en curso terminarán. Cada cuenta verá '
          '«El administrador pausó las descargas».', // M
  'Pause downloads': 'Pausar descargas', // M
  'Downloads paused for every account':
      'Descargas en pausa para todas las cuentas', // M
  'Downloads resumed for every account':
      'Descargas reanudadas para todas las cuentas', // M
  'Couldn’t change the pause. Try again.':
      'No se pudo cambiar la pausa. Inténtalo de nuevo.', // M
  'Downloads this account has waiting or running on the server.':
      'Descargas de esta cuenta que están esperando o en curso en el servidor.', // M
  'Loading this account…': 'Cargando esta cuenta…', // M
  'Could not load this account’s downloads.':
      'No se pudieron cargar las descargas de esta cuenta.', // M
  'Back to the queue': 'Volver a la cola', // M
  '{name} has no downloads left.':
      'A {name} no le quedan descargas.', // M
  '1 download appeared or moved to another group.':
      '1 descarga apareció o pasó a otro grupo.', // M
  '{count} downloads appeared or moved to another group.':
      '{count} descargas aparecieron o pasaron a otro grupo.', // M
  '{title} moved to next.': '{title} pasa a ser la siguiente.', // M
  '{title} is back in its place.': '{title} vuelve a su sitio.', // M
  'Progress not known yet': 'Aún no se conoce el progreso', // M
  'Download next': 'Descargar la siguiente', // M
  'Remove priority': 'Quitar prioridad', // M
  'Needs more than one download at a time':
      'Necesita más de una descarga a la vez', // M
  'Waits until more than one download at a time':
      'Espera a que haya más de una descarga a la vez', // M
  '«Download next» moves a track ahead of the rest of the server queue.':
      '«Descargar la siguiente» adelanta una pista al resto de la cola del servidor.', // M
  'Working…': 'Trabajando…', // M
  'It already started downloading.': 'Ya empezó a descargarse.', // M
  'This download no longer exists.': 'Esta descarga ya no existe.', // M
  'You can no longer manage the queue.':
      'Ya no puedes gestionar la cola.', // M
  "Couldn't change the priority. Try again.":
      'No se pudo cambiar la prioridad. Inténtalo de nuevo.', // M
  'Maximum parallel jobs': 'Trabajos en paralelo', // T adaptada (maxJobs)
  'How many downloads the server runs at the same time, for all accounts '
          'together.':
      'Cuántas descargas ejecuta el servidor a la vez, para todas las cuentas juntas.', // M
  'More downloads at once make it more likely that YouTube blocks this '
          'server for a while. If that happens, the server slows down on its own.':
      'Más descargas a la vez hacen más probable que YouTube bloquee este servidor durante un tiempo. '
          'Si pasa, el servidor se frena por su cuenta.', // M
  'Couldn’t change the number of parallel jobs. Try again.':
      'No se pudo cambiar el número de trabajos en paralelo. Inténtalo de nuevo.', // M
  'Maximum parallel jobs set to {value}':
      'Trabajos en paralelo fijados en {value}', // M
  'Retry failed jobs': 'Reintentar los fallidos', // T adaptada (retryFailed)
  '{jobs} can be retried@@one': '{jobs} se puede reintentar', // M
  '{jobs} can be retried': '{jobs} se pueden reintentar', // M
  'No failed downloads': 'No hay descargas fallidas', // M
  'Nothing to retry': 'Nada que reintentar', // M
  'Retry 1 failed download?': '¿Reintentar 1 descarga fallida?', // M
  'Retry {count} failed downloads?':
      '¿Reintentar {count} descargas fallidas?', // M
  'Too many failed downloads to retry in one go.':
      'Hay demasiadas descargas fallidas para reintentarlas de una vez.', // M
  'Couldn’t retry the failed downloads. Try again.':
      'No se pudieron reintentar las descargas fallidas. Inténtalo de nuevo.', // M
  'Retrying 1 failed download': 'Reintentando 1 descarga fallida', // M
  'Retrying {count} failed downloads':
      'Reintentando {count} descargas fallidas', // M
  'They go back to the queue of the accounts that asked for them.':
      'Vuelven a la cola de las cuentas que las pidieron.', // M
  "{count} more failed for good (for example, the track isn't "
          "available) and won't be retried.@@one":
      '{count} más ha fallado para siempre (por ejemplo, la pista no está disponible) y no se reintentará.', // M
  "{count} more failed for good (for example, the track isn't "
          "available) and won't be retried.":
      '{count} más han fallado para siempre (por ejemplo, la pista no está disponible) y no se reintentarán.', // M
  'Retry {count}': 'Reintentar {count}', // M
  "The failed downloads changed. There's nothing left to retry.":
      'Las descargas fallidas han cambiado. Ya no queda nada que reintentar.', // M
  'The number of failed downloads changed.':
      'El número de descargas fallidas ha cambiado.', // M
  'All users': 'Todos los usuarios', // T adaptada (All users · )
  'Loading the server queue…':'Cargando la cola del servidor…', // M
  'Could not load the server queue.':
      'No se pudo cargar la cola del servidor.', // M
  'You no longer have access to the server queue.':
      'Ya no tienes acceso a la cola del servidor.', // M
  'Slowed down until {time}': 'Frenada hasta las {time}', // M
  'Slowed down until {time} — {reason}':
      'Frenada hasta las {time} — {reason}', // M
  'The server did this on its own and will resume by itself.':
      'El servidor lo ha hecho por su cuenta y se reanudará solo.', // M
  'Downloading one at a time for a while — {reason}':
      'Descargando de una en una durante un rato — {reason}', // M
  'YouTube rate limit': 'Límite de peticiones de YouTube', // M
  'YouTube bot check': 'Comprobación anti-bots de YouTube', // M
  'Several tracks in a row were unavailable':
      'Varias pistas seguidas no estaban disponibles', // M
  'Server ›': 'Servidor ›', // M
  'Providers': 'Proveedores', // M
  'Disk, music providers and settings of this Melora server.':
      'Disco, proveedores de música y ajustes de este servidor Melora.', // M
  'Disk usage on the machine running Melora.':
      'Uso de disco en la máquina que ejecuta Melora.', // T (admStorageLead)
  // 26. Administración: almacenamiento y copias de seguridad.
  'Disk': 'Disco', // M
  'Last.fm cache': 'Caché de Last.fm', // M
  'Measuring…': 'Midiendo…', // M
  'Backups': 'Copias de seguridad', // M (el diseño: «Copias» en la leyenda de disco)
  "Couldn't load the backup status":
      'No se pudo cargar el estado de las copias de seguridad', // M
  "The server couldn't read its backups folder":
      'El servidor no pudo leer su carpeta de copias de seguridad', // M
  'Backups are off': 'Las copias de seguridad están desactivadas', // M
  'No backup password is set, so nothing has run and nothing can. It is '
          'set in the server environment.':
      'No hay contraseña de copias de seguridad, así que no se ha ejecutado ninguna ni se puede ejecutar. Se configura en el entorno del servidor.', // M
  'No backup yet': 'Aún no hay ninguna copia', // M
  'Backups are set up, but none has finished.':
      'Las copias de seguridad están configuradas, pero ninguna ha terminado.', // M
  'Backing up…': 'Haciendo copia de seguridad…', // M
  'A backup is running now.': 'Hay una copia de seguridad en curso.', // M
  'The last backup failed': 'La última copia falló', // M
  'The last attempt did not finish and left no new backup.':
      'El último intento no terminó y no dejó ninguna copia nueva.', // M
  'Backup status unknown': 'Estado de la copia desconocido', // M
  "The server can't read when the last attempt ran. The next backup "
          'fixes that.':
      'El servidor no puede leer cuándo se hizo el último intento. La próxima copia lo arregla.', // M
  'Backup status unclear': 'Estado de la copia poco claro', // M
  "The server's record of the last attempt is dated in the future, so "
          "it can't tell whether it worked. The next backup fixes that.":
      'El registro del último intento del servidor tiene fecha futura, así que no puede saber si funcionó. La próxima copia lo arregla.', // M
  "This server reports a backup state this app doesn't know. Updating the "
          'app should fix it.':
      'Este servidor informa de un estado de copia que esta app no conoce. Actualizar la app debería arreglarlo.', // M
  'Last backup: time unknown':
      'Última copia: hora desconocida', // T adaptada (Last backup)
  'Backup status: {state}': 'Estado de la copia: {state}', // M
  'Last backup {ago}': 'Última copia {ago}', // T adaptada (Last backup)
  '{count} of {limit} backups kept':
      '{count} de {limit} copias guardadas', // M
  '1 backup kept': '1 copia guardada', // M
  '{count} backups kept': '{count} copias guardadas', // M
  'just now': 'ahora mismo', // M
  '{days} d ago': 'hace {days} d', // T adaptada (Madrid · hace 2 h)
  'Nightly backup': 'Copia nocturna', // M
  'Changed in the server environment, not here.':
      'Se cambia en el entorno del servidor, no aquí.', // M
  'Off': 'Desactivada', // T (Off, femenino: la copia)
  'On': 'Activada', // M
  'On · {time} {timezone}': 'Activada · {time} {timezone}', // M
  'Last.fm data deletion pending':
      'Eliminación de datos de Last.fm pendiente', // M
  "Last.fm's terms require some of the Last.fm data Melora keeps to be "
          'deleted. That deletion is still pending.':
      'Las condiciones de Last.fm exigen eliminar parte de los datos de Last.fm que guarda Melora. Esa eliminación sigue pendiente.', // M
  "Couldn't check for a pending Last.fm deletion":
      'No se pudo comprobar si hay una eliminación de Last.fm pendiente', // M
  "Last.fm's terms can require deleting some of its data. The server "
          "couldn't tell whether a deletion is pending, so it is not confirmed "
          'either way.':
      'Las condiciones de Last.fm pueden exigir eliminar parte de sus datos. El servidor no pudo saber si hay una eliminación pendiente, así que no se confirma ni una cosa ni la otra.', // M
  "1 folder doesn't count as a backup":
      '1 carpeta no cuenta como copia de seguridad', // M
  "{total} folders don't count as backups":
      '{total} carpetas no cuentan como copias de seguridad', // M
  'These folders in the backups location are not counted as a good '
          'backup. Until they are fixed or removed, old backups may not be '
          'cleaned up.':
      'Estas carpetas de la ubicación de copias no se cuentan como una copia válida. Hasta que se arreglen o se eliminen, puede que no se limpien las copias antiguas.', // M
  'and {hidden} more': 'y {hidden} más', // M
  'Restored on a new instance. Account deletions made after the restored '
          'backup are not known, and those accounts may have come back.':
      'Restaurado en una instancia nueva. Se desconocen las cuentas eliminadas después de la copia restaurada, y esas cuentas pueden haber vuelto.', // M
  'Restored on a new instance. Account deletions made after the backup of '
          '{date} are not known, and those accounts may have come back.':
      'Restaurado en una instancia nueva. Se desconocen las cuentas eliminadas después de la copia del {date}, y esas cuentas pueden haber vuelto.', // M
  'Dismiss': 'Descartar', // M
  'Dismissing…': 'Descartando…', // M
  'Notice dismissed': 'Aviso descartado', // M
  'Only the Owner can dismiss this notice.':
      'Solo el Propietario puede descartar este aviso.', // M
  "The server can't dismiss this notice right now. Try again in a moment.":
      'El servidor no puede descartar este aviso ahora mismo. Inténtalo de nuevo en un momento.', // M
  "The server couldn't read this notice, so it can't be dismissed from "
          'here. Check the server.':
      'El servidor no pudo leer este aviso, así que no se puede descartar desde aquí. Revisa el servidor.', // M
  "The server couldn't remove this notice, and trying again won't help. "
          'Check the server.':
      'El servidor no pudo retirar este aviso y reintentar no lo arregla. Revisa el servidor.', // M
  "Couldn't reach the server to dismiss this notice.":
      'No se pudo contactar con el servidor para descartar este aviso.', // M
  "The notice wasn't dismissed. Something went wrong.":
      'El aviso no se descartó. Algo salió mal.', // M
  'A restore notice exists but could not be read. Check the server.':
      'Existe un aviso de restauración pero no se pudo leer. Revisa el servidor.', // M
  "Backups can't be saved: the backups folder isn't writable.":
      'Las copias no se pueden guardar: la carpeta de copias no admite escritura.', // M
  'After fixing it, restart the server so this warning goes away.':
      'Tras arreglarlo, reinicia el servidor para que el aviso desaparezca.', // M
  'Back up now': 'Hacer copia ahora', // M
  'Another backup is running': 'Hay otra copia en curso', // M
  'Only one backup can run at a time. Try again when it finishes.':
      'Solo se puede hacer una copia a la vez. Inténtalo de nuevo cuando termine.', // M
  'A restore is waiting to run':
      'Hay una restauración esperando para ejecutarse', // M
  'Backups are held back until the restore is done. Try again after that.':
      'Las copias se retienen hasta que termine la restauración. Inténtalo de nuevo después.', // M
  "Backups can't start: no backup password":
      'No se pueden iniciar las copias: falta la contraseña de copias', // M
  'Waiting will not fix this. The server owner has to set the backup '
          'password in the server environment.':
      'Esperar no lo arreglará. El propietario del servidor tiene que configurar la contraseña de copias en el entorno del servidor.', // M
  'A backup ran too recently': 'Se hizo una copia hace muy poco', // M
  'Backups are spaced at least an hour apart. The last attempt may not '
          'have left a backup.':
      'Las copias se espacian al menos una hora. Puede que el último intento no dejara ninguna copia.', // M
  'You can back up again at {time}.':
      'Puedes volver a hacer una copia a las {time}.', // M
  'You can back up again in {minutes} min.':
      'Puedes volver a hacer una copia en {minutes} min.', // M
  'Try again later.': 'Inténtalo de nuevo más tarde.', // M
  "Can't check for a pending restore":
      'No se puede comprobar si hay una restauración pendiente', // M
  "The server couldn't read its restore marker. Its storage has to be "
          'fixed; trying again will not help.':
      'El servidor no pudo leer su marca de restauración. Hay que arreglar su almacenamiento; volver a intentarlo no servirá.', // M
  "Can't check when the last backup ran":
      'No se puede comprobar cuándo se hizo la última copia', // M
  "The server couldn't read its backup records. Its storage has to be "
          'fixed; trying again will not help.':
      'El servidor no pudo leer sus registros de copias. Hay que arreglar su almacenamiento; volver a intentarlo no servirá.', // M
  "Can't record the backup attempt":
      'No se puede registrar el intento de copia', // M
  "The server's instance storage doesn't accept writes. It has to be "
          'fixed before a backup can start.':
      'El almacenamiento de instancia del servidor no acepta escrituras. Hay que arreglarlo antes de poder iniciar una copia.', // M
  "The server couldn't start the backup":
      'El servidor no pudo iniciar la copia', // M
  'It is temporarily unavailable. Try again in a moment.':
      'No está disponible temporalmente. Inténtalo de nuevo en un momento.', // M
  'The backup failed': 'La copia falló', // M
  'It started but did not finish. Find out why before backing up again.':
      'Empezó pero no terminó. Averigua por qué antes de hacer otra copia.', // M
  "The backup didn't run": 'La copia no se ejecutó', // M
  'Another backup was running, so this one was skipped. Try again when it '
          'finishes.':
      'Había otra copia en curso, así que esta se omitió. Inténtalo de nuevo cuando termine.', // M
  'A restore is waiting to run and backups are held back until it is '
          'done. Try again after that.':
      'Hay una restauración esperando para ejecutarse y las copias se retienen hasta que termine. Inténtalo de nuevo después.', // M
  "The server's instance storage doesn't accept writes, so the attempt "
          "couldn't be recorded. It has to be fixed before a backup can run.":
      'El almacenamiento de instancia del servidor no acepta escrituras, así que no se pudo registrar el intento. Hay que arreglarlo antes de poder hacer una copia.', // M
  'Backup result not recognised': 'Resultado de la copia no reconocido', // M
  'The server reported a result this app does not know: {status}.':
      'El servidor informó de un resultado que esta app no conoce: {status}.', // M
  'Technical detail: {errors}': 'Detalle técnico: {errors}', // M
  "Couldn't reach the server": 'No se pudo conectar con el servidor', // M
  'The backup was not started.': 'No se inició la copia.', // M
  "The backup didn't start": 'La copia no se inició', // M
  'The server answered something this app does not know: {detail}.':
      'El servidor respondió algo que esta app no conoce: {detail}.', // M
  "can't be read": 'no se puede leer', // M
  'is dated in the future': 'tiene fecha futura', // M
  "its manifest can't be read": 'no se puede leer su manifiesto', // M
  'its manifest has a bad date':
      'su manifiesto tiene una fecha incorrecta', // M
  'belongs to another Melora instance':
      'pertenece a otra instancia de Melora', // M
  "its manifest doesn't match its name":
      'su manifiesto no coincide con su nombre', // M
  'its database dump is missing or the wrong size':
      'falta su volcado de base de datos o tiene un tamaño incorrecto', // M
  "its manifest times don't add up":
      'las horas de su manifiesto no cuadran', // M
  'unrecognised reason: {reason}': 'motivo no reconocido: {reason}', // M
  'Whole disk, including other files':
      'Todo el disco, incluidos otros archivos', // M
  "Couldn't measure the disk": 'No se pudo medir el disco', // M
  "Couldn't load the library counts":
      'No se pudieron cargar los recuentos de la biblioteca', // M
  "Couldn't load the Last.fm cache": 'No se pudo cargar la caché de Last.fm', // M
  'Not measured yet': 'Aún sin medir', // M
  'The server measures it every hour.': 'El servidor lo mide cada hora.', // M
  "Last.fm isn't configured": 'Last.fm no está configurado', // M
  'There is nothing to cache until it is.':
      'No hay nada que guardar en caché hasta entonces.', // M
  'Frozen': 'Congelada', // M
  'Personal data (all users)': 'Datos personales (todos los usuarios)', // M
  '{size} free': '{size} libres', // M
  'of {size}': 'de {size}', // M

  // 26. Administración: ajustes del servidor. Reutilizadas de
  // antes: «Server», «Security», «Try again», «Change», «Save», «Saving…»,
  // «Loading…», «Done», «Tracks», «Albums», «of {size}».
  'Server settings': 'Ajustes del servidor', // M
  'Server name': 'Nombre del servidor', // M
  'Set MELORA_SERVER_NAME on the server to change it':
      'Para cambiarlo, define MELORA_SERVER_NAME en el servidor', // M
  'Audit log retention': 'Conservación del registro de auditoría', // M
  "Couldn't load": 'No se pudo cargar', // M
  'Security journal': 'Diario de seguridad', // M
  'Healthy': 'En buen estado', // M
  'Not writable': 'No se puede escribir', // M
  '1 day': '1 día', // M
  '{count} days': '{count} días', // M
  'Needs attention: {lines} lines pending':
      'Necesita atención: {lines} líneas pendientes', // M
  'Needs attention: {lines} lines pending, oldest {oldest}':
      'Necesita atención: {lines} líneas pendientes, la más antigua {oldest}', // M
  'Audit log kept {days} days':
      'Registro de auditoría conservado {days} días', // M
  'Security journal needs attention':
      'El diario de seguridad necesita atención', // M
  'How long the server keeps the audit log':
      'Cuánto tiempo conserva el servidor el registro de auditoría', // M
  'Where the server writes security events before the audit log':
      'Dónde escribe el servidor los eventos de seguridad antes de pasarlos al registro de auditoría', // M
  "The server can't write security events":
      'El servidor no puede escribir eventos de seguridad', // M
  'Needs attention': 'Necesita atención', // M
  'days': 'días', // M
  'How long the server keeps the record of sign-ins and admin actions. Older entries are deleted.':
      'Cuánto tiempo conserva el servidor el registro de accesos y acciones de administración. Las entradas más antiguas se eliminan.', // M («acceso»: palabra del diseño para sign-in)
  'Days': 'Días', // M
  'Enter a number of days.': 'Introduce un número de días.', // M
  'Keep it for at least 180 days.': 'Consérvalo al menos 180 días.', // M
  'Keep it for at most 36,500 days.':
      'Consérvalo como máximo 36.500 días.', // M
  'Enter a whole number of days.': 'Introduce un número entero de días.', // M
  "Your account can't change this setting. Nothing was changed.":
      'Tu cuenta no puede cambiar este ajuste. No se cambió nada.', // M
  'Melora had a problem saving this. Nothing was changed. Your value is still here.':
      'Melora tuvo un problema al guardarlo. No se cambió nada. Tu valor sigue aquí.', // M
  "Couldn't confirm the change. Check the value below.":
      'No se pudo confirmar el cambio. Revisa el valor de abajo.', // M
  "Couldn't reach Melora. Nothing was changed. Your value is still here.":
      'No se pudo conectar con Melora. No se cambió nada. Tu valor sigue aquí.', // M
  'Audit log retention is now {duration}.':
      'La conservación del registro de auditoría ahora es de {duration}.', // M
  'Old entries are removed from {size}':
      'Las entradas antiguas se eliminan a partir de {size}', // M
  '{size} of {quota}': '{size} de {quota}', // M
  'Similar artists and tracks': 'Artistas y pistas similares', // M
  'Charts': 'Listas de éxitos', // M
  'Measured just now': 'Medido ahora mismo', // M
  'Measured {minutes} min ago': 'Medido hace {minutes} min', // M
  'Measured {hours} h ago': 'Medido hace {hours} h', // M
  'Measured {days} d ago': 'Medido hace {days} d', // M
  'Services the server relies on.':
      'Servicios de los que depende el servidor.', // M
  'The services this server uses to find and download music. Their settings live on the server.':
      'Los servicios que usa este servidor para encontrar y descargar música. Su configuración está en el servidor.', // M
  "Last.fm keys are set on the server and can't be changed here.":
      'Las claves de Last.fm se definen en el servidor y no se pueden cambiar aquí.', // M
  'All working': 'Todo funciona', // M
  '⚠ 1 needs attention': '⚠ 1 necesita atención', // M
  '⚠ {count} need attention': '⚠ {count} necesitan atención', // M
  "Couldn't load the providers":
      'No se pudieron cargar los proveedores', // M
  'Check your connection to the server and try again.':
      'Revisa tu conexión con el servidor e inténtalo de nuevo.', // M
  "Couldn't refresh. Showing the last known state.":
      'No se pudo actualizar. Se muestra el último estado conocido.', // M
  'Test': 'Probar', // M
  'No credentials needed': 'No necesita credenciales', // M
  'Configured on the server': 'Configurado en el servidor', // M
  'Not configured': 'Sin configurar', // M
  'Set MELORA_LASTFM_API_KEY and MELORA_LASTFM_SHARED_SECRET on the server and restart it':
      'Define MELORA_LASTFM_API_KEY y MELORA_LASTFM_SHARED_SECRET en el servidor y reinícialo', // M
  'Check the key and secret, then restart the server':
      'Revisa la clave y el secreto, y reinicia el servidor', // M
  'Lifted only from the server console':
      'Solo se levanta desde la consola del servidor', // M
  'No problems recorded': 'Sin problemas registrados', // M
  'Update the server to restore downloads.':
      'Actualiza el servidor para recuperar las descargas.', // M
  'Update the server to restore playlist imports.':
      'Actualiza el servidor para recuperar la importación de playlists.', // M
  "Can't test while slowed down":
      'No se puede probar mientras está ralentizado', // M
  "Can't test until it's configured":
      'No se puede probar hasta que se configure', // M
  "Can't test while suspended":
      'No se puede probar mientras está suspendido', // M
  "Can't test while rate limited":
      'No se puede probar mientras hay un límite de peticiones', // M
  "Can't test while downloads are slowed down":
      'No se puede probar mientras las descargas están ralentizadas', // M
  "⚠ Couldn't load the providers. Check your connection and try again.":
      '⚠ No se pudieron cargar los proveedores. Revisa tu conexión e inténtalo de nuevo.', // M
  'Rate limited until {time}': 'Con límite de peticiones hasta {time}', // M
  'Downloads resume around {time}':
      'Las descargas se reanudan hacia las {time}', // M
  'Retrying soon': 'Reintentará en breve', // M
  'Paused until {time}': 'En pausa hasta {time}', // M
  'Last problem: {problem}': 'Último problema: {problem}', // M
  'Last problem: {problem} · {ago}':
      'Último problema: {problem} · {ago}', // M
  '1 account needs to reconnect Last.fm':
      '1 cuenta debe volver a conectar Last.fm', // M
  '{count} accounts need to reconnect Last.fm':
      '{count} cuentas deben volver a conectar Last.fm', // M
  'Working': 'Funciona', // M
  'Slowed down': 'Ralentizado', // M
  'Requires update': 'Requiere actualización', // M
  'Having problems': 'Con problemas', // M
  'Auth error': 'Error de autenticación', // M
  'Suspended': 'Suspendido', // M
  'Rate limited': 'Con límite de peticiones', // M
  'Configured': 'Configurado', // M
  'Pro required': 'Requiere Pro', // M
  'Needs Last.fm Pro': 'Necesita Last.fm Pro', // M
  'No data yet': 'Sin datos aún', // M
  'Token configured: yes': 'Token configurado: sí', // M
  'Token configured: no': 'Token configurado: no', // M
  'Set MELORA_LISTENBRAINZ_TOKEN on the server and restart it':
      'Define MELORA_LISTENBRAINZ_TOKEN en el servidor y reinícialo', // M
  'This can take a few minutes': 'Esto puede tardar unos minutos', // M
  'ListenBrainz Labs is not responding': 'ListenBrainz Labs no responde', // M
  'ListenBrainz rejected the token': 'ListenBrainz rechazó el token', // M
  'Last.fm needs Last.fm Pro': 'Last.fm necesita Last.fm Pro', // M
  'Last.fm needs Last.fm Pro. Since {date} this server\'s Last.fm key gets "Pro Required". Scrobbling and Now Playing keep working; Last.fm recommendations and loved sync are paused, and likes are held until the key has Pro. Use Test to check again.':
      'Last.fm necesita Last.fm Pro. Desde el {date}, la clave de Last.fm de este servidor recibe «Pro Required». El scrobbling y «Escuchando ahora» siguen funcionando; las recomendaciones de Last.fm y la sincronización de «Me gusta» están en pausa, y los «Me gusta» se guardan hasta que la clave tenga Pro. Pulsa Probar para comprobar de nuevo.', // M
  'YouTube changed something': 'YouTube cambió algo', // M
  'YouTube refused the request': 'YouTube rechazó la petición', // M
  'Spotify changed something': 'Spotify cambió algo', // M
  'Connection timed out': 'Se agotó el tiempo de conexión', // M
  'Service unavailable': 'Servicio no disponible', // M
  'Unknown problem': 'Problema desconocido', // M
  'Spotify rate limit': 'Límite de peticiones de Spotify', // M
  'Last.fm rejected the key': 'Last.fm rechazó la clave', // M
  'Last.fm rejected the signature': 'Last.fm rechazó la firma', // M
  'Last.fm suspended this server': 'Last.fm suspendió este servidor', // M
  'Last.fm stopped this server': 'Last.fm detuvo este servidor', // M
  'Too many requests': 'Demasiadas peticiones', // M
  '{seconds} s ago': 'hace {seconds} s', // M
  '1 day ago': 'hace 1 día', // T adaptada (hace 3 días)
  'Testing…': 'Probando…', // M
  '✓ Working': '✓ Funciona', // M
  '✓ Working · {latency} ms': '✓ Funciona · {latency} ms', // M
  '✕ Failed: {reason}': '✕ Falló: {reason}', // M
  '– Not run: {reason}': '– No se ejecutó: {reason}', // M
  "{symbol} Couldn't reach Melora":
      '{symbol} No se pudo conectar con Melora', // M
  "{symbol} Your account can't run tests":
      '{symbol} Tu cuenta no puede hacer pruebas', // M
  'Last checked {ago}': 'Comprobado {ago}', // M
  'tested at most once a minute for the whole server':
      'se prueba como máximo una vez por minuto en todo el servidor', // M
  'Test again in {time}': 'Vuelve a probar en {time}', // M
  'Test again in {seconds} s': 'Vuelve a probar en {seconds} s', // M
  '{name} rate limit': 'Límite de peticiones de {name}', // M
  "{name} didn't answer in time": '{name} no respondió a tiempo', // M
  "{name} couldn't be reached": 'No se pudo conectar con {name}', // M
  '{name} changed its page': '{name} cambió su página', // M
  '{name} sent an unexpected answer':
      '{name} envió una respuesta inesperada', // M
  "{name} isn't configured": '{name} no está configurado', // M
  '{name} is stopped on this server':
      '{name} está detenido en este servidor', // M
  '{name} is paused for this server':
      '{name} está en pausa en este servidor', // M
  'downloads are slowed down': 'las descargas están ralentizadas', // M
  '{name} is not available right now':
      '{name} no está disponible ahora mismo', // M
  'Disabled': 'Desactivado', // M
  'You do not have permission to do that to this user':
      'No tienes permiso para hacer eso con este usuario', // M
  'An instance must always have exactly one active Owner':
      'Una instancia debe tener siempre exactamente un Propietario activo', // M
  'That user no longer exists': 'Ese usuario ya no existe', // M
  'Valid': 'Válida', // M
  'Used': 'Usada', // M
  'Revoked': 'Revocada', // M
  'Expired': 'Caducada', // M
};
