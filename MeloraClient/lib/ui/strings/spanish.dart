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
};
