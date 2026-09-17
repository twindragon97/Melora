/// Tipos de biblioteca privada y de navegación que no encajan en `Track`,
/// `Album`, `Artist` ni `Playlist` pero que sí son modelo de dominio: los
/// consumen `state/` y `features/`, así que no pueden vivir en `mock/`.
///
/// Dart puro: este fichero no importa Flutter.
library;

/// Qué clase de elemento de biblioteca referencia una entrada.
///
/// "Recently added" no son solo pistas: `D-18` define la biblioteca privada
/// como playlists, álbumes guardados, artistas seguidos y likes, y la rejilla
/// "Recently added" del móvil enseña tarjetas de álbum.
enum LibraryItemKind { track, album, artist, playlist }

/// Referencia a un elemento de la biblioteca privada del usuario.
class LibraryItemRef {
  const LibraryItemRef({required this.kind, required this.id});

  final LibraryItemKind kind;
  final String id;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is LibraryItemRef && other.kind == kind && other.id == id;

  @override
  int get hashCode => Object.hash(kind, id);

  @override
  String toString() => 'LibraryItemRef(${kind.name}: $id)';
}

/// Una categoría de la rejilla "Browse" de la pantalla de búsqueda.
///
/// No es un `Album`, ni un `Artist`, ni una `Playlist`: `D-13` deja claro que
/// los tiles de Browse representan géneros o categorías y son **independientes**
/// de los mixes personalizados.
class BrowseTile {
  const BrowseTile({required this.id, required this.title, this.artworkId});

  final String id;
  final String title;
  final String? artworkId;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is BrowseTile &&
          other.id == id &&
          other.title == title &&
          other.artworkId == artworkId;

  @override
  int get hashCode => Object.hash(id, title, artworkId);

  @override
  String toString() => 'BrowseTile($id)';
}

/// Una escucha del historial privado del usuario.
class HistoryEntry {
  const HistoryEntry({required this.trackId, required this.playedAt});

  final String trackId;
  final DateTime playedAt;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is HistoryEntry &&
          other.trackId == trackId &&
          other.playedAt == playedAt;

  @override
  int get hashCode => Object.hash(trackId, playedAt);

  @override
  String toString() => 'HistoryEntry($trackId @ $playedAt)';
}

/// Un elemento añadido hace poco a la biblioteca **privada** del usuario.
///
/// `D-47`: `addedAt` es cuándo lo añadió **ese usuario a su biblioteca**, no
/// cuándo el audio entró en la pool global. Melora no tiene ninguna sección
/// que muestre lo último descargado por todos los usuarios de la instancia.
class RecentlyAddedEntry {
  const RecentlyAddedEntry({required this.item, required this.addedAt});

  final LibraryItemRef item;
  final DateTime addedAt;

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      other is RecentlyAddedEntry &&
          other.item == item &&
          other.addedAt == addedAt;

  @override
  int get hashCode => Object.hash(item, addedAt);

  @override
  String toString() => 'RecentlyAddedEntry($item @ $addedAt)';
}
