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
  /// Año de publicación, o `null` cuando la fuente no lo da.
  ///
  /// Anulable a propósito: el catálogo real admite un álbum sin
  /// `release_date`, y un `0` de relleno se pinta en pantalla como si
  /// fuera un año (D-32: lo que no se sabe no se inventa). Quien lo
  /// muestre omite el segmento; quien ordene por año pone los
  /// desconocidos al final.
  final int? year;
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

/// Etiqueta del año para una tarjeta o una fila, vacía si no se conoce.
///
/// Vive junto al modelo y no en cada pantalla porque las tres que muestran el
/// año de un álbum tienen que coincidir: si una escribe `'-'` y otra deja el
/// hueco, el mismo álbum se ve distinto según por dónde se llegue, que es
/// exactamente lo que M6 intenta no hacer.
String albumYearLabel(Album album) {
  final int? year = album.year;
  return year == null ? '' : '$year';
}

/// Orden descendente por año con los desconocidos **al final**.
///
/// El criterio importa: un álbum sin fecha no es "el más antiguo". Ponerlo al
/// final es lo mismo que hace `NULLS LAST` en la consulta del servidor
/// (`catalog/queries.py`), así que las dos listas ordenan igual.
int compareAlbumsByYearDesc(Album a, Album b) {
  final int? yearA = a.year;
  final int? yearB = b.year;
  if (yearA == null && yearB == null) {
    return a.title.compareTo(b.title);
  }
  if (yearA == null) {
    return 1;
  }
  if (yearB == null) {
    return -1;
  }
  return yearB.compareTo(yearA);
}
