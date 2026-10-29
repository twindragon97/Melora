/// Modelos de importación de playlists de Spotify (`D-30`, `D-31`). Dart
/// puro: prohibido importar Flutter en `domain/`.
library;

/// Qué se importa desde un enlace de Spotify (spec M20 §1.1).
enum SpotifyLinkKind { playlist, album, track }

/// Tipo e id extraídos de un enlace de Spotify válido.
class SpotifyLink {
  const SpotifyLink({required this.kind, required this.id});

  final SpotifyLinkKind kind;
  final String id;

  @override
  bool operator ==(Object other) =>
      other is SpotifyLink && other.kind == kind && other.id == id;

  @override
  int get hashCode => Object.hash(kind, id);

  @override
  String toString() => 'SpotifyLink(kind: $kind, id: $id)';
}

/// Longitud máxima de la entrada (spec M20 §1.1); más largo no es un enlace.
const int _maxSpotifyLinkLength = 512;

/// Web: host exacto `open.spotify.com`, esquema `https` o ninguno, prefijo
/// opcional `intl-xx/`, y query o fragmento ignorados. El id son 22
/// caracteres alfanuméricos.
final RegExp _webLinkPattern = RegExp(
  r'^(?:https:\/\/)?open\.spotify\.com\/(?:intl-[A-Za-z-]{2,5}\/)?'
  r'(playlist|album|track)\/([0-9A-Za-z]{22})(?:[?#].*)?$',
);
final RegExp _uriLinkPattern = RegExp(
  r'^spotify:(playlist|album|track):([0-9A-Za-z]{22})$',
);

/// Interpreta [value] como enlace de Spotify de playlist, álbum o canción
/// (`D-30`), en formato web o URI `spotify:<tipo>:<id>`. `null` si no lo es
/// (incluidos `artist`, `show`, `episode`, otros hosts y enlaces acortados).
///
/// Vive en `domain/` porque es la misma regla para todo el que la necesite:
/// la búsqueda, que abre la importación al detectar un enlace pegado, y el
/// propio flujo, que no debe aceptar cualquier cadena. El servidor aplica la
/// misma regla y es quien manda; aquí sólo se detecta.
SpotifyLink? parseSpotifyLink(String value) {
  final String trimmed = value.trim();
  if (trimmed.length > _maxSpotifyLinkLength) {
    return null;
  }
  final RegExpMatch? match =
      _webLinkPattern.firstMatch(trimmed) ??
      _uriLinkPattern.firstMatch(trimmed);
  if (match == null) {
    return null;
  }
  return SpotifyLink(
    kind: SpotifyLinkKind.values.byName(match.group(1)!),
    id: match.group(2)!,
  );
}

bool isSpotifyLink(String value) => parseSpotifyLink(value) != null;

/// Fase de la pantalla de importación de una playlist (spec M20 §4.2).
enum SpotifyImportPhase {
  /// Formulario para pegar el enlace.
  idle,

  /// Leyendo la vista previa.
  fetching,

  /// Vista previa lista; el usuario decide.
  preview,

  /// `POST` en vuelo: el botón ya dice «Starting…».
  starting,

  /// El servidor lee de Spotify y resuelve las canciones.
  importing,

  /// Importación terminada (con o sin canciones por elegir).
  done,

  /// La vista previa o la importación fallaron; se ofrece «Try again».
  failed,

  /// Enlace de canción: el servidor la busca en YouTube Music (spec §1.7).
  findingTrack,

  /// La canción se encontró: la pantalla enseña su fila con sus acciones.
  trackFound,

  /// Confianza dudosa: hay que elegir versión en la hoja de «Needs your pick».
  pickTrack,

  /// Enlace de álbum: el servidor lo busca en YouTube Music (spec §1.6).
  findingAlbum,

  /// Confianza dudosa: el usuario elige entre las candidatas.
  chooseAlbum,

  /// El álbum quedó guardado; la pantalla abre su página.
  albumSaved,
}
