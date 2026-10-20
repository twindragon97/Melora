/// Estado de un lote de descargas y el `active_bulk` que las listas traen
/// (M14, `m14-download-all.md` §4). Aparte del repositorio porque lo leen
/// los parsers de las cuatro listas, que no deben depender de él.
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

/// Lee `active_bulk` de un cuerpo de lista. Acepta la clave en la raíz o
/// dentro de `track_list`: el §4 la nombra junto a ambos y no fija cuál.
ActiveBulk? activeBulkFromListBody(Map<String, dynamic> body) {
  final ActiveBulk? atRoot = ActiveBulk.tryParse(body['active_bulk']);
  if (atRoot != null) {
    return atRoot;
  }
  final Object? descriptor = body['track_list'];
  return descriptor is Map<String, dynamic>
      ? ActiveBulk.tryParse(descriptor['active_bulk'])
      : null;
}

/// `track_list.supports_bulk_download` de un cuerpo de lista: solo un `true`
/// explícito enseña "Download all" (como en las playlists).
bool supportsBulkDownloadFromListBody(Map<String, dynamic> body) {
  final Object? descriptor = body['track_list'];
  return descriptor is Map<String, dynamic> &&
      descriptor['supports_bulk_download'] == true;
}
