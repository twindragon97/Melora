/// Estado de un lote de descargas y el `active_bulk` que las listas traen
/// (M14, `m14-download-all.md` §4). Aparte del repositorio porque lo leen
/// los parsers de las cuatro listas, que no deben depender de él.
library;

import '../../domain/bulk.dart';

// Los analizadores de las listas importan este fichero; reexportar mantiene
// sus puntos de llamada sin cambios.
export '../../domain/bulk.dart' show ActiveBulk, BulkState;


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
