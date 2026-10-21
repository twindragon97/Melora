/// Superposición del estado de descarga del almacén sobre las filas de las
/// listas (M19 C5, `docs/specifications/m19-realtime.md` §3, «Consumidores»).
///
/// Mapea, no recalcula: el estado de una fila es el `row_state` del almacén
/// tal cual, y el progreso sale del criterio único [downloadProgressOfRow].
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/downloads_responses.dart';
import '../../data/api/realtime_channel.dart'
    show
        RealtimeConnectionState,
        RealtimeDisplaced,
        RealtimeStopped,
        RealtimeUnavailable;
import '../../domain/history_entry.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart' show Permission;
import '../../state/download_sync_store.dart';
import '../../state/realtime_channel_controller.dart';
import '../../state/server_catalog_controller.dart' show servedActionsFor;
import '../../state/session_controller.dart';
import 'download_row_support.dart';

/// Disponibilidad que el servidor da a una fila que salió de la lista de
/// descargas (`removed[].row_state`), o `null` si no se reconoce: entonces la
/// fila de la lista se queda como venía.
Availability? _availabilityOfDepartedState(String rowState) =>
    switch (rowState) {
      'available' => Availability.available,
      'matching' => Availability.matching,
      'queued' => Availability.queued,
      'downloading' => Availability.downloading,
      'needs_pick' => Availability.needsPick,
      'failed' => Availability.failed,
      'not_available' => Availability.notAvailable,
      _ => null,
    };

/// [item] con el estado y el progreso que el almacén ([rows] y [departed]) da
/// a su pista. Sin entrada en ninguno, la fila queda intacta.
TrackListItem overlayDownloadState(
  TrackListItem item, {
  required Map<String, DownloadListRow> rows,
  required Map<String, String> departed,
  required Set<Permission> permissions,
  Map<String, String> externalKeys = const <String, String>{},
}) {
  final String key = downloadStoreKeyOf(item);
  final String? identifiedKey = item.track.isExternal
      ? externalKeys[item.track.id]
      : null;
  final DownloadListRow? row =
      (identifiedKey == null ? null : rows[identifiedKey]) ?? rows[key];
  if (row != null) {
    return _withState(
      item,
      availabilityOfRow(row),
      row.rowState == DownloadRowState.downloading
          ? downloadProgressOfRow(row)
          : null,
      permissions,
    );
  }
  // La identidad nueva manda sobre un `removed` viejo de `external|<vid>`.
  final String? departedState =
      (identifiedKey == null ? null : departed[identifiedKey]) ?? departed[key];
  final Availability? departedAvailability = departedState == null
      ? null
      : _availabilityOfDepartedState(departedState);
  if (departedAvailability == null) {
    return item;
  }
  return _withState(item, departedAvailability, null, permissions);
}

/// Clave con la que el servidor fusiona la fila de [item] (`merge_download_rows`):
/// una fila externa (el `Track.id` es el `video_id`, sin pista de catálogo) va
/// por `external|<video_id>`; el resto, por `track|<id>|<variante>`.
///
/// Una fila externa que el servidor ya identificó como pista local se busca
/// además por el índice `video_id -> clave` del almacén (`externalKeys`),
/// porque el servidor manda `external_video_id` también junto a `track_id`.
String downloadStoreKeyOf(TrackListItem item) => item.track.isExternal
    ? downloadRowKey(
        trackId: null,
        variantKey: null,
        externalVideoId: item.track.id,
      )
    : downloadRowKey(
        trackId: item.track.id,
        variantKey: item.track.variantKey,
        externalVideoId: null,
      );

/// `copyWith` no puede borrar el progreso, y al salir de `downloading` la
/// barra debe desaparecer.
///
/// Las acciones dependen de la disponibilidad, así que al cambiarla se
/// recalculan: en una local con el mismo filtro que la escritura optimista
/// ([servedActionsFor]); en una externa, Download sólo si puede pedirse de
/// nuevo (no disponible o fallida) y el usuario tiene `downloads.request`.
TrackListItem _withState(
  TrackListItem item,
  Availability availability,
  DownloadProgress? progress,
  Set<Permission> permissions,
) {
  if (item.availability == availability && item.downloadProgress == progress) {
    return item;
  }
  final TrackListItem shown = TrackListItem(
    track: item.track,
    artwork: item.artwork,
    availability: availability,
    downloadProgress: progress,
    playbackState: item.playbackState,
    duration: item.duration,
    availableActions: item.availableActions,
    userState: item.userState,
    acquisitionJob: item.acquisitionJob,
  );
  if (item.availability == availability) {
    return shown;
  }
  return shown.copyWith(
    availableActions: item.track.isExternal
        ? _externalActionsFor(availability, permissions)
        : servedActionsFor(shown, permissions),
  );
}

List<TrackAction> _externalActionsFor(
  Availability availability,
  Set<Permission> permissions,
) {
  final bool canRequestAgain =
      availability == Availability.notAvailable ||
      availability == Availability.failed;
  return canRequestAgain && permissions.contains(Permission.downloadsRequest)
      ? const <TrackAction>[TrackAction.download]
      : const <TrackAction>[];
}

/// El almacén sólo manda sobre lo que trae la página mientras el canal no esté
/// parado, no disponible ni desplazado, y con la foto del canal recibida desde
/// el último `hello` (M19 §3, «Modelo de `departed`», regla d). `Connecting` y
/// `Retrying` la mantienen: retirarla en cada reconexión devolvía a la lista el
/// «Matching» de su superposición propia. Entre el `hello` y la foto el almacén
/// es el de la conexión anterior y no manda (R10-M4). Observa un booleano: los
/// cambios de estado del canal que no lo mueven no reconstruyen.
bool _storeHasAuthority(WidgetRef ref) {
  final bool isChannelLost = ref.watch(
    realtimeChannelControllerProvider.select(
      (RealtimeConnectionState s) =>
          s is RealtimeStopped ||
          s is RealtimeUnavailable ||
          s is RealtimeDisplaced,
    ),
  );
  final bool hasCurrentSnapshot = ref.watch(
    downloadSyncStoreProvider.select(
      (DownloadSyncState s) =>
          s.hasRowsSnapshot && !s.isAwaitingChannelSnapshot,
    ),
  );
  return !isChannelLost && hasCurrentSnapshot;
}

/// [items] con el almacén superpuesto, observándolo con `select` de las dos
/// facetas que importan: resumen, lotes y suelos no reconstruyen la lista.
List<TrackListItem> watchDownloadOverlay(
  WidgetRef ref,
  List<TrackListItem> items,
) {
  if (!_storeHasAuthority(ref)) {
    return items;
  }
  final Map<String, DownloadListRow> rows = ref.watch(
    downloadSyncStoreProvider.select((DownloadSyncState s) => s.rows),
  );
  final Map<String, String> departed = ref.watch(
    downloadSyncStoreProvider.select((DownloadSyncState s) => s.departed),
  );
  final Map<String, String> externalKeys = ref.watch(
    downloadSyncStoreProvider.select((DownloadSyncState s) => s.externalKeys),
  );
  if (rows.isEmpty && departed.isEmpty) {
    return items;
  }
  final Set<Permission> permissions = ref.watch(
    sessionControllerProvider.select((SessionState s) => s.permissions),
  );
  return <TrackListItem>[
    for (final TrackListItem item in items)
      overlayDownloadState(
        item,
        rows: rows,
        departed: departed,
        permissions: permissions,
        externalKeys: externalKeys,
      ),
  ];
}

/// [item] (una sola fila) con el almacén superpuesto, observando sólo las
/// entradas de su clave (la suya y, si es externa y ya se identificó, la que
/// el índice le da): el progreso de otras filas no la reconstruye.
TrackListItem watchRowDownloadOverlay(WidgetRef ref, TrackListItem item) {
  if (!_storeHasAuthority(ref)) {
    return item;
  }
  final String key = downloadStoreKeyOf(item);
  final String? identifiedKey = item.track.isExternal
      ? ref.watch(
          downloadSyncStoreProvider.select(
            (DownloadSyncState s) => s.externalKeys[item.track.id],
          ),
        )
      : null;
  final DownloadListRow? row = ref.watch(
    downloadSyncStoreProvider.select(
      (DownloadSyncState s) =>
          (identifiedKey == null ? null : s.rows[identifiedKey]) ?? s.rows[key],
    ),
  );
  final String? departedState = ref.watch(
    downloadSyncStoreProvider.select(
      (DownloadSyncState s) =>
          (identifiedKey == null ? null : s.departed[identifiedKey]) ??
          s.departed[key],
    ),
  );
  if (row == null && departedState == null) {
    return item;
  }
  final Set<Permission> permissions = ref.watch(
    sessionControllerProvider.select((SessionState s) => s.permissions),
  );
  // El `select` ya resolvió qué entrada vale; se pasa bajo una clave que
  // `overlayDownloadState` encuentra sin necesitar el índice completo.
  final String effectiveKey = identifiedKey ?? key;
  return overlayDownloadState(
    item,
    rows: <String, DownloadListRow>{key: ?row},
    departed: <String, String>{effectiveKey: ?departedState},
    permissions: permissions,
    externalKeys: <String, String>{item.track.id: ?identifiedKey},
  );
}

/// [entries] del historial con el almacén superpuesto sobre la fila de cada
/// una; el resto de la entrada (escucha, instante, contexto) no cambia.
List<HistoryEntry> watchHistoryDownloadOverlay(
  WidgetRef ref,
  List<HistoryEntry> entries,
) {
  final List<TrackListItem> items = watchDownloadOverlay(ref, <TrackListItem>[
    for (final HistoryEntry entry in entries) entry.item,
  ]);
  return <HistoryEntry>[
    for (final (int index, HistoryEntry entry) in entries.indexed)
      identical(items[index], entry.item)
          ? entry
          : HistoryEntry(
              listenId: entry.listenId,
              playedAt: entry.playedAt,
              item: items[index],
              contextKind: entry.contextKind,
              contextId: entry.contextId,
            ),
  ];
}
