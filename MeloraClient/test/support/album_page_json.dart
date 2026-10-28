// Cuerpos de `GET /api/v1/albums/{ref}` (unified-album-view.md §2.3) para las
// pruebas de cliente. Las filas son las mismas de la página externa.

import '../data/external_page_responses_test.dart'
    show catalogTrackRow, externalTrackRow;

Map<String, dynamic> albumPageCatalogRow({String title = 'Thunderstruck'}) {
  final Map<String, dynamic> row = catalogTrackRow();
  (row['track'] as Map<String, dynamic>)['title'] = title;
  return row;
}

Map<String, dynamic> albumPageProviderRow() => externalTrackRow();

Map<String, dynamic> albumPageJson({
  String source = 'catalog',
  String canonicalRef = 'al-1',
  String? albumId = 'al-1',
  String? browseId,
  String title = 'The Razors Edge',
  List<Map<String, dynamic>>? items,
  Map<String, dynamic>? downloadSummary,
  String externalStatus = 'ok',
  List<String> availableActions = const <String>['save_album'],
  bool isSaved = false,
  bool supportsBulkDownload = true,
  Map<String, dynamic>? artwork,
}) {
  return <String, dynamic>{
    'version': 586,
    'source': source,
    'album': <String, dynamic>{
      'canonical_ref': canonicalRef,
      'album_id': albumId,
      'browse_id': browseId,
      'title': title,
      'artists': <dynamic>[
        <String, dynamic>{'id': 'a-1', 'browse_id': null, 'name': 'AC/DC'},
      ],
      'year': 1990,
      'total_tracks': 2,
      'artwork': artwork,
    },
    'user_state': <String, dynamic>{'is_saved': isSaved},
    'available_actions': availableActions,
    'items': items ?? <Map<String, dynamic>>[albumPageCatalogRow()],
    'track_list': <String, dynamic>{
      'kind': 'album',
      'id': albumId ?? browseId,
      'supports_bulk_download': supportsBulkDownload,
    },
    'active_bulk': null,
    'download_summary': ?downloadSummary,
    'external': <String, dynamic>{'status': externalStatus},
  };
}

Map<String, dynamic> downloadSummaryJson({int total = 7, int available = 1}) =>
    <String, dynamic>{
      'total': total,
      'available': available,
      'downloading': 0,
      'queued': 0,
      'needs_pick': 0,
      'failed': 0,
      'cancelled': 0,
    };
