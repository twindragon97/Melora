/// Fila de pista del proveedor (M7) como `TrackListItem`, para pintarla con
/// la misma fila que el catálogo en móvil y en escritorio.
///
/// No tiene `track_id`: su `Track.id` es el `video_id`. Por eso su única
/// acción es Download, y esa **no** pasa por `handleTrackAction` sino por
/// [requestExternalDownload] (`POST /me/downloads/search-result`, hallazgo B5).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../data/api/search_responses.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';
import '../../domain/user.dart' show Permission;
import '../../state/external_download_controller.dart';
import '../../state/session_controller.dart';
import '../downloads/download_row_overlay.dart';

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
      Availability.notAvailable || Availability.failed => const <TrackAction>[
        TrackAction.download,
      ],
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
  final Availability? availability =
      downloads.availabilityByVideoId[item.track.id];
  if (availability == null) {
    return _withoutDownloadUnlessPermitted(item, permissions);
  }
  return item.copyWith(
    availability: availability,
    availableActions: const <TrackAction>[],
  );
}

/// Igual que el catálogo (`trackActionsFor`): sin `downloads.request` la fila
/// no ofrece Download, venga la fila del proveedor o del almacén.
TrackListItem _withoutDownloadUnlessPermitted(
  TrackListItem item,
  Set<Permission> permissions,
) {
  return permissions.contains(Permission.downloadsRequest)
      ? item
      : item.copyWith(availableActions: const <TrackAction>[]);
}

/// Pide la descarga de la fila externa [item]. Único camino del botón
/// Download de una fila del proveedor.
Future<void> requestExternalDownload(WidgetRef ref, TrackListItem item) {
  return ref
      .read(externalDownloadControllerProvider.notifier)
      .request(videoId: item.track.id, title: item.track.title);
}

/// [externalItemWithDownloadState] con lo que la pantalla escucha: lo pedido
/// en esta sesión y los permisos de quien mira.
TrackListItem watchExternalItem(WidgetRef ref, TrackListItem item) {
  // Lo pedido en esta sesión sólo cubre la petición en vuelo: en cuanto el
  // almacén conoce la fila, manda él (M19 C9b-M2).
  if (watchStoreKnowsRow(ref, item)) {
    // `_withState` sólo recalcula las acciones si cambia la disponibilidad: una
    // fila `failed` del almacén sobre una `failed` de la página conservaría
    // el Download de la página aunque falte el permiso.
    return _withoutDownloadUnlessPermitted(
      watchRowDownloadOverlay(ref, item),
      ref.watch(sessionControllerProvider).permissions,
    );
  }
  return externalItemWithDownloadState(
    item,
    ref.watch(externalDownloadControllerProvider),
    permissions: ref.watch(sessionControllerProvider).permissions,
  );
}
