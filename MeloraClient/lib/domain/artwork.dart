/// Modelos de carátula. Dart puro: prohibido importar Flutter en `domain/`.
library;

/// Referencia a una carátula, ya esté cacheada localmente o solo apuntada
/// por URL de origen.
class Artwork {
  const Artwork({
    required this.id,
    this.sourceUrl,
    this.localReference,
    this.hash,
    this.mimeType,
    this.width,
    this.height,
  });

  final String id;
  final String? sourceUrl;
  final String? localReference;
  final String? hash;
  final String? mimeType;
  final int? width;
  final int? height;

  Artwork copyWith({
    String? id,
    String? sourceUrl,
    String? localReference,
    String? hash,
    String? mimeType,
    int? width,
    int? height,
  }) {
    return Artwork(
      id: id ?? this.id,
      sourceUrl: sourceUrl ?? this.sourceUrl,
      localReference: localReference ?? this.localReference,
      hash: hash ?? this.hash,
      mimeType: mimeType ?? this.mimeType,
      width: width ?? this.width,
      height: height ?? this.height,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Artwork &&
        other.id == id &&
        other.sourceUrl == sourceUrl &&
        other.localReference == localReference &&
        other.hash == hash &&
        other.mimeType == mimeType &&
        other.width == width &&
        other.height == height;
  }

  @override
  int get hashCode => Object.hash(
        id,
        sourceUrl,
        localReference,
        hash,
        mimeType,
        width,
        height,
      );

  @override
  String toString() => 'Artwork(id: $id)';
}

/// Reserva visual cuando no hay carátula real: iniciales de un texto y un
/// índice de degradado, ambos deterministas a partir del id de origen.
///
/// El mismo id siempre produce el mismo [gradientIndex]: la UI lo combina
/// con `% gradients.length` de su propia lista de degradados de reserva.
class ArtworkFallback {
  const ArtworkFallback({
    required this.initials,
    required this.gradientIndex,
  });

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
    return (words[0].substring(0, 1) + words[1].substring(0, 1))
        .toUpperCase();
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
