/// Lo que comparten las pantallas de Descargas de móvil y escritorio al pintar
/// una fila del servidor (M14 C3a): los textos que salen de `display_snapshot`,
/// la fracción de la barra y la apertura de la hoja de elección.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/downloads_responses.dart';
import '../../domain/track.dart';
import '../../state/server_downloads_controller.dart';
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

/// El servidor manda `percent` de 0 a 100 (`routes/downloads.py::_percent`);
/// sin `bytes_total` no hay porcentaje y la barra queda vacía.
double downloadRowFraction(DownloadListRow row) =>
    ((row.percent ?? 0) / 100).clamp(0.0, 1.0);

/// Abre la hoja de elección de la fila y, al cerrarse, vuelve a leer la lista:
/// elegir cambia el estado de la fila en el servidor.
Future<void> openDownloadRowPick(
  BuildContext context,
  WidgetRef ref,
  DownloadListRow row,
) async {
  final String? resolutionId = row.resolutionId;
  if (resolutionId == null) {
    return;
  }
  await showNeedsPickSheetForResolution(
    context,
    ref,
    resolutionId: resolutionId,
    trackId: row.trackId,
    variantKey: row.variantKey,
  );
  if (!context.mounted) {
    return;
  }
  await ref.read(serverDownloadsProvider.notifier).refresh();
}
