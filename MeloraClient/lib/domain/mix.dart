/// Modelo de mix. Dart puro: prohibido importar Flutter en `domain/`.
library;

/// Estrategia con la que el servidor genera un mix.
enum MixStrategy { daily, discovery, deepCuts, artist, genre, radio }

/// Un mix generado por el sistema. Siempre de solo lectura: se puede
/// guardar como playlist propia (`D-13`), pero no editar in situ.
class Mix {
  const Mix({
    required this.id,
    required this.name,
    required this.description,
    required this.strategy,
    required this.trackIds,
    required this.generatedAt,
    this.isReadOnly = true,
  });

  final String id;
  final String name;
  final String description;
  final MixStrategy strategy;
  final List<String> trackIds;
  final DateTime generatedAt;
  final bool isReadOnly;

  Mix copyWith({
    String? id,
    String? name,
    String? description,
    MixStrategy? strategy,
    List<String>? trackIds,
    DateTime? generatedAt,
    bool? isReadOnly,
  }) {
    return Mix(
      id: id ?? this.id,
      name: name ?? this.name,
      description: description ?? this.description,
      strategy: strategy ?? this.strategy,
      trackIds: trackIds ?? this.trackIds,
      generatedAt: generatedAt ?? this.generatedAt,
      isReadOnly: isReadOnly ?? this.isReadOnly,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Mix &&
        other.id == id &&
        other.name == name &&
        other.description == description &&
        other.strategy == strategy &&
        _listEquals(other.trackIds, trackIds) &&
        other.generatedAt == generatedAt &&
        other.isReadOnly == isReadOnly;
  }

  @override
  int get hashCode => Object.hash(
        id,
        name,
        description,
        strategy,
        Object.hashAll(trackIds),
        generatedAt,
        isReadOnly,
      );

  @override
  String toString() => 'Mix(id: $id, name: $name, strategy: $strategy)';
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
