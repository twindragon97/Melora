/// Modelos de la integración con Last.fm. Dart puro: prohibido importar
/// Flutter en `domain/`.
library;

/// Estado del vínculo de la cuenta con Last.fm.
enum LastFmLinkState { notLinked, linking, linked, error }

/// Si hay datos suficientes de escucha para personalizar recomendaciones
/// (`D-49`: "warming up" cuando aún no hay historial suficiente).
enum PersonalizationReadiness { insufficient, warming, ready }

/// Estado completo de la integración con Last.fm para el usuario actual.
class LastFmStatus {
  const LastFmStatus({
    required this.linkState,
    this.username,
    required this.readiness,
    this.errorMessage,
    this.attributionText,
  });

  final LastFmLinkState linkState;
  final String? username;
  final PersonalizationReadiness readiness;
  final String? errorMessage;

  /// Texto de atribución obligatorio de Last.fm (`D-50`), mostrado junto a
  /// cualquier dato derivado de su API.
  final String? attributionText;

  LastFmStatus copyWith({
    LastFmLinkState? linkState,
    String? username,
    PersonalizationReadiness? readiness,
    String? errorMessage,
    String? attributionText,
  }) {
    return LastFmStatus(
      linkState: linkState ?? this.linkState,
      username: username ?? this.username,
      readiness: readiness ?? this.readiness,
      errorMessage: errorMessage ?? this.errorMessage,
      attributionText: attributionText ?? this.attributionText,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is LastFmStatus &&
        other.linkState == linkState &&
        other.username == username &&
        other.readiness == readiness &&
        other.errorMessage == errorMessage &&
        other.attributionText == attributionText;
  }

  @override
  int get hashCode => Object.hash(
        linkState,
        username,
        readiness,
        errorMessage,
        attributionText,
      );

  @override
  String toString() => 'LastFmStatus(linkState: $linkState, '
      'readiness: $readiness)';
}

/// Un scrobble reciente, para la sección `Recently scrobbled`.
class Scrobble {
  const Scrobble({
    required this.trackTitle,
    required this.artistName,
    this.artworkId,
    required this.scrobbledAt,
  });

  final String trackTitle;
  final String artistName;
  final String? artworkId;
  final DateTime scrobbledAt;

  Scrobble copyWith({
    String? trackTitle,
    String? artistName,
    String? artworkId,
    DateTime? scrobbledAt,
  }) {
    return Scrobble(
      trackTitle: trackTitle ?? this.trackTitle,
      artistName: artistName ?? this.artistName,
      artworkId: artworkId ?? this.artworkId,
      scrobbledAt: scrobbledAt ?? this.scrobbledAt,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Scrobble &&
        other.trackTitle == trackTitle &&
        other.artistName == artistName &&
        other.artworkId == artworkId &&
        other.scrobbledAt == scrobbledAt;
  }

  @override
  int get hashCode =>
      Object.hash(trackTitle, artistName, artworkId, scrobbledAt);

  @override
  String toString() => 'Scrobble(trackTitle: $trackTitle, '
      'artistName: $artistName)';
}
