/// Superposición del estado de descarga del almacén sobre las filas de las
/// listas (M19 C5, `docs/specifications/m19-realtime.md` §3, «Consumidores»).
///
/// Mapea, no recalcula: el estado de una fila es el `row_state` del almacén
/// tal cual, y el progreso sale del criterio único [downloadProgressOfRow].
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/downloads_responses.dart';
import '../../domain/history_entry.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart' show Permission;
import '../../state/download_sync_store.dart';
import '../../state/server_catalog_controller.dart' show servedActionsFor;
import '../../state/server_downloads_controller.dart'
    show ServerDownloadsState, serverDownloadsProvider;
import '../../state/session_controller.dart';
import 'download_row_support.dart';
import 'queue_rotation.dart' show isDownloadRowRotatable;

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

bool _isTerminal(Availability availability) =>
    availability == Availability.available ||
    availability == Availability.notAvailable ||
    availability == Availability.failed;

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
    final TrackListItem shown = _withState(
      item,
      availabilityOfRow(row),
      row.rowState == DownloadRowState.downloading
          ? downloadProgressOfRow(row)
          : null,
      permissions,
    );
    final TrackListItem withRetry = item.track.isExternal
        ? _withRetryWhenFailed(shown, permissions)
        : shown;
    return _withRotationFromStore(withRetry, row, permissions);
  }
  // La identidad nueva manda sobre un `removed` viejo de `external|<vid>`.
  final String? departedState =
      (identifiedKey == null ? null : departed[identifiedKey]) ?? departed[key];
  final Availability? departedAvailability = departedState == null
      ? null
      : _availabilityOfDepartedState(departedState);
  // Regla f (M19 §3): `departed` sólo corrige una página que trae la fila en
  // curso. Con un estado terminal la lectura de la página es posterior a la
  // salida (otro usuario pudo descargarla entre medias) y manda la página.
  if (departedAvailability == null || _isTerminal(item.availability)) {
    return item;
  }
  return _withState(item, departedAvailability, null, permissions);
}

/// `true` si la fila del almacén se puede rotar y el usuario puede hacerlo
/// (W1): el almacén, no la página con la que se abrió la lista, decide si la
/// pista ofrece «Move up in queue».
bool _canRotateStoreRow(DownloadListRow row, Set<Permission> permissions) =>
    isDownloadRowRotatable(row) &&
    permissions.contains(Permission.downloadsManageOwn);

/// [shown] con `reprioritise` puesta o quitada según la fila del almacén: una
/// lista abierta antes de «Download all» no la traía, y una fila que el
/// almacén no da por rotable («Paused by you», suelta) no debe ofrecerla.
TrackListItem _withRotationFromStore(
  TrackListItem shown,
  DownloadListRow row,
  Set<Permission> permissions,
) {
  final bool offers = shown.availableActions.contains(TrackAction.reprioritise);
  final bool shouldOffer =
      (shown.availability == Availability.queued ||
          shown.availability == Availability.matching) &&
      _canRotateStoreRow(row, permissions);
  if (offers == shouldOffer) {
    return shown;
  }
  return shown.copyWith(
    availableActions: shouldOffer
        ? <TrackAction>[...shown.availableActions, TrackAction.reprioritise]
        : <TrackAction>[
            for (final TrackAction action in shown.availableActions)
              if (action != TrackAction.reprioritise) action,
          ],
  );
}

/// La fila del almacén que rota la pista de [item], o `null` si el almacén no
/// la conoce o no es rotable por este usuario. Misma resolución de clave que
/// [overlayDownloadState]. Lee sin observar: se llama al actuar, no al pintar.
DownloadListRow? rotatableStoreRowOf(WidgetRef ref, TrackListItem item) {
  final DownloadSyncState store = ref.read(downloadSyncStoreProvider);
  final String? identifiedKey = item.track.isExternal
      ? store.externalKeys[item.track.id]
      : null;
  final DownloadListRow? row =
      (identifiedKey == null ? null : store.rows[identifiedKey]) ??
      store.rows[downloadStoreKeyOf(item)];
  if (row == null) {
    return null;
  }
  final Set<Permission> permissions = ref
      .read(sessionControllerProvider)
      .permissions;
  return _canRotateStoreRow(row, permissions) ? row : null;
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
    isUpstreamUnavailable: item.isUpstreamUnavailable,
  );
  if (item.availability == availability) {
    return shown;
  }
  final List<TrackAction> recalculated = item.track.isExternal
      ? _externalActionsFor(availability, permissions)
      : servedActionsFor(shown, permissions);
  // Una fila retirada del proveedor no se puede volver a pedir (D-258).
  return shown.copyWith(
    availableActions: item.isUpstreamUnavailable
        ? <TrackAction>[
            for (final TrackAction action in recalculated)
              if (action != TrackAction.download &&
                  action != TrackAction.retryDownload)
                action,
          ]
        : recalculated,
  );
}

List<TrackAction> _externalActionsFor(
  Availability availability,
  Set<Permission> permissions,
) {
  if (!permissions.contains(Permission.downloadsRequest)) {
    return const <TrackAction>[];
  }
  return switch (availability) {
    Availability.notAvailable => const <TrackAction>[TrackAction.download],
    Availability.failed => const <TrackAction>[TrackAction.retryDownload],
    _ => const <TrackAction>[],
  };
}

/// Una fila externa fallida ofrece Try again, no Download (D-82, ADR-0005
/// §16.1): Download va por `search-result` con `on_failed=skip` y, si el
/// servidor ya identificó la pista, contesta `previous_failure_skipped` sin
/// crear job. Con o sin fila identificada el botón es el mismo; lo que cambia
/// es el camino ([handleExternalAction]). Se aplica aunque la disponibilidad no
/// cambie respecto a la página, que traería Download.
TrackListItem _withRetryWhenFailed(
  TrackListItem shown,
  Set<Permission> permissions,
) {
  if (shown.availability != Availability.failed) {
    return shown;
  }
  return shown.copyWith(
    availableActions: permissions.contains(Permission.downloadsRequest)
        ? const <TrackAction>[TrackAction.retryDownload]
        : const <TrackAction>[],
  );
}

/// El almacén manda sobre lo que trae la página en cuanto tiene una foto de
/// filas (la del canal o la de `view=rows`), sin esperar la
/// foto del canal tras un `hello` (M19 §3, «Modelo de `departed`», regla d,
/// enmendada en C9a-A2): con canal o sin él es la única fuente de las listas.
/// Esperar esa foto dejaba a todas sin superposición toda la sesión si no
/// llegaba nunca. Observa un booleano: los cambios que no lo mueven no reconstruyen.
///
/// Además mantiene vivo el lector de `view=rows`: sin canal es lo que alimenta
/// el almacén, y es `autoDispose`, así que vive mientras algún consumidor de la
/// superposición esté montado.
bool _storeHasAuthority(WidgetRef ref) {
  ref.watch(serverDownloadsProvider.select((ServerDownloadsState _) => null));
  return ref.watch(
    downloadSyncStoreProvider.select(
      (DownloadSyncState s) => s.hasRowsSnapshot,
    ),
  );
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

/// `true` si el almacén tiene autoridad y conoce la fila externa [item], por su
/// clave o por el índice, viva o en `departed`. Entonces su estado manda sobre
/// el optimista de `externalDownloadController`, que sólo cubre la petición en
/// vuelo hasta que el almacén la conoce (M19 C9b-M2).
bool watchStoreKnowsRow(WidgetRef ref, TrackListItem item) {
  if (!_storeHasAuthority(ref)) {
    return false;
  }
  final String key = downloadStoreKeyOf(item);
  return ref.watch(
    downloadSyncStoreProvider.select((DownloadSyncState s) {
      final String? identifiedKey = s.externalKeys[item.track.id];
      return s.rows.containsKey(key) ||
          s.departed.containsKey(key) ||
          (identifiedKey != null &&
              (s.rows.containsKey(identifiedKey) ||
                  s.departed.containsKey(identifiedKey)));
    }),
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
