// Álbum del servidor de una sola pista para las pruebas de acciones y de
// descargas de `AlbumScreen`: los mismos valores por defecto que tenía el
// cuerpo de `GET /albums/{id}` antes de la vista única (pista `track-1`,
// «Test Track», sin audio).

import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart'
    show TrackListItemResponse;
import 'package:melora_client/data/api/external_page_repository.dart';

import 'album_page_json.dart';
import 'fake_album_repository.dart';

Map<String, dynamic> albumDetailRowJson({
  String albumId = 'album-1',
  String albumTitle = 'Test Album',
  String availability = 'not_available',
  bool isLiked = false,
  List<String> availableActions = const <String>[],
  String artistId = 'artist-1',
}) {
  final Map<String, dynamic> row = albumPageCatalogRow(title: 'Test Track');
  final Map<String, dynamic> track = row['track'] as Map<String, dynamic>;
  track['id'] = 'track-1';
  track['variant_key'] = 'variant-key-1';
  track['duration_ms'] = 200000;
  track['availability'] = 'metadata_only';
  track['artists'] = <dynamic>[
    <String, dynamic>{
      'artist_id': artistId,
      'name': 'Test Artist',
      'role': 'primary',
      'position': 0,
    },
  ];
  track['album'] = <String, dynamic>{
    'album_id': albumId,
    'title': albumTitle,
    'artwork': null,
  };
  row['item_id'] = '1-1';
  row['availability'] = availability;
  row['audio'] = null;
  row['user_state'] = <String, dynamic>{
    'is_liked': isLiked,
    'in_library': false,
  };
  row['available_actions'] = availableActions;
  return row;
}

/// Contadores que siguen a la fila, como los daba el servidor: «matching» y
/// «queued» cuentan juntos (ADR-0011 §10.5).
Map<String, dynamic> albumDetailSummaryJson(
  String availability, {
  int cancelledCount = 0,
}) => <String, dynamic>{
  'total': 1,
  'available': availability == 'available' ? 1 : 0,
  'downloading': availability == 'downloading' ? 1 : 0,
  'queued': availability == 'queued' || availability == 'matching' ? 1 : 0,
  'needs_pick': availability == 'needs_pick' ? 1 : 0,
  'failed': availability == 'failed' ? 1 : 0,
  'cancelled': cancelledCount,
};

AlbumPage buildAlbumDetailPage({
  String id = 'album-1',
  String title = 'Test Album',
  String availability = 'not_available',
  int cancelledCount = 0,
  bool isLiked = false,
  bool supportsBulkDownload = false,
  Map<String, dynamic>? artwork,
  Map<String, dynamic>? activeBulk,
  List<String> rowActions = const <String>[],
}) {
  final Map<String, dynamic> json = albumPageJson(
    canonicalRef: id,
    albumId: id,
    title: title,
    items: <Map<String, dynamic>>[
      albumDetailRowJson(
        albumId: id,
        albumTitle: title,
        availability: availability,
        isLiked: isLiked,
        availableActions: rowActions,
      ),
    ],
    downloadSummary: albumDetailSummaryJson(
      availability,
      cancelledCount: cancelledCount,
    ),
    availableActions: const <String>[],
    supportsBulkDownload: supportsBulkDownload,
  );
  json['active_bulk'] = activeBulk;
  (json['album'] as Map<String, dynamic>)['artwork'] = artwork;
  return AlbumPage.fromJson(json);
}

/// Doble cuya única referencia es el álbum de [buildAlbumDetailPage].
FakeAlbumRepository fakeAlbumDetail({
  String id = 'album-1',
  String title = 'Test Album',
  String availability = 'not_available',
  int cancelledCount = 0,
  bool isLiked = false,
  bool supportsBulkDownload = false,
  Map<String, dynamic>? artwork,
  Map<String, dynamic>? activeBulk,
  List<String> rowActions = const <String>[],
}) => FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
  id: ExternalPageSuccess<AlbumPage>(
    buildAlbumDetailPage(
      id: id,
      title: title,
      availability: availability,
      cancelledCount: cancelledCount,
      isLiked: isLiked,
      supportsBulkDownload: supportsBulkDownload,
      artwork: artwork,
      activeBulk: activeBulk,
      rowActions: rowActions,
    ),
  ),
});

/// La fila del servidor de [albumDetailRowJson], tal como la parsea el cliente.
TrackListItemResponse albumDetailFirstRow({
  String albumId = 'album-1',
  String albumTitle = 'Test Album',
  String artistId = 'artist-1',
}) => TrackListItemResponse.fromJson(
  albumDetailRowJson(
    albumId: albumId,
    albumTitle: albumTitle,
    artistId: artistId,
  ),
);

/// Doble que sirve un álbum de [buildAlbumDetailPage] para cualquier
/// referencia pedida: para las pruebas que sólo comprueban que se abre la
/// página, sea cual sea el álbum.
class AnyAlbumDetailRepository implements AlbumRepository {
  @override
  Future<ExternalPageResult<AlbumPage>> page({
    required String baseUrl,
    required String ref,
  }) async => ExternalPageSuccess<AlbumPage>(buildAlbumDetailPage(id: ref));
}
