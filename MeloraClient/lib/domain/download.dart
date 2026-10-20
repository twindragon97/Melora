/// Modelos de descarga/adquisición. Dart puro: prohibido importar Flutter
/// en `domain/`.
library;

/// Solicitud de descarga de una única pista.
class DownloadRequest {
  const DownloadRequest({
    required this.id,
    required this.trackId,
    required this.requestedByUserId,
    required this.requestedAt,
    this.bulkId,
  });

  final String id;
  final String trackId;
  final String requestedByUserId;
  final DateTime requestedAt;

  /// Id del lote al que pertenece la solicitud, si lo hay.
  final String? bulkId;

  DownloadRequest copyWith({
    String? id,
    String? trackId,
    String? requestedByUserId,
    DateTime? requestedAt,
    String? bulkId,
  }) {
    return DownloadRequest(
      id: id ?? this.id,
      trackId: trackId ?? this.trackId,
      requestedByUserId: requestedByUserId ?? this.requestedByUserId,
      requestedAt: requestedAt ?? this.requestedAt,
      bulkId: bulkId ?? this.bulkId,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is DownloadRequest &&
        other.id == id &&
        other.trackId == trackId &&
        other.requestedByUserId == requestedByUserId &&
        other.requestedAt == requestedAt &&
        other.bulkId == bulkId;
  }

  @override
  int get hashCode =>
      Object.hash(id, trackId, requestedByUserId, requestedAt, bulkId);

  @override
  String toString() => 'DownloadRequest(id: $id, trackId: $trackId)';
}

/// Confianza de una coincidencia de adquisición. Nunca un porcentaje
/// (`D-33`): siempre uno de estos tres niveles.
enum MatchConfidence { high, medium, low }

/// Un candidato a coincidencia para una pista en `needsPick`.
class MatchCandidate {
  const MatchCandidate({
    required this.id,
    required this.title,
    required this.artist,
    required this.album,
    required this.durationSeconds,
    required this.confidence,
  });

  final String id;
  final String title;
  final String artist;
  final String album;
  final int durationSeconds;
  final MatchConfidence confidence;

  MatchCandidate copyWith({
    String? id,
    String? title,
    String? artist,
    String? album,
    int? durationSeconds,
    MatchConfidence? confidence,
  }) {
    return MatchCandidate(
      id: id ?? this.id,
      title: title ?? this.title,
      artist: artist ?? this.artist,
      album: album ?? this.album,
      durationSeconds: durationSeconds ?? this.durationSeconds,
      confidence: confidence ?? this.confidence,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is MatchCandidate &&
        other.id == id &&
        other.title == title &&
        other.artist == artist &&
        other.album == album &&
        other.durationSeconds == durationSeconds &&
        other.confidence == confidence;
  }

  @override
  int get hashCode =>
      Object.hash(id, title, artist, album, durationSeconds, confidence);

  @override
  String toString() =>
      'MatchCandidate(id: $id, title: $title, confidence: $confidence)';
}
