/// Modelo de artista. Dart puro: prohibido importar Flutter en `domain/`.
library;

class Artist {
  const Artist({
    required this.id,
    required this.name,
    required this.artworkId,
    required this.isFollowedByUser,
    required this.albumIds,
    required this.topTrackIds,
    required this.similarArtistIds,
    this.monthlyListeners,
  });

  final String id;
  final String name;
  final String artworkId;

  /// Seguido por la biblioteca **del usuario actual** (`D-12`).
  final bool isFollowedByUser;

  final List<String> albumIds;
  final List<String> topTrackIds;
  final List<String> similarArtistIds;

  /// Puede no existir (el catálogo mock no siempre la conoce): si es
  /// `null`, la UI simplemente no muestra la cifra, no inventa un valor.
  final int? monthlyListeners;

  Artist copyWith({
    String? id,
    String? name,
    String? artworkId,
    bool? isFollowedByUser,
    List<String>? albumIds,
    List<String>? topTrackIds,
    List<String>? similarArtistIds,
    int? monthlyListeners,
  }) {
    return Artist(
      id: id ?? this.id,
      name: name ?? this.name,
      artworkId: artworkId ?? this.artworkId,
      isFollowedByUser: isFollowedByUser ?? this.isFollowedByUser,
      albumIds: albumIds ?? this.albumIds,
      topTrackIds: topTrackIds ?? this.topTrackIds,
      similarArtistIds: similarArtistIds ?? this.similarArtistIds,
      monthlyListeners: monthlyListeners ?? this.monthlyListeners,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Artist &&
        other.id == id &&
        other.name == name &&
        other.artworkId == artworkId &&
        other.isFollowedByUser == isFollowedByUser &&
        _listEquals(other.albumIds, albumIds) &&
        _listEquals(other.topTrackIds, topTrackIds) &&
        _listEquals(other.similarArtistIds, similarArtistIds) &&
        other.monthlyListeners == monthlyListeners;
  }

  @override
  int get hashCode => Object.hash(
        id,
        name,
        artworkId,
        isFollowedByUser,
        Object.hashAll(albumIds),
        Object.hashAll(topTrackIds),
        Object.hashAll(similarArtistIds),
        monthlyListeners,
      );

  @override
  String toString() => 'Artist(id: $id, name: $name)';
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
