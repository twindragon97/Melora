/// Lo que comparten las pantallas de Descargas de móvil y escritorio al pintar
/// una fila del servidor (M14 C3a): los textos que salen de `display_snapshot`,
/// la fracción de la barra y la apertura de la hoja de elección.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/downloads_responses.dart';
import '../../domain/track.dart';
import '../../state/server_downloads_controller.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/artwork_image.dart';
import '../../ui/strings/app_strings.dart';
import 'needs_pick_screen.dart';

/// El estado visual de la fila (color y etiqueta) a partir de `row_state`.
Availability availabilityOfRow(DownloadListRow row) => switch (row.rowState) {
  DownloadRowState.downloading => Availability.downloading,
  DownloadRowState.matching => Availability.matching,
  DownloadRowState.queued => Availability.queued,
  DownloadRowState.needsPick => Availability.needsPick,
  DownloadRowState.failed => Availability.failed,
};

String downloadRowTitle(DownloadListRow row) {
  final String title = row.displaySnapshot?.title ?? '';
  return title.isEmpty ? AppStrings.downloadsUnknownTrack : title;
}

/// Portada de una fila: la del `display_snapshot` si el servidor la manda; sin
/// ella, las iniciales de siempre. No se recurre al id de la pista.
Widget downloadRowCover(
  DownloadListRow row, {
  required double size,
  required BorderRadius radius,
  required double initialsFontSize,
  required CoverGloss gloss,
  bool dimmed = false,
}) {
  final String? artworkId = row.displaySnapshot?.artwork?.artworkId;
  if (artworkId == null) {
    return ArtworkImage(
      fallbackText: downloadRowTitle(row),
      size: size,
      radius: radius,
      initialsFontSize: initialsFontSize,
      gloss: gloss,
      dimmed: dimmed,
    );
  }
  return ArtworkImage.server(
    artworkId: artworkId,
    fallbackText: downloadRowTitle(row),
    size: size,
    radius: radius,
    initialsFontSize: initialsFontSize,
    gloss: gloss,
    dimmed: dimmed,
  );
}

/// Artistas unidos; con duración, `artistas · m:ss`. Vacío si no hay nada.
String downloadRowSubtitle(DownloadListRow row) {
  final DownloadDisplaySnapshot? snapshot = row.displaySnapshot;
  if (snapshot == null) {
    return '';
  }
  final int? durationMs = snapshot.durationMs;
  return <String>[
    if (snapshot.artists.isNotEmpty) snapshot.artists.join(', '),
    if (durationMs != null)
      AppStrings.trackDurationLabel(Duration(milliseconds: durationMs)),
  ].join(' · ');
}

/// Fracción 0-1 de la barra de una fila, o `null` si no hay progreso medible
/// (D-225) y toca la barra indeterminada animada. Comparte criterio con las
/// filas de listas vía [measurableDownloadFraction].
///
/// El servidor manda `percent` de 0 a 100 (`routes/downloads.py::_percent`).
double? determinateProgress(DownloadListRow row) {
  if (row.rowState != DownloadRowState.downloading || isPausedByYou(row)) {
    return null;
  }
  return downloadProgressOfRow(row).determinateFraction;
}

/// D-233: una fila pausada por el usuario no enseña barra, porcentaje ni
/// posición, aunque el almacén guarde progreso de ella.
bool isPausedByYou(DownloadListRow row) =>
    row.queueWait == DownloadQueueWait.pausedByYou;

/// `#n` de una fila en cola: la posición del servidor, 1-based, o `null`.
String? downloadRowQueuePositionLabel(DownloadListRow row) {
  final int? position = row.queuePosition;
  if (position == null ||
      isPausedByYou(row) ||
      row.rowState != DownloadRowState.queued) {
    return null;
  }
  return '#$position';
}

/// Línea de espera de la fila, o `null` si el servidor no dijo por qué.
String? downloadRowWaitLabel(DownloadListRow row) {
  final DownloadQueueWait? wait = row.queueWait;
  return wait == null ? null : AppStrings.downloadQueueWaitLabel(wait);
}

/// El [DownloadProgress] de dominio (percent en 0-1) de una fila del servidor,
/// con la fase y el estado que necesita el criterio de la barra.
DownloadProgress downloadProgressOfRow(DownloadListRow row) {
  final double? percent = row.percent;
  return DownloadProgress(
    percent: percent == null ? null : percent / 100,
    downloadedBytes: row.bytesDone,
    totalBytes: row.bytesTotal,
    bytesPerSecond: row.speedBps,
    etaSeconds: row.etaS,
    phase: row.phase,
    state: row.state,
  );
}

/// Identidad de una fila para sus acciones en vuelo: el job, o pista+variante
/// si todavía no tiene job.
String downloadRowIdentity(DownloadListRow row) =>
    row.jobId ??
    (row.trackId == null ? row.key : '${row.trackId}|${row.variantKey}');

/// Acciones de fila en vuelo (Try again, Cancel, abrir la hoja de elección).
/// Un segundo toque sobre la misma fila mientras la primera no ha terminado no
/// hace nada, y el control se pinta deshabilitado.
class DownloadRowActionsInFlight extends Notifier<Set<String>> {
  /// Cambia con cada usuario: un `end` de una petición anterior no puede
  /// liberar la clave idéntica que el usuario nuevo tiene en vuelo.
  int _generation = 0;

  @override
  Set<String> build() {
    // Las claves en vuelo son del usuario que pulsó: con otro usuario la fila
    // no puede quedar deshabilitada por una petición ajena.
    ref.watch(sessionControllerProvider.select((s) => s.user?.id));
    _generation++;
    return const <String>{};
  }

  /// La generación a pasar a [end], o `null` si ya había una igual en vuelo.
  int? begin(String key) {
    if (state.contains(key)) {
      return null;
    }
    state = <String>{...state, key};
    return _generation;
  }

  void end(String key, int generation) {
    if (generation != _generation) {
      return;
    }
    state = <String>{...state}..remove(key);
  }
}

final NotifierProvider<DownloadRowActionsInFlight, Set<String>>
downloadRowActionsInFlightProvider =
    NotifierProvider<DownloadRowActionsInFlight, Set<String>>(
      DownloadRowActionsInFlight.new,
    );

/// Si la fila tiene Try again / Cancel en vuelo.
bool watchDownloadRowBusy(WidgetRef ref, DownloadListRow row) {
  final String key = downloadRowIdentity(row);
  return ref.watch(
    downloadRowActionsInFlightProvider.select(
      (Set<String> inFlight) => inFlight.contains(key),
    ),
  );
}

/// Lanza Try again / Cancel de [row]: sin segunda petición mientras la primera
/// está en vuelo y con toast si el servidor no la acepta (antes fallaba en
/// silencio). Si la sesión cambió mientras tanto, la respuesta ya no es de este
/// usuario y no se avisa.
Future<void> runDownloadRowAction(
  BuildContext context,
  WidgetRef ref,
  DownloadListRow row,
  Future<bool> Function(ServerDownloadsController controller) action,
) async {
  final DownloadRowActionsInFlight inFlight = ref.read(
    downloadRowActionsInFlightProvider.notifier,
  );
  final ToastController toast = ref.read(toastControllerProvider.notifier);
  final ServerDownloadsController controller = ref.read(
    serverDownloadsProvider.notifier,
  );
  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  final String key = downloadRowIdentity(row);
  final int? generation = inFlight.begin(key);
  if (generation == null) {
    return;
  }
  try {
    final bool succeeded = await action(controller);
    if (!succeeded &&
        context.mounted &&
        ref.read(sessionControllerProvider).user?.id == requesterId) {
      toast.show(AppStrings.downloadRequestFailed);
    }
  } finally {
    inFlight.end(key, generation);
  }
}

/// Abre la hoja de elección de la fila y, al cerrarse, vuelve a leer la lista:
/// elegir cambia el estado de la fila en el servidor. Un segundo toque (la fila
/// y la píldora comparten destino) mientras la hoja está abierta no abre otra.
Future<void> openDownloadRowPick(
  BuildContext context,
  WidgetRef ref,
  DownloadListRow row,
) async {
  final String? resolutionId = row.resolutionId;
  if (resolutionId == null) {
    return;
  }
  final DownloadRowActionsInFlight inFlight = ref.read(
    downloadRowActionsInFlightProvider.notifier,
  );
  final ServerDownloadsController controller = ref.read(
    serverDownloadsProvider.notifier,
  );
  final String? requesterId = ref.read(sessionControllerProvider).user?.id;
  final String key = 'pick:${downloadRowIdentity(row)}';
  final int? generation = inFlight.begin(key);
  if (generation == null) {
    return;
  }
  try {
    await showNeedsPickSheetForResolution(
      context,
      ref,
      resolutionId: resolutionId,
      trackId: row.trackId,
      variantKey: row.variantKey,
      // Una fila con `resolution_id` nunca trae `job_id` (download_rows.py), así
      // que `jobId` no sirve de discriminador. El pick de importación se indexa
      // por ("resolution", id) y no tiene pista (`_LIST_OWN_IMPORT_PICKS_SQL`):
      // nada que descargar, lo resuelve el servidor. M12 y los ítems de lote
      // M15 traen `track_id` y `variant_key`.
      requestDownloadOnChoice: row.trackId != null && row.variantKey != null,
    );
    if (!context.mounted ||
        ref.read(sessionControllerProvider).user?.id != requesterId) {
      return;
    }
    await controller.refresh();
  } finally {
    inFlight.end(key, generation);
  }
}
