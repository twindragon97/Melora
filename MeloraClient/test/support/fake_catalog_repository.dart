// Doble de transporte para pruebas de `ServerCatalogController` (M6):
// implementa `CatalogRepository` sin tocar la red, así que estas pruebas
// nunca dependen de que haya un servidor levantado. Mismo patrón que
// `FakeAuthRepository`.

import 'package:melora_client/data/api/active_bulk.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

typedef ListArtistsHandler =
    Future<ArtistListResult> Function({
      required String baseUrl,
      int? limit,
      String? cursor,
    });

typedef GetArtistHandler =
    Future<ArtistDetailResult> Function({
      required String baseUrl,
      required String artistId,
    });

typedef GetAlbumHandler =
    Future<AlbumDetailResult> Function({
      required String baseUrl,
      required String albumId,
    });

Future<ArtistListResult> _emptyArtistList({
  required String baseUrl,
  int? limit,
  String? cursor,
}) async {
  return const ArtistListSuccess(
    ArtistListResponse(items: <ArtistSummaryResponse>[], nextCursor: null),
  );
}

Future<ArtistDetailResult> _unexpectedGetArtist({
  required String baseUrl,
  required String artistId,
}) {
  throw UnimplementedError(
    'FakeCatalogRepository.getArtist() no tiene handler: pásale uno si la '
    'prueba lo necesita.',
  );
}

Future<AlbumDetailResult> _unexpectedGetAlbum({
  required String baseUrl,
  required String albumId,
}) {
  throw UnimplementedError(
    'FakeCatalogRepository.getAlbum() no tiene handler: pásale uno si la '
    'prueba lo necesita.',
  );
}

class FakeCatalogRepository implements CatalogRepository {
  FakeCatalogRepository({
    ListArtistsHandler? listArtistsHandler,
    GetArtistHandler? getArtistHandler,
    GetAlbumHandler? getAlbumHandler,
  }) : _listArtistsHandler = listArtistsHandler ?? _emptyArtistList,
       _getArtistHandler = getArtistHandler ?? _unexpectedGetArtist,
       _getAlbumHandler = getAlbumHandler ?? _unexpectedGetAlbum;

  final ListArtistsHandler _listArtistsHandler;
  final GetArtistHandler _getArtistHandler;
  final GetAlbumHandler _getAlbumHandler;

  @override
  Future<ArtistListResult> listArtists({
    required String baseUrl,
    int? limit,
    String? cursor,
  }) => _listArtistsHandler(baseUrl: baseUrl, limit: limit, cursor: cursor);

  @override
  Future<ArtistDetailResult> getArtist({
    required String baseUrl,
    required String artistId,
  }) => _getArtistHandler(baseUrl: baseUrl, artistId: artistId);

  @override
  Future<AlbumDetailResult> getAlbum({
    required String baseUrl,
    required String albumId,
  }) => _getAlbumHandler(baseUrl: baseUrl, albumId: albumId);
}

/// Un `ArtistSummaryResponse` de prueba, con valores por defecto legibles.
ArtistSummaryResponse buildArtistSummary({
  String id = 'artist-1',
  String name = 'Test Artist',
  String? disambiguation,
}) {
  return ArtistSummaryResponse(
    id: id,
    name: name,
    disambiguation: disambiguation,
  );
}

/// Cuerpo `200` completo de `GET /api/v1/albums/{album_id}`, con un único
/// ítem, para las pruebas que solo necesitan un `AlbumDetailResponse`
/// válido de punta a punta.
AlbumDetailResponse buildAlbumDetailResponse({
  String id = 'album-1',
  String title = 'Test Album',
  String primaryArtistId = 'artist-1',
  String primaryArtistName = 'Test Artist',
  Availability availability = Availability.notAvailable,
  String? assetId,
  int? measuredDurationMs,
  bool canSaveAlbum = false,
  bool isSaved = false,
  List<TrackAction> availableActions = const <TrackAction>[],
  bool isLiked = false,
  bool supportsBulkDownload = false,
  ActiveBulk? activeBulk,
  DownloadProgress? downloadProgress,
  int cancelledCount = 0,
  ServerArtwork? artwork,
  String? browseId,
}) {
  return AlbumDetailResponse(
    id: id,
    title: title,
    primaryArtistId: primaryArtistId,
    primaryArtistName: primaryArtistName,
    releaseDate: DateTime.utc(2020, 1, 1),
    releaseType: 'album',
    edition: 'standard',
    totalTracks: 1,
    artwork: artwork,
    items: <TrackListItemResponse>[
      TrackListItemResponse(
        itemId: '1-1',
        position: 1,
        track: TrackResponse(
          id: 'track-1',
          title: 'Test Track',
          artists: <TrackArtistResponse>[
            TrackArtistResponse(
              artistId: primaryArtistId,
              name: 'Test Artist',
              role: 'primary',
              position: 0,
            ),
          ],
          album: TrackAlbumRefResponse(
            albumId: id,
            title: title,
            artwork: null,
          ),
          durationMs: 200000,
          isrc: null,
          variant: const TrackVariantResponse(
            versionType: 'original',
            explicitness: 'clean',
            versionLabel: null,
            remasterYear: null,
            isOfficialAudio: true,
          ),
          variantKey: 'variant-key-1',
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
        downloadProgress: downloadProgress,
        pickRef: null,
        failure: null,
        availableActions: availableActions,
        assetId: assetId,
        measuredDurationMs: measuredDurationMs,
      ),
    ],
    trackList: TrackListDescriptorResponse(
      kind: 'album',
      id: id,
      supportsBulkDownload: supportsBulkDownload,
      revision: null,
    ),
    // El contador que mueve `availability` sigue a la misma fila: una
    // prueba que pida `availability: Availability.queued` no debe acabar
    // con un resumen que diga "0 queued".
    activeBulk: activeBulk,
    canSaveAlbum: canSaveAlbum,
    isSaved: isSaved,
    browseId: browseId,
    downloadSummary: DownloadSummaryResponse(
      total: 1,
      available: availability == Availability.available ? 1 : 0,
      downloading: availability == Availability.downloading ? 1 : 0,
      // Como el servidor (ADR-0011 §10.5): MATCHING cuenta dentro de `queued`.
      queued:
          availability == Availability.queued ||
              availability == Availability.matching
          ? 1
          : 0,
      needsPick: availability == Availability.needsPick ? 1 : 0,
      failed: availability == Availability.failed ? 1 : 0,
      cancelled: cancelledCount,
    ),
  );
}
