// Filas del almacén de descargas y los dos gestos del canal que las pruebas de
// lista necesitan (M19 C8a-3b): la foto que le da autoridad y un
// `downloads.changed`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/state/download_sync_store.dart';

DownloadListRow downloadStoreRow(TrackListItem item, DownloadRowState state) =>
    DownloadListRow(
      jobId: 'job-${item.track.id}',
      trackId: item.track.id,
      variantKey: item.track.variantKey,
      state: state.name,
      rowState: state,
      phase: null,
      bytesDone: null,
      bytesTotal: null,
      percent: null,
      speedBps: null,
      etaS: null,
      failureReason: null,
      failureClass: null,
      resolutionId: null,
      externalVideoId: null,
      displaySnapshot: null,
    );

/// `downloads.snapshot` del canal: da autoridad al almacén sobre las listas.
void channelSnapshot(ProviderContainer container, List<DownloadListRow> rows) {
  container
      .read(downloadSyncStoreProvider.notifier)
      .applySnapshot(
        version: 1,
        rows: rows,
        summary: const DownloadRowsSummary(),
        isFromChannel: true,
      );
}

/// `downloads.changed` del canal: [upserts] son las filas que cambian y
/// [availableItems] las pistas que salen de la lista ya descargadas (el
/// servidor no tiene fila `available`: llega como `removed`).
void channelChanged(
  ProviderContainer container, {
  required int version,
  List<DownloadListRow> upserts = const <DownloadListRow>[],
  List<TrackListItem> availableItems = const <TrackListItem>[],
}) {
  container
      .read(downloadSyncStoreProvider.notifier)
      .applyChanged(
        version: version,
        upserts: upserts,
        removed: <RemovedDownloadRow>[
          for (final TrackListItem item in availableItems)
            RemovedDownloadRow(
              trackId: item.track.id,
              variantKey: item.track.variantKey,
              externalVideoId: null,
              rowState: 'available',
            ),
        ],
        bulks: const <Map<String, Object?>>[],
        summary: null,
      );
}
