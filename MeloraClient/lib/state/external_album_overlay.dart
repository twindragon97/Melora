/// Estado de descarga de las filas del proveedor de un álbum externo mientras
/// hay un "Download all" en marcha (M14 Q2).
///
/// La página del proveedor no se vuelve a pedir (gasta cupo), así que sus filas
/// conservarían el `download_state` de cuando se abrió. Lo que sí sabe el
/// servidor de cada pista del lote es `GET /me/downloads?view=rows`: las filas
/// aún sin materializar traen `external_video_id`, y es por esa clave por la que
/// se casan con las filas del proveedor.
///
/// Una pista que el lote ya materializó sale de esa lista por `external_video_id`
/// (pasa a ir por `track_id`), y hasta que `track-rows/lookup` la sustituya por
/// la fila del catálogo conserva su último estado en vez de volver a "nada".
/// Esas entradas quedan marcadas como no vigentes: se siguen pintando pero ya
/// no cuentan como trabajo vivo, para que nada sondee por una fila que el
/// servidor dejó de mencionar.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import 'session_controller.dart';

typedef ExternalRowOverlay = ({DownloadListRow row, bool isCurrent});

class ExternalAlbumOverlay extends Notifier<Map<String, ExternalRowOverlay>> {
  ExternalAlbumOverlay(this.browseId);

  final String browseId;

  @override
  Map<String, ExternalRowOverlay> build() {
    // Lo visto de un usuario no se enseña a otro.
    ref.watch(sessionControllerProvider.select((SessionState s) => s.user?.id));
    return const <String, ExternalRowOverlay>{};
  }

  /// Algo que el servidor, en su última lectura, sigue haciendo con una fila.
  bool get hasLiveRows => state.values.any(
    (ExternalRowOverlay entry) =>
        entry.isCurrent && _isLive(entry.row.rowState),
  );

  /// Hay una fila que un worker ya hace o está a punto de hacer: sólo entonces
  /// se sondea a 2 s. Una `queued` sin job espera (p. ej. al tope diario) y se
  /// sondea despacio.
  bool get hasRunningRows => state.values.any(
    (ExternalRowOverlay entry) =>
        entry.isCurrent &&
        (entry.row.rowState == DownloadRowState.matching ||
            entry.row.rowState == DownloadRowState.downloading ||
            (entry.row.rowState == DownloadRowState.queued &&
                entry.row.jobId != null)),
  );

  /// Casa [rows] con las filas del proveedor [providerVideoIds]. Lo que no
  /// aparece en [rows] conserva su último estado como no vigente: es el relevo
  /// hasta que `track-rows/lookup` materializa la pista. Quién lo olvida es
  /// [dropLeftovers], no esta función: olvidarlo al acabar el lote, antes de que
  /// la última consulta de filas llegue, hacía parpadear la fila como "no
  /// disponible".
  ///
  /// [isPostEndRead] marca la lectura de filas lanzada después de acabar el
  /// lote: con ella y la consulta de filas posterior al fin ya hechas, lo que
  /// esa lectura no menciona se olvida ([_dropIfReconciled]).
  void absorb(
    List<DownloadListRow> rows,
    Set<String> providerVideoIds, {
    bool isPostEndRead = false,
  }) {
    final Map<String, ExternalRowOverlay> next = <String, ExternalRowOverlay>{
      for (final MapEntry<String, ExternalRowOverlay> entry in state.entries)
        entry.key: (row: entry.value.row, isCurrent: false),
    };
    for (final DownloadListRow row in rows) {
      final String? videoId = row.externalVideoId;
      if (videoId != null && providerVideoIds.contains(videoId)) {
        next[videoId] = (row: row, isCurrent: true);
      }
    }
    state = next;
    if (isPostEndRead) {
      _hasPostEndRead = true;
      _dropIfReconciled();
    }
  }

  /// La consulta de filas del catálogo posterior al fin del lote tuvo éxito.
  void noteLookupAfterBatchEnd() {
    _hasLookupAfterBatchEnd = true;
    _dropIfReconciled();
  }

  /// Hacen falta las dos cosas: sin la consulta, la fila materializada
  /// parpadearía como "no disponible"; sin la lectura de filas posterior, las
  /// entradas que seguían vigentes cuando acabó el lote nunca dejan de serlo.
  bool _hasPostEndRead = false;
  bool _hasLookupAfterBatchEnd = false;

  void _dropIfReconciled() {
    if (_hasPostEndRead && _hasLookupAfterBatchEnd) {
      _hasPostEndRead = false;
      _hasLookupAfterBatchEnd = false;
      dropLeftovers();
    }
  }

  /// Acaba un lote: lo que la reconciliación del anterior hubiera dejado a
  /// medias (la consulta de filas o la lectura de `?view=rows`) ya no vale.
  void resetBatchEndReconcile() {
    _hasPostEndRead = false;
    _hasLookupAfterBatchEnd = false;
  }

  /// Olvida lo que el servidor dejó de mencionar (un lote cancelado, una fila
  /// descartada), para no pintar "En cola" o "Descargando 95 %" hasta cerrar la
  /// página. Las entradas vigentes (otra descarga propia aún viva) no se tocan.
  void dropLeftovers() {
    final bool hasLeftovers = state.values.any(
      (ExternalRowOverlay entry) => !entry.isCurrent,
    );
    if (hasLeftovers) {
      state = <String, ExternalRowOverlay>{
        for (final MapEntry<String, ExternalRowOverlay> entry in state.entries)
          if (entry.value.isCurrent) entry.key: entry.value,
      };
    }
  }

  static bool _isLive(DownloadRowState rowState) =>
      rowState == DownloadRowState.matching ||
      rowState == DownloadRowState.queued ||
      rowState == DownloadRowState.downloading;
}

final externalAlbumOverlayProvider = NotifierProvider.autoDispose
    .family<ExternalAlbumOverlay, Map<String, ExternalRowOverlay>, String>(
      ExternalAlbumOverlay.new,
    );
