/// Tipos puros de un lote de descargas (M14, `m14-download-all.md` §4): estado,
/// `active_bulk` y origen. Viven en `domain/` porque `TrackList` los lleva y
/// el dominio no puede depender de `data/` (HTTP) ni de `state/`.
library;

/// Estado derivado de un lote (§4, ADR-0005 §16.10).
enum BulkState {
  inProgress('in_progress'),
  completed('completed'),
  completedWithErrors('completed_with_errors'),
  waitingForChoices('waiting_for_choices'),
  partiallyCompleted('partially_completed'),
  cancelled('cancelled');

  const BulkState(this.wire);

  final String wire;

  /// Un estado desconocido se lee como `in_progress`: la lectura conservadora
  /// ("hay trabajo en marcha") que mantiene el sondeo y el botón de cancelar,
  /// en vez de dar por terminado un lote que quizá no lo está.
  static BulkState fromWire(Object? value) {
    for (final BulkState state in values) {
      if (state.wire == value) {
        return state;
      }
    }
    return inProgress;
  }

  /// `true` mientras el lote puede cambiar y tiene sentido cancelarlo.
  bool get isActive => this == inProgress || this == waitingForChoices;
}

/// `active_bulk: {id, state}` de las listas (§4): decide entre "Download all"
/// y "Cancel download".
class ActiveBulk {
  const ActiveBulk({required this.id, required this.state});

  final String id;
  final BulkState state;

  /// `null` si falta, no es objeto o no trae `id`: una lista sin lote activo
  /// y una lista con un `active_bulk` ilegible se pintan igual (sin cancelar).
  static ActiveBulk? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? id = raw['id'];
    if (id is! String || id.isEmpty) {
      return null;
    }
    return ActiveBulk(id: id, state: BulkState.fromWire(raw['state']));
  }
}

/// Tipo de lista que se descarga entera (§4).
enum BulkSourceKind {
  playlist('playlist'),
  album('album'),

  /// Canciones que te gustan; el id es el literal `liked`.
  liked('liked'),

  /// Álbum del proveedor; el id es el `browseId` de YouTube Music.
  externalAlbum('external_album'),

  /// Un mix generado para el usuario (M23b); el id es el del mix.
  mix('mix'),

  /// Un `kind` que este cliente no conoce. Solo se lee, nunca se envía.
  unknown('');

  const BulkSourceKind(this.wire);

  final String wire;

  static BulkSourceKind fromWire(Object? value) {
    for (final BulkSourceKind kind in values) {
      if (kind != unknown && kind.wire == value) {
        return kind;
      }
    }
    return unknown;
  }
}

/// Origen de un lote: `{kind, id}`.
class BulkSource {
  const BulkSource({required this.kind, required this.id});

  /// La fuente de "Canciones que te gustan": `id` es el literal `liked`.
  const BulkSource.liked() : kind = BulkSourceKind.liked, id = 'liked';

  factory BulkSource.fromJson(Map<String, dynamic> json) {
    final Object? id = json['id'];
    return BulkSource(
      kind: BulkSourceKind.fromWire(json['kind']),
      id: id is String ? id : '',
    );
  }

  final BulkSourceKind kind;
  final String id;

  Map<String, Object?> toJson() => <String, Object?>{
    'kind': kind.wire,
    'id': id,
  };
}
