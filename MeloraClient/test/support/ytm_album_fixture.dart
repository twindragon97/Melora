// Álbum de YouTube Music servido por la vista única (`GET /albums/ytm:{id}`)
// para las pruebas de filas del álbum.

import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';

import 'album_page_json.dart';
import 'fake_album_repository.dart';

String ytmAlbumRef(String browseId) => 'ytm:$browseId';

/// Un doble cuya única referencia es la del álbum `ytm:{browseId}`, con
/// [items] como filas (del catálogo con `track`, del proveedor sin él).
FakeAlbumRepository fakeYtmAlbum({
  required String browseId,
  required List<Map<String, dynamic>> items,
  String title = 'Live Album',
  String externalStatus = 'ok',
  Map<String, dynamic>? activeBulk,
  List<String> availableActions = const <String>['save_album'],
  bool isSaved = false,
  bool supportsBulkDownload = true,
  Map<String, dynamic>? artwork,
  String? albumId,
}) {
  final String ref = ytmAlbumRef(browseId);
  final Map<String, dynamic> json = albumPageJson(
    source: 'youtube_music',
    canonicalRef: ref,
    albumId: albumId,
    browseId: browseId,
    title: title,
    items: items,
    externalStatus: externalStatus,
    availableActions: availableActions,
    isSaved: isSaved,
    supportsBulkDownload: supportsBulkDownload,
    artwork: artwork,
  );
  json['active_bulk'] = activeBulk;
  return FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
    ref: ExternalPageSuccess<AlbumPage>(AlbumPage.fromJson(json)),
  });
}
