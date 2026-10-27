/// Filas de las pistas de la vista única de álbum: mezcla la fila de la página
/// con la que la consulta de catálogo halló.
library;

import '../../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../../data/api/search_responses.dart';
import '../../domain/track_list.dart';
import '../../state/server_catalog_controller.dart' show trackListItemFromResponse;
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
