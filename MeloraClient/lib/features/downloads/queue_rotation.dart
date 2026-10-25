/// Tocar una fila en cola la pasa la primera de su lote (M15 C2, D-227,
/// ADR-0028 §5.1). Sin optimismo: el orden nuevo llega con la respuesta o por
/// el canal; aquí solo se manda la petición y se sube el suelo de versiones.
library;

import 'dart:async';
import 'dart:ui' show FlutterView;

import 'package:flutter/semantics.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/download_queue_repository.dart';
import '../../data/api/downloads_responses.dart';
import '../../state/download_sync_store.dart';
import '../../state/rotation_highlight.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';
import 'download_row_support.dart';

/// Una fila de Downloads que se puede rotar: la que el servidor anuncia con
/// `reprioritizable` (S8) y sobre la que de verdad se puede actuar, con `job_id`
/// o con `bulk_id` y `track_id` (fila diferida, ADR §5.1). Sin el anuncio
/// (servidor anterior a M15) no es tocable: daria 404 o 405.
bool isDownloadRowRotatable(DownloadListRow row) =>
    (row.reprioritizable ?? false) &&
    (row.jobId != null || (row.bulkId != null && row.trackId != null));

/// Rota la pista [trackId] dentro del lote [bulkId] de una lista.
Future<void> rotateListItem(
  BuildContext context, {
  required String bulkId,
  required String trackId,
}) => _rotate(
  context,
  key: 'rotate:$bulkId|$trackId',
  call: _bulkCall(bulkId, trackId),
  listTrackId: trackId,
);

_RotateCall _bulkCall(String bulkId, String trackId) =>
    (DownloadQueueRepository repository, String baseUrl) => repository
        .rotateBulkItem(baseUrl: baseUrl, bulkId: bulkId, trackId: trackId);

/// Rota la fila de Downloads por su `job_id` (el servidor elige el lote que
/// gobierna su rango, ADR §5.1 [O]) o, si es diferida, por su lote.
/// No hace nada si la fila no es rotable.
Future<void> rotateDownloadRow(BuildContext context, DownloadListRow row) {
  if (!isDownloadRowRotatable(row)) {
    return Future<void>.value();
  }
  final String? jobId = row.jobId;
  if (jobId != null) {
    return _rotate(
      context,
      key: 'rotate:${downloadRowIdentity(row)}',
      call: (DownloadQueueRepository repository, String baseUrl) =>
          repository.rotateJob(baseUrl: baseUrl, jobId: jobId),
    );
  }
  // Diferida: sin job, la rota el lote que la contiene (ADR §5.1).
  // El feedback de Downloads es de U3b: aqui no se resalta ninguna fila.
  return _rotate(
    context,
    key: 'rotate:${row.bulkId}|${row.trackId}',
    call: _bulkCall(row.bulkId!, row.trackId!),
  );
}

typedef _RotateCall =
    Future<RotateResult> Function(
      DownloadQueueRepository repository,
      String baseUrl,
    );

/// Con [listTrackId] es una rotacion desde una lista (album, playlist,
/// artista; D-240): resalta esa fila al instante y avisa «Downloads next».
Future<void> _rotate(
  BuildContext context, {
  required String key,
  required _RotateCall call,
  String? listTrackId,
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
  // Antes del `await`: el contexto puede no estar montado cuando conteste.
  final FlutterView view = View.of(context);
  final TextDirection textDirection = Directionality.of(context);
  final RotationHighlightController? highlight = listTrackId == null
      ? null
      : container.read(rotationHighlightProvider.notifier);
  void notify(String message) {
    toast.show(message);
    // R10: se anuncia sin mover el foco.
    unawaited(SemanticsService.sendAnnouncement(view, message, textDirection));
  }

  // R1: la fila se resalta ya; la respuesta solo confirma o lo quita (R3).
  if (listTrackId != null) {
    highlight!.mark(listTrackId);
  }
  var succeeded = false;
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
        succeeded = true;
        container
            .read(downloadSyncStoreProvider.notifier)
            .applyActionResponse(
              version: response.version,
              rows: true,
              touchesBulks: true,
            );
        if (listTrackId != null) {
          notify(AppStrings.downloadsNext);
        }
      case RotateFailure(:final code):
        // La fila cambió entretanto y el canal la corrige: sin aviso.
        if (code != DownloadQueueErrorCode.notQueued &&
            code != DownloadQueueErrorCode.notInBulk) {
          if (listTrackId != null) {
            notify(AppStrings.downloadRequestFailed);
          } else {
            toast.show(AppStrings.downloadRequestFailed);
          }
        }
    }
  } finally {
    if (!succeeded && listTrackId != null) {
      highlight!.clear(listTrackId);
    }
    inFlight.end(key, generation);
  }
}
