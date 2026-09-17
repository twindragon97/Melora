/// Modelo de playlist. Dart puro: prohibido importar Flutter en `domain/`.
library;

/// Origen de una playlist.
enum PlaylistOrigin { user, importedFromSpotify }

/// Datos de una playlist importada desde un proveedor externo (`D-30`).
class ImportOrigin {
  const ImportOrigin({
    required this.sourceUrl,
    this.lastSyncedAt,
  });

  final String sourceUrl;
  final DateTime? lastSyncedAt;

  ImportOrigin copyWith({
    String? sourceUrl,
    DateTime? lastSyncedAt,
  }) {
    return ImportOrigin(
      sourceUrl: sourceUrl ?? this.sourceUrl,
      lastSyncedAt: lastSyncedAt ?? this.lastSyncedAt,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ImportOrigin &&
        other.sourceUrl == sourceUrl &&
        other.lastSyncedAt == lastSyncedAt;
  }

  @override
  int get hashCode => Object.hash(sourceUrl, lastSyncedAt);

  @override
  String toString() => 'ImportOrigin(sourceUrl: $sourceUrl)';
}

class Playlist {
  const Playlist({
    required this.id,
    required this.name,
    required this.description,
    required this.ownerId,
    required this.trackIds,
    required this.createdAt,
    required this.updatedAt,
    required this.origin,
    this.customArtworkId,
    this.importOrigin,
  });

  final String id;
  final String name;
  final String description;
  final String ownerId;
  final List<String> trackIds;
  final DateTime createdAt;
  final DateTime updatedAt;
  final PlaylistOrigin origin;
  final String? customArtworkId;
  final ImportOrigin? importOrigin;

  Playlist copyWith({
    String? id,
    String? name,
    String? description,
    String? ownerId,
    List<String>? trackIds,
    DateTime? createdAt,
    DateTime? updatedAt,
    PlaylistOrigin? origin,
    String? customArtworkId,
    ImportOrigin? importOrigin,
  }) {
    return Playlist(
      id: id ?? this.id,
      name: name ?? this.name,
      description: description ?? this.description,
      ownerId: ownerId ?? this.ownerId,
      trackIds: trackIds ?? this.trackIds,
      createdAt: createdAt ?? this.createdAt,
      updatedAt: updatedAt ?? this.updatedAt,
      origin: origin ?? this.origin,
      customArtworkId: customArtworkId ?? this.customArtworkId,
      importOrigin: importOrigin ?? this.importOrigin,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Playlist &&
        other.id == id &&
        other.name == name &&
        other.description == description &&
        other.ownerId == ownerId &&
        _listEquals(other.trackIds, trackIds) &&
        other.createdAt == createdAt &&
        other.updatedAt == updatedAt &&
        other.origin == origin &&
        other.customArtworkId == customArtworkId &&
        other.importOrigin == importOrigin;
  }

  @override
  int get hashCode => Object.hash(
        id,
        name,
        description,
        ownerId,
        Object.hashAll(trackIds),
        createdAt,
        updatedAt,
        origin,
        customArtworkId,
        importOrigin,
      );

  @override
  String toString() => 'Playlist(id: $id, name: $name, origin: $origin)';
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
