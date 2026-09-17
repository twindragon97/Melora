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

  /// Si la solicitud forma parte de un [BulkDownloadRequest], su id.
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

/// Solicitud de descarga de varias pistas a la vez (por ejemplo, "Download
/// all" sobre un álbum o una playlist).
///
/// [orderedTrackIds] fija el orden relativo **visible** en el que este bulk
/// pide las pistas; no es la cola global de descarga del servidor, que
/// puede intercalar otras solicitudes de otros usuarios.
class BulkDownloadRequest {
  const BulkDownloadRequest({
    required this.id,
    required this.sourceListId,
    required this.sourceListTitle,
    required this.orderedTrackIds,
    required this.createdAt,
  });

  final String id;
  final String sourceListId;
  final String sourceListTitle;
  final List<String> orderedTrackIds;
  final DateTime createdAt;

  BulkDownloadRequest copyWith({
    String? id,
    String? sourceListId,
    String? sourceListTitle,
    List<String>? orderedTrackIds,
    DateTime? createdAt,
  }) {
    return BulkDownloadRequest(
      id: id ?? this.id,
      sourceListId: sourceListId ?? this.sourceListId,
      sourceListTitle: sourceListTitle ?? this.sourceListTitle,
      orderedTrackIds: orderedTrackIds ?? this.orderedTrackIds,
      createdAt: createdAt ?? this.createdAt,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is BulkDownloadRequest &&
        other.id == id &&
        other.sourceListId == sourceListId &&
        other.sourceListTitle == sourceListTitle &&
        _listEquals(other.orderedTrackIds, orderedTrackIds) &&
        other.createdAt == createdAt;
  }

  @override
  int get hashCode => Object.hash(
        id,
        sourceListId,
        sourceListTitle,
        Object.hashAll(orderedTrackIds),
        createdAt,
      );

  @override
  String toString() => 'BulkDownloadRequest(id: $id, '
      'sourceListTitle: $sourceListTitle)';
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
  int get hashCode => Object.hash(
        id,
        title,
        artist,
        album,
        durationSeconds,
        confidence,
      );

  @override
  String toString() =>
      'MatchCandidate(id: $id, title: $title, confidence: $confidence)';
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
