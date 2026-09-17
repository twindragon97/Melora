/// Modelos de importación de playlists de Spotify (`D-30`, `D-31`). Dart
/// puro: prohibido importar Flutter en `domain/`.
library;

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

  SpotifyImportTrackPreview copyWith({
    String? title,
    String? artistName,
  }) {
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
    required this.ownerName,
    required this.trackCount,
    this.artworkId,
    required this.tracks,
  });

  final String sourceUrl;
  final String playlistName;
  final String ownerName;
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
  String toString() => 'SpotifyImportSummary(found: $found, '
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
