/// Filas de las pistas de la vista única de álbum: mezcla la fila de la página
/// con la que la consulta de catálogo halló.
library;

import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/downloads_responses.dart' show RequestDownloadResponse;
import '../../data/api/search_responses.dart';
import '../../domain/track.dart' show Availability;
import '../../domain/track_list.dart';
import '../../domain/user.dart' show Permission;
import '../../state/server_catalog_controller.dart'
    show servedActionsFor, trackListItemFromResponse;
import '../search/external_track_item.dart';

/// La fila del catálogo que la consulta halló para [row]; si no, la del
/// proveedor (el almacén le superpone después su estado de descarga).
TrackListItem albumProviderItem(
  ExternalTrackRow row,
  Map<String, TrackListItemResponse> found,
) {
  final TrackListItemResponse? materialized = found[row.videoId];
  return materialized == null
      ? externalTrackListItem(row)
      : trackListItemFromResponse(materialized);
}

/// La fila de la página sustituida por la de la consulta, si la hay.
///
/// La consulta nunca trae `upstream` y conserva `download` en las acciones, así
/// que una fila marcada como retirada del proveedor (D-258) conserva la marca y
/// pierde Download aunque tome el resto del estado vivo de la consulta.
TrackListItem albumOnServerItem(
  TrackListItemResponse row,
  Map<String, TrackListItemResponse> found,
) {
  final TrackListItemResponse? lookedUp = found[row.videoId];
  if (lookedUp == null || row.upstreamAvailable != false) {
    return trackListItemFromResponse(lookedUp ?? row);
  }
  final TrackListItem live = trackListItemFromResponse(lookedUp);
  return trackListItemFromResponse(row).copyWith(
    availability: live.availability,
    downloadProgress: live.downloadProgress,
    playbackState: live.playbackState,
    availableActions: <TrackAction>[
      for (final TrackAction action in live.availableActions)
        if (action != TrackAction.download &&
            action != TrackAction.retryDownload)
          action,
    ],
    userState: live.userState,
    acquisitionJob: live.acquisitionJob,
  );
}

/// La fila tal como la deja el POST de Download: la foto del instante en que se
/// pidió, no progreso por byte (D-37), así que el progreso se borra en vez de
/// heredarse. `TrackListItem.copyWith` no sabe borrar un campo: se reconstruye.
///
/// `alreadyInPool` no trae `audio`: el `asset_id` real llega con la siguiente
/// lectura de la fila.
TrackListItem albumItemAfterDownload(
  TrackListItem current,
  RequestDownloadResponse response,
  Set<Permission> permissions,
) => _withServedActions(
  _rebuilt(
    current,
    availability: response.rowAvailability,
    acquisitionJob: response.hasAcquisitionJob,
  ),
  permissions,
);

/// La fila tras cancelar: sin solicitud propia vuelve a `notAvailable` (no hay
/// un estado «cancelled» en [Availability]).
TrackListItem albumItemAfterCancel(
  TrackListItem current,
  Set<Permission> permissions,
) => _withServedActions(
  _rebuilt(
    current,
    availability: Availability.notAvailable,
    acquisitionJob: false,
  ),
  permissions,
);

TrackListItem _rebuilt(
  TrackListItem current, {
  required Availability availability,
  required bool acquisitionJob,
}) => TrackListItem(
  track: current.track,
  artwork: current.artwork,
  availability: availability,
  downloadProgress: null,
  playbackState: current.playbackState,
  duration: current.duration,
  availableActions: current.availableActions,
  userState: current.userState,
  acquisitionJob: acquisitionJob,
  isUpstreamUnavailable: current.isUpstreamUnavailable,
);

// Una escritura optimista no ofrece lo que el servidor no sirve.
TrackListItem _withServedActions(
  TrackListItem item,
  Set<Permission> permissions,
) => item.copyWith(availableActions: servedActionsFor(item, permissions));

/// Mueve el resumen de un estado de disponibilidad a otro sin recalcularlo
/// entero (`TrackListDownloadSummary.from` fija `cancelled` a 0 y tiraría el
/// contador real del servidor). `total` no cambia: es la misma pista.
/// `notAvailable` no tiene contador propio; `matching` tampoco se mueve, porque
/// el servidor lo suma dentro de `queued` y la pantalla lo cuenta en las filas.
TrackListDownloadSummary summaryAfterAvailabilityChange({
  required TrackListDownloadSummary summary,
  required Availability from,
  required Availability to,
}) {
  int delta(Availability counter) =>
      (to == counter ? 1 : 0) - (from == counter ? 1 : 0);
  return TrackListDownloadSummary(
    total: summary.total,
    available: summary.available + delta(Availability.available),
    downloading: summary.downloading + delta(Availability.downloading),
    queued: summary.queued + delta(Availability.queued),
    needsPick: summary.needsPick + delta(Availability.needsPick),
    failed: summary.failed + delta(Availability.failed),
    cancelled: summary.cancelled,
    matching: summary.matching,
  );
}
