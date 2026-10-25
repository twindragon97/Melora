/// Tocar una fila en cola la pasa la primera de su lote (M15 C2, D-227,
/// ADR-0028 §5.1). Se manda la petición y se sube el suelo de versiones. Al
/// instante se resalta la fila y, en Downloads, se pone la capa optimista de
/// `rotation_optimism.dart` (U3a/U3b); el orden real llega con la respuesta o
/// por el canal y la capa se va.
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
import '../../state/rotation_optimism.dart';
import '../../state/session_controller.dart';
import '../../state/toast_controller.dart';
import '../../ui/strings/app_strings.dart';
import 'download_row_support.dart';

/// Una fila de Downloads que se puede rotar: la que el servidor anuncia con
/// `reprioritizable` (S8) y sobre la que de verdad se puede actuar, con `job_id`
/// o con `bulk_id` y `track_id` (fila diferida, ADR §5.1) o `bulk_id` y
/// `external_video_id` (diferida en «Matching…» aun sin pista, D-243). Sin el
/// anuncio (servidor anterior a M15) no es tocable: daria 404 o 405.
bool isDownloadRowRotatable(DownloadListRow row) =>
    (row.reprioritizable ?? false) &&
    (row.jobId != null ||
        (row.bulkId != null &&
            (row.trackId != null || row.externalVideoId != null)));

/// La rotacion por lote de una fila diferida: por su pista si ya esta en el
/// catalogo y, si no, por el video del proveedor (el servidor admite uno solo).
_RotateCall _bulkCallOfRow(DownloadListRow row) {
  final String? trackId = row.trackId;
  return (DownloadQueueRepository repository, String baseUrl) =>
      repository.rotateBulkItem(
        baseUrl: baseUrl,
        bulkId: row.bulkId!,
        trackId: trackId,
        externalVideoId: trackId == null ? row.externalVideoId : null,
      );
}

/// Rota la pista [trackId] dentro del lote [bulkId] de una lista.
Future<void> rotateListItem(
  BuildContext context, {
  required String bulkId,
  required String trackId,
}) => _rotate(
  context,
  key: 'rotate:$bulkId|$trackId',
  call: _bulkCall(bulkId, trackId),
  highlightKey: trackId,
);

_RotateCall _bulkCall(String bulkId, String trackId) =>
    (DownloadQueueRepository repository, String baseUrl) => repository
        .rotateBulkItem(baseUrl: baseUrl, bulkId: bulkId, trackId: trackId);

/// Rota la pista [trackId] de una lista usando su fila del almacén (W1): por
/// `job_id` o, si es diferida, por su lote. Así rota aunque la lista no tenga
/// el lote activo o se abriera antes de «Download all». Resalta la fila de la
/// lista y avisa «Downloads next», pero no mueve filas de Downloads.
Future<void> rotateListItemByStoreRow(
  BuildContext context, {
  required DownloadListRow row,
  required String trackId,
}) {
  if (!isDownloadRowRotatable(row)) {
    return Future<void>.value();
  }
  final String? jobId = row.jobId;
  return _rotate(
    context,
    key: 'rotate:${downloadRowIdentity(row)}',
    call: jobId != null
        ? (DownloadQueueRepository repository, String baseUrl) =>
              repository.rotateJob(baseUrl: baseUrl, jobId: jobId)
        : _bulkCallOfRow(row),
    highlightKey: trackId,
  );
}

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
      highlightKey: row.key,
      optimisticRowKey: row.key,
    );
  }
  // Diferida: sin job, la rota el lote que la contiene (ADR §5.1).
  return _rotate(
    context,
    key: 'rotate:${row.bulkId}|${row.trackId ?? row.externalVideoId}',
    call: _bulkCallOfRow(row),
    highlightKey: row.key,
    optimisticRowKey: row.key,
  );
}

typedef _RotateCall =
    Future<RotateResult> Function(
      DownloadQueueRepository repository,
      String baseUrl,
    );

/// Con [highlightKey] resalta esa fila al instante y avisa «Downloads next»
/// (D-240): en una lista es la pista; en Downloads, la clave de la fila.
/// Con [optimisticRowKey] (solo Downloads) ademas la mueve ya a su sitio nuevo
/// con la capa de `rotation_optimism.dart`; si el servidor rechaza, vuelve.
Future<void> _rotate(
  BuildContext context, {
  required String key,
  required _RotateCall call,
  String? highlightKey,
  String? optimisticRowKey,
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
  final RotationHighlightController? highlight = highlightKey == null
      ? null
      : container.read(rotationHighlightProvider.notifier);
  final RotationOptimismController? optimism = optimisticRowKey == null
      ? null
      : container.read(rotationOptimismProvider.notifier);
  void notify(String message) {
    toast.show(message);
    // R10: se anuncia sin mover el foco.
    unawaited(SemanticsService.sendAnnouncement(view, message, textDirection));
  }

  // R1: la fila se resalta ya; la respuesta solo confirma o lo quita (R3).
  if (highlightKey != null) {
    highlight!.mark(highlightKey);
  }
  final int? optimismToken = optimisticRowKey == null
      ? null
      : optimism!.begin(optimisticRowKey);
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
        if (optimismToken != null) {
          optimism!.settle(optimismToken);
        }
        if (highlightKey != null) {
          notify(AppStrings.downloadsNext);
        }
      case RotateFailure(:final code):
        // R3: la fila vuelve y se dice. En un 409 la cola cambió entretanto.
        final String message =
            code == DownloadQueueErrorCode.notQueued ||
                code == DownloadQueueErrorCode.notInBulk
            ? AppStrings.downloadQueueChanged
            : AppStrings.downloadRequestFailed;
        if (highlightKey != null) {
          notify(message);
        } else {
          toast.show(message);
        }
    }
  } finally {
    if (!succeeded) {
      if (optimismToken != null) {
        optimism!.clear(optimismToken);
      }
      if (highlightKey != null) {
        highlight!.clear(highlightKey);
      }
    }
    inFlight.end(key, generation);
  }
}
