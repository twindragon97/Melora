/// Fila de pista del proveedor (M7) como `TrackListItem`, para pintarla con
/// la misma fila que el catálogo en móvil y en escritorio.
///
/// No tiene `track_id` ni acciones: el botón Download llega con C6. Va como
/// `notAvailable` (atenuada) y con `availableActions` vacío.
library;

import '../../data/api/search_responses.dart';
import '../../domain/artwork.dart';
import '../../domain/track.dart';
import '../../domain/track_list.dart';

TrackListItem externalTrackListItem(ExternalTrackRow row) {
  final Duration duration = Duration(milliseconds: row.durationMs ?? 0);
  return TrackListItem(
    track: Track(
      id: row.videoId,
      title: row.title,
      artistId: '',
      artistName: row.artists.join(', '),
      albumId: '',
      albumName: row.albumTitle ?? '',
      duration: duration,
      artworkId: row.videoId,
      isLiked: false,
      trackNumber: 0,
      isExplicit: row.explicit,
      variantKey: '',
    ),
    artwork: Artwork(id: row.videoId),
    availability: Availability.notAvailable,
    playbackState: PlaybackState.idle,
    duration: duration,
    availableActions: const <TrackAction>[],
  );
}
