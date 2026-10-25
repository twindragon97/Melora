/// Fila de pista del proveedor (M7) como `TrackListItem`, para pintarla con
/// la misma fila que el catálogo en móvil y en escritorio.
///
/// No tiene `track_id`: su `Track.id` es el `video_id`. Por eso su única
/// acción es Download, y esa **no** pasa por `handleTrackAction` sino por
/// [requestExternalDownload] (`POST /me/downloads/search-result`, hallazgo B5).
library;

import 'package:flutter/widgets.dart' show BuildContext;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/search_responses.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart' show Permission;
import '../../data/api/downloads_responses.dart' show DownloadListRow;
import '../../state/download_sync_store.dart';
import '../../state/external_download_controller.dart';
import '../../state/server_downloads_controller.dart'
    show ServerDownloadsController;
import '../../state/session_controller.dart';
import '../downloads/download_row_overlay.dart';
import '../downloads/download_row_support.dart' show runDownloadRowAction;
import '../downloads/queue_rotation.dart' show rotateListItemByStoreRow;

TrackListItem externalTrackListItem(ExternalTrackRow row) {
  final int? durationMs = row.durationMs;
  final Duration? duration = durationMs == null
      ? null
      : Duration(milliseconds: durationMs);
  return TrackListItem(
    track: Track(
      id: row.videoId,
      title: row.title,
      artistId: '',
      artistName: row.artists.join(', '),
      albumId: null,
      albumName: row.albumTitle,
      duration: duration ?? Duration.zero,
      artworkId: row.videoId,
      trackNumber: 0,
      isExplicit: row.explicit,
      variantKey: '',
    ),
    artwork: Artwork(id: row.videoId),
    availability: row.downloadState,
    playbackState: PlaybackState.idle,
    duration: duration,
    availableActions: switch (row.downloadState) {
      Availability.notAvailable => const <TrackAction>[TrackAction.download],
      Availability.failed => const <TrackAction>[TrackAction.retryDownload],
      _ => const <TrackAction>[],
    },
  );
}

/// La fila externa [item] con lo que el servidor contestó a su Download, si
/// ya se pidió. Sin respuesta previa, la fila sigue siendo la del buscador.
TrackListItem externalItemWithDownloadState(
  TrackListItem item,
  ExternalDownloadState downloads, {
  required Set<Permission> permissions,
}) {
  // Mientras la petición vuela se ve «en cola», sea cual sea el estado previo.
  final Availability? availability =
      downloads.inFlightVideoIds.contains(item.track.id)
      ? Availability.queued
      : downloads.availabilityByVideoId[item.track.id];
  if (availability == null) {
    return _withoutDownloadUnlessPermitted(item, permissions);
  }
  final TrackListItem withState = item.copyWith(
    availability: availability,
    availableActions: switch (availability) {
      Availability.failed => const <TrackAction>[TrackAction.retryDownload],
      // Un sondeo con `cancelled` deja la pista ausente: se puede pedir otra vez.
      Availability.notAvailable => const <TrackAction>[TrackAction.download],
      _ => const <TrackAction>[],
    },
  );
  // Un `failed` local (el sondeo por job acabó mal) sin fila en el almacén
  // ofrece Try again igual que toda fila externa `failed`.
  return _withoutDownloadUnlessPermitted(withState, permissions);
}

/// Igual que el catálogo (`trackActionsFor`): sin `downloads.request` la fila
/// no ofrece Download, venga la fila del proveedor o del almacén.
TrackListItem _withoutDownloadUnlessPermitted(
  TrackListItem item,
  Set<Permission> permissions,
) {
  if (permissions.contains(Permission.downloadsRequest)) {
    return item;
  }
  // Reprioritise (D-243) depende de `downloads.manage_own`, no de pedir.
  return item.copyWith(
    availableActions: <TrackAction>[
      for (final TrackAction action in item.availableActions)
        if (action == TrackAction.reprioritise) action,
    ],
  );
}

/// Pide la descarga de la fila externa [item]. Único camino del botón
/// Download de una fila del proveedor.
///
/// [retryFailed] sólo lo pasa el Try again: el Download de una fila
/// `notAvailable` no reintenta en silencio un fallo previo (ADR-0005 §3.4).
Future<void> requestExternalDownload(
  WidgetRef ref,
  TrackListItem item, {
  bool retryFailed = false,
}) {
  return ref
      .read(externalDownloadControllerProvider.notifier)
      .request(
        videoId: item.track.id,
        title: item.track.title,
        retryFailed: retryFailed,
      );
}

/// Atiende una acción de una fila externa: Download va por
/// [requestExternalDownload]; Try again, con la fila fallida ya identificada,
/// por `ServerDownloadsController.retry` (el camino del Try again de
/// Descargas) y, sin ella, también por [requestExternalDownload]. Cualquier
/// otra acción no existe aquí.
Future<void> handleExternalAction(
  BuildContext context,
  WidgetRef ref,
  TrackListItem item,
  TrackAction action,
) async {
  switch (action) {
    case TrackAction.download:
      await requestExternalDownload(ref, item);
    case TrackAction.retryDownload:
      final DownloadSyncState store = ref.read(downloadSyncStoreProvider);
      final String? identifiedKey = store.externalKeys[item.track.id];
      final DownloadListRow? row =
          (identifiedKey == null ? null : store.rows[identifiedKey]) ??
          store.rows[downloadStoreKeyOf(item)];
      if (row != null && row.canRetry) {
        await runDownloadRowAction(
          context,
          ref,
          row,
          (ServerDownloadsController controller) => controller.retry(row),
        );
      } else {
        // Sin fila identificada (una descarga suelta no lleva
        // `external_video_id`) puede haber igualmente un `failed` previo de la
        // pista: el reintento tiene que pedirse explícito o el servidor
        // contesta `previous_failure_skipped` y la fila vuelve a Try again.
        await requestExternalDownload(ref, item, retryFailed: true);
      }
    case TrackAction.reprioritise:
      // Una externa en «Matching…» dentro de un lote se sube por su fila del
      // almacen (D-243); sin fila rotable no hay nada que hacer.
      final DownloadListRow? row = rotatableStoreRowOf(ref, item);
      if (row != null) {
        await rotateListItemByStoreRow(
          context,
          row: row,
          trackId: item.track.id,
        );
      }
    default:
      return;
  }
}

/// [externalItemWithDownloadState] con lo que la pantalla escucha: lo pedido
/// en esta sesión y los permisos de quien mira.
TrackListItem watchExternalItem(WidgetRef ref, TrackListItem item) {
  // Lo pedido en esta sesión sólo cubre la petición en vuelo: mientras vuela
  // se pinta el optimista (R16-M2) y en cuanto vuelve, si el almacén conoce la
  // fila, manda él (M19 C9b-M2).
  final ExternalDownloadState downloads = ref.watch(
    externalDownloadControllerProvider,
  );
  final Set<Permission> permissions = ref
      .watch(sessionControllerProvider)
      .permissions;
  if (!downloads.inFlightVideoIds.contains(item.track.id) &&
      watchStoreKnowsRow(ref, item)) {
    // `_withState` sólo recalcula las acciones si cambia la disponibilidad: una
    // fila `failed` del almacén sobre una `failed` de la página conservaría
    // el Download de la página aunque falte el permiso.
    return _withoutDownloadUnlessPermitted(
      watchRowDownloadOverlay(ref, item),
      permissions,
    );
  }
  return externalItemWithDownloadState(
    item,
    downloads,
    permissions: permissions,
  );
}
