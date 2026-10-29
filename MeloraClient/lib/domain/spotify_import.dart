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

/// Fase del flujo de importación desde una URL de Spotify.
enum SpotifyImportPhase {
  idle,
  fetching,
  preview,
  importing,
  done,
  providerUnavailable,
}

/// Una pista tal y como la reporta Spotify en la vista previa, antes de
/// cruzarla con el catálogo de Melora. No es un [Track] del dominio: eso
/// solo existe una vez que la pista se resuelve contra el catálogo.
class SpotifyImportTrackPreview {
  const SpotifyImportTrackPreview({
    required this.title,
    required this.artistName,
  });

  final String title;
  final String artistName;

  SpotifyImportTrackPreview copyWith({String? title, String? artistName}) {
    return SpotifyImportTrackPreview(
      title: title ?? this.title,
      artistName: artistName ?? this.artistName,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is SpotifyImportTrackPreview &&
        other.title == title &&
        other.artistName == artistName;
  }

  @override
  int get hashCode => Object.hash(title, artistName);

  @override
  String toString() =>
      'SpotifyImportTrackPreview(title: $title, artistName: $artistName)';
}

/// Vista previa de una playlist de Spotify antes de importarla.
class SpotifyImportPreview {
  const SpotifyImportPreview({
    required this.sourceUrl,
    required this.playlistName,
    this.ownerName,
    required this.trackCount,
    this.artworkId,
    required this.tracks,
  });

  final String sourceUrl;
  final String playlistName;

  /// Spotify no siempre lo da (D-53).
  final String? ownerName;
  final int trackCount;
  final String? artworkId;
  final List<SpotifyImportTrackPreview> tracks;

  SpotifyImportPreview copyWith({
    String? sourceUrl,
    String? playlistName,
    String? ownerName,
    int? trackCount,
    String? artworkId,
    List<SpotifyImportTrackPreview>? tracks,
  }) {
    return SpotifyImportPreview(
      sourceUrl: sourceUrl ?? this.sourceUrl,
      playlistName: playlistName ?? this.playlistName,
      ownerName: ownerName ?? this.ownerName,
      trackCount: trackCount ?? this.trackCount,
      artworkId: artworkId ?? this.artworkId,
      tracks: tracks ?? this.tracks,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is SpotifyImportPreview &&
        other.sourceUrl == sourceUrl &&
        other.playlistName == playlistName &&
        other.ownerName == ownerName &&
        other.trackCount == trackCount &&
        other.artworkId == artworkId &&
        _listEquals(other.tracks, tracks);
  }

  @override
  int get hashCode => Object.hash(
    sourceUrl,
    playlistName,
    ownerName,
    trackCount,
    artworkId,
    Object.hashAll(tracks),
  );

  @override
  String toString() =>
      'SpotifyImportPreview(playlistName: $playlistName, '
      'trackCount: $trackCount)';
}

/// Resumen final de una importación (`D-30`).
class SpotifyImportSummary {
  const SpotifyImportSummary({
    required this.found,
    required this.downloaded,
    required this.alreadyPresent,
    required this.pending,
    required this.needsPick,
    required this.failed,
  });

  final int found;
  final int downloaded;
  final int alreadyPresent;
  final int pending;
  final int needsPick;
  final int failed;

  SpotifyImportSummary copyWith({
    int? found,
    int? downloaded,
    int? alreadyPresent,
    int? pending,
    int? needsPick,
    int? failed,
  }) {
    return SpotifyImportSummary(
      found: found ?? this.found,
      downloaded: downloaded ?? this.downloaded,
      alreadyPresent: alreadyPresent ?? this.alreadyPresent,
      pending: pending ?? this.pending,
      needsPick: needsPick ?? this.needsPick,
      failed: failed ?? this.failed,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is SpotifyImportSummary &&
        other.found == found &&
        other.downloaded == downloaded &&
        other.alreadyPresent == alreadyPresent &&
        other.pending == pending &&
        other.needsPick == needsPick &&
        other.failed == failed;
  }

  @override
  int get hashCode => Object.hash(
    found,
    downloaded,
    alreadyPresent,
    pending,
    needsPick,
    failed,
  );

  @override
  String toString() =>
      'SpotifyImportSummary(found: $found, '
      'downloaded: $downloaded, failed: $failed)';
}

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
