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
  'High': 'Alta', // M
  'Medium': 'Media', // M
  'Low': 'Baja', // M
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
  'Cancelled': 'Cancelada', // M (en la línea de «Falló»)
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
};
