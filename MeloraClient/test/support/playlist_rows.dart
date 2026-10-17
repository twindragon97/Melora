// Filas de detalle de playlist para las pruebas del sondeo y del Download:
// una entrada por `itemId`, con la pista y la disponibilidad que se pidan.

import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

PlaylistEntry buildPlaylistEntry(
  String itemId,
  String trackId, {
  Availability availability = Availability.notAvailable,
  List<TrackAction> availableActions = const <TrackAction>[],
  bool isLiked = false,
}) {
  return PlaylistEntry(
    itemId: itemId,
    addedAt: DateTime.utc(2026, 10, 1),
    row: TrackListItemResponse(
      itemId: itemId,
      position: 1,
      track: TrackResponse(
        id: trackId,
        title: 'Title $trackId',
        artists: const <TrackArtistResponse>[
          TrackArtistResponse(
            artistId: 'artist-1',
            name: 'Test Artist',
            role: 'primary',
            position: 0,
          ),
        ],
        album: null,
        durationMs: 180000,
        isrc: null,
        variant: const TrackVariantResponse(
          versionType: 'original',
          explicitness: 'clean',
          versionLabel: null,
          remasterYear: null,
          isOfficialAudio: true,
        ),
        variantKey: 'vk-$trackId',
        availability: SharedTrackAvailability.metadataOnly,
        artwork: null,
      ),
      userState: UserStateResponse(
        isLiked: isLiked,
        inLibrary: false,
        addedAt: null,
      ),
      availability: availability,
      playbackState: PlaybackState.idle,
      downloadProgress: null,
      pickRef: null,
      failure: null,
      availableActions: availableActions,
      assetId: null,
      measuredDurationMs: null,
    ),
  );
}
