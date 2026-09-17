/// Modelo de álbum. Dart puro: prohibido importar Flutter en `domain/`.
library;

/// Tipo de publicación de un álbum.
enum AlbumKind { album, single, ep }

class Album {
  const Album({
    required this.id,
    required this.title,
    required this.artistId,
    required this.artistName,
    required this.year,
    required this.artworkId,
    required this.trackIds,
    required this.isSavedByUser,
    required this.kind,
  });

  final String id;
  final String title;
  final String artistId;
  final String artistName;
  final int year;
  final String artworkId;
  final List<String> trackIds;

  /// Guardado en la biblioteca **del usuario actual** (`D-18`), no un dato
  /// del catálogo compartido.
  final bool isSavedByUser;

  final AlbumKind kind;

  Album copyWith({
    String? id,
    String? title,
    String? artistId,
    String? artistName,
    int? year,
    String? artworkId,
    List<String>? trackIds,
    bool? isSavedByUser,
    AlbumKind? kind,
  }) {
    return Album(
      id: id ?? this.id,
      title: title ?? this.title,
      artistId: artistId ?? this.artistId,
      artistName: artistName ?? this.artistName,
      year: year ?? this.year,
      artworkId: artworkId ?? this.artworkId,
      trackIds: trackIds ?? this.trackIds,
      isSavedByUser: isSavedByUser ?? this.isSavedByUser,
      kind: kind ?? this.kind,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Album &&
        other.id == id &&
        other.title == title &&
        other.artistId == artistId &&
        other.artistName == artistName &&
        other.year == year &&
        other.artworkId == artworkId &&
        _listEquals(other.trackIds, trackIds) &&
        other.isSavedByUser == isSavedByUser &&
        other.kind == kind;
  }

  @override
  int get hashCode => Object.hash(
        id,
        title,
        artistId,
        artistName,
        year,
        artworkId,
        Object.hashAll(trackIds),
        isSavedByUser,
        kind,
      );

  @override
  String toString() => 'Album(id: $id, title: $title)';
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
