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

/// Fases (`JobPhase`) y estado en las que el avance no es medible aunque haya
/// bytes: sondeo, posproceso, ingesta y validación.
const Set<String> _unmeasurablePhases = <String>{
  'probing',
  'postprocessing',
  'ingesting',
  'validating',
};

/// Fracción 0-1 de la barra de una fila, o `null` si no hay progreso medible
/// (D-225) y toca la barra indeterminada animada. Es el único criterio de las
/// pantallas de Descargas.
///
/// El servidor manda `percent` de 0 a 100 (`routes/downloads.py::_percent`); si
/// falta, se usa `bytesDone / bytesTotal` cuando `bytesTotal > 0`.
double? determinateProgress(DownloadListRow row) {
  if (row.rowState != DownloadRowState.downloading ||
      row.state == 'validating' ||
      _unmeasurablePhases.contains(row.phase)) {
    return null;
  }
  final double? percent = row.percent;
  if (percent != null && percent.isFinite) {
    return (percent / 100).clamp(0.0, 1.0);
  }
  final int? bytesTotal = row.bytesTotal;
  final int? bytesDone = row.bytesDone;
  if (bytesTotal != null && bytesTotal > 0 && bytesDone != null) {
    return (bytesDone / bytesTotal).clamp(0.0, 1.0);
  }
  return null;
}

/// Identidad de una fila para sus acciones en vuelo: el job, o pista+variante
/// si todavía no tiene job.
String downloadRowIdentity(DownloadListRow row) =>
    row.jobId ?? '${row.trackId}|${row.variantKey}';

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
