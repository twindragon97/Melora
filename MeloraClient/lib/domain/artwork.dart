/// Modelos de carátula. Dart puro: prohibido importar Flutter en `domain/`.
library;

/// Carátula de la maqueta: solo lo que las pantallas de prueba necesitan para
/// dibujar la portada mientras no haya imagen. Las carátulas del servidor
/// viajan en `ServerArtwork` (`server_artwork.dart`).
class Artwork {
  const Artwork({
    required this.id,
    this.placeholderGradient,
    this.placeholderInitials,
  });

  final String id;

  /// Cómo dibujar la portada mientras no haya imagen: la clave del degradado
  /// del artista o álbum y sus dos iniciales. El prototipo dibuja así todas
  /// las portadas, y M0 lo reproduce tal cual por decisión del owner
  /// (2026-09-21). Con la imagen real del servidor (`D-41`), estos dos campos
  /// son solo el respaldo.
  final String? placeholderGradient;
  final String? placeholderInitials;

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Artwork &&
        other.id == id &&
        other.placeholderGradient == placeholderGradient &&
        other.placeholderInitials == placeholderInitials;
  }

  @override
  int get hashCode => Object.hash(id, placeholderGradient, placeholderInitials);

  @override
  String toString() => 'Artwork(id: $id)';
}

/// Reserva visual cuando no hay carátula real: iniciales de un texto y un
/// índice de degradado, ambos deterministas a partir del id de origen.
///
/// El mismo id siempre produce el mismo [gradientIndex]: la UI lo combina
/// con `% gradients.length` de su propia lista de degradados de reserva.
class ArtworkFallback {
  const ArtworkFallback({required this.initials, required this.gradientIndex});

  /// Iniciales derivadas del texto de origen (título, nombre...): como
  /// máximo 2 caracteres, siempre en mayúsculas.
  final String initials;

  final int gradientIndex;

  /// Deriva un [ArtworkFallback] a partir de un [sourceId] (para el
  /// degradado, estable y determinista) y un [text] legible (para las
  /// iniciales).
  factory ArtworkFallback.derive({
    required String sourceId,
    required String text,
  }) {
    return ArtworkFallback(
      initials: _initialsFrom(text),
      gradientIndex: _deterministicIndexFrom(sourceId),
    );
  }

  static String _initialsFrom(String text) {
    final List<String> words = text
        .trim()
        .split(RegExp(r'\s+'))
        .where((String word) => word.isNotEmpty)
        .toList();

    if (words.isEmpty) {
      return '';
    }
    if (words.length == 1) {
      final String word = words.first;
      final String initials = word.length >= 2 ? word.substring(0, 2) : word;
      return initials.toUpperCase();
    }
    return (words[0].substring(0, 1) + words[1].substring(0, 1)).toUpperCase();
  }

  /// Hash propio (no `String.hashCode`) para que el resultado no dependa de
  /// la implementación interna del runtime de Dart y siga siendo el mismo
  /// id → mismo índice en cualquier plataforma o versión.
  static int _deterministicIndexFrom(String sourceId) {
    int hash = 0;
    for (final int codeUnit in sourceId.codeUnits) {
      hash = (hash * 31 + codeUnit) & 0x7fffffff;
    }
    return hash;
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ArtworkFallback &&
        other.initials == initials &&
        other.gradientIndex == gradientIndex;
  }

  @override
  int get hashCode => Object.hash(initials, gradientIndex);

  @override
  String toString() =>
      'ArtworkFallback(initials: $initials, gradientIndex: $gradientIndex)';
}
