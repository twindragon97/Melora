/// M28 C1a (U-C1): lectura tolerante de `artwork_tiles`. La fusión en el
/// almacén se prueba en `playlists_controller_test.dart`.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/response_artworks.dart';
import 'package:melora_client/domain/server_artwork.dart';

const Object _absent = Object();

Map<String, dynamic> _json([Object? tiles = _absent]) => <String, dynamic>{
  'id': 'p1',
  'name': 'Gym',
  'description': null,
  'track_count': 4,
  'created_at': '2026-10-01T10:00:00Z',
  'updated_at': '2026-10-02T10:00:00Z',
  'revision': 7,
  'artwork': null,
  if (!identical(tiles, _absent)) 'artwork_tiles': tiles,
};

Map<String, dynamic> _tile(String id, {String state = 'available'}) =>
    <String, dynamic>{
      'artwork_id': id,
      'state': state,
      'blurhash': 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
      'url': '/api/v1/artwork/$id/{profile}',
    };

List<String> _ids(Object? tiles) => <String>[
  for (final ServerArtwork tile
      in PlaylistSummary.fromJson(_json(tiles)).artworkTiles)
    tile.artworkId,
];

void main() {
  test('ausente, no lista y basura dan []', () {
    expect(PlaylistSummary.fromJson(_json()).artworkTiles, isEmpty);
    expect(_ids('x'), isEmpty);
    expect(_ids(<String, dynamic>{'a': 1}), isEmpty);
    expect(_ids(null), isEmpty);
    expect(_ids(<Object?>[1, 'x', null, <String, dynamic>{}]), isEmpty);
  });

  test('4 teselas se conservan en orden', () {
    expect(
      _ids(<Object?>[_tile('a'), _tile('b'), _tile('c'), _tile('d')]),
      <String>['a', 'b', 'c', 'd'],
    );
  });

  test('2, 3 y 5 teselas dejan solo la primera', () {
    expect(_ids(<Object?>[_tile('a'), _tile('b')]), <String>['a']);
    expect(_ids(<Object?>[_tile('a'), _tile('b'), _tile('c')]), <String>['a']);
    expect(
      _ids(<Object?>[for (final String id in 'abcde'.split('')) _tile(id)]),
      <String>['a'],
    );
  });

  test('los inválidos se descartan antes de contar', () {
    expect(
      _ids(<Object?>[
        _tile('a'),
        7,
        _tile('b'),
        <String, dynamic>{},
        _tile('c'),
        _tile('d'),
      ]),
      <String>['a', 'b', 'c', 'd'],
    );
    expect(_ids(<Object?>[7, _tile('z')]), <String>['z']);
  });

  test('el estado y el BlurHash de cada tesela se conservan', () {
    final ServerArtwork tile = PlaylistSummary.fromJson(
      _json(<Object?>[_tile('a', state: 'pending')]),
    ).artworkTiles.single;
    expect(tile.state, ServerArtworkState.pending);
    expect(tile.blurhash, isNotNull);
  });

  test('artworksOfPlaylistSummaries junta las teselas de todos', () {
    final List<PlaylistSummary> summaries = <PlaylistSummary>[
      PlaylistSummary.fromJson(_json(<Object?>[_tile('a')])),
      PlaylistSummary.fromJson(_json(<Object?>[_tile('b')])),
    ];
    expect(
      artworksOfPlaylistSummaries(summaries).map((a) => a.artworkId),
      <String>['a', 'b'],
    );
  });
}
