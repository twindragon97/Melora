/// Tocar una fila en cola la pasa la primera de su lote (M15 C2, D-227,
/// ADR-0028 §5.1). Sin optimismo: el orden nuevo llega con la respuesta o por
/// el canal; aquí solo se manda la petición y se sube el suelo de versiones.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/download_queue_repository.dart';
import '../../data/api/downloads_responses.dart';
import '../../state/download_sync_store.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';
import 'download_row_support.dart';

/// Una fila de Downloads que se puede rotar. Manda `reprioritizable` del
/// servidor (S8). Sin él (servidor anterior): en cola, con job, y que no es
/// «Paused by you» (ADR §5.1: ahí tocar no hace nada); una fila suelta no se
/// distingue y el servidor responde `409 not_in_bulk` sin aviso.
bool isDownloadRowRotatable(DownloadListRow row) =>
    row.reprioritizable ??
    (row.rowState == DownloadRowState.queued &&
        row.jobId != null &&
        row.queueWait != DownloadQueueWait.pausedByYou);

/// Rota la pista [trackId] dentro del lote [bulkId] de una lista.
Future<void> rotateListItem(
  BuildContext context, {
  required String bulkId,
  required String trackId,
}) => _rotate(
  context,
  key: 'rotate:$bulkId|$trackId',
  call: (DownloadQueueRepository repository, String baseUrl) => repository
      .rotateBulkItem(baseUrl: baseUrl, bulkId: bulkId, trackId: trackId),
);

/// Rota la fila de Downloads por su `job_id`: el servidor elige el lote que
/// gobierna su rango (ADR §5.1 [O]). No hace nada si la fila no es rotable.
Future<void> rotateDownloadRow(BuildContext context, DownloadListRow row) {
  final String? jobId = row.jobId;
  if (jobId == null || !isDownloadRowRotatable(row)) {
    return Future<void>.value();
  }
  return _rotate(
    context,
    key: 'rotate:${downloadRowIdentity(row)}',
    call: (DownloadQueueRepository repository, String baseUrl) =>
        repository.rotateJob(baseUrl: baseUrl, jobId: jobId),
  );
}

Future<void> _rotate(
  BuildContext context, {
  required String key,
  required Future<RotateResult> Function(
    DownloadQueueRepository repository,
    String baseUrl,
  )
  call,
}) async {
  // Nada de `ref` tras un `await`: el widget que tocó puede haberse ido.
  final ProviderContainer container = ProviderScope.containerOf(
    context,
    listen: false,
  );
  final String? baseUrl = container.read(sessionControllerProvider).server?.url;
  final ToastController toast = container.read(
    toastControllerProvider.notifier,
  );
  if (baseUrl == null) {
    toast.show(AppStrings.downloadRequestFailed);
    return;
  }
  final DownloadRowActionsInFlight inFlight = container.read(
    downloadRowActionsInFlightProvider.notifier,
  );
  final int? generation = inFlight.begin(key);
  if (generation == null) {
    return;
  }
  final String? requesterId = container
      .read(sessionControllerProvider)
      .user
      ?.id;
  try {
    final RotateResult result = await call(
      container.read(downloadQueueRepositoryProvider),
      baseUrl,
    );
    if (container.read(sessionControllerProvider).user?.id != requesterId) {
      return;
    }
    switch (result) {
      case RotateSuccess(:final response):
        container
            .read(downloadSyncStoreProvider.notifier)
            .applyActionResponse(version: response.version, rows: true);
      case RotateFailure(:final code):
        // La fila cambió entretanto y el canal la corrige: sin aviso.
        if (code != DownloadQueueErrorCode.notQueued &&
            code != DownloadQueueErrorCode.notInBulk) {
          toast.show(AppStrings.downloadRequestFailed);
        }
    }
  } finally {
    inFlight.end(key, generation);
  }
}
