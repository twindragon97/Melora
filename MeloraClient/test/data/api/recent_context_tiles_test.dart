/// M28 C1b: `RecentContext` lee `playlist.artwork_tiles` con la misma regla
/// tolerante que `PlaylistSummary`, y la fusión de carátulas las recoge.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/data/api/response_artworks.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/domain/server_artwork.dart';

Map<String, dynamic> _tile(String id) => <String, dynamic>{
  'artwork_id': id,
  'state': 'ready',
};

Map<String, dynamic> _body(String kind, Map<String, dynamic> inner) =>
    <String, dynamic>{
      'items': <Map<String, dynamic>>[
        <String, dynamic>{
          'kind': kind,
          'last_played_at': '2026-10-28T10:00:00Z',
          kind: inner,
        },
      ],
    };

RecentContext _playlist([Object? tiles = _absent]) {
  final Map<String, dynamic> playlist = <String, dynamic>{
    'id': 'p1',
    'name': 'Mix',
    if (!identical(tiles, _absent)) 'artwork_tiles': tiles,
  };
  return parseRecentlyPlayed(_body('playlist', playlist)).single;
}

const Object _absent = Object();

void main() {
  test('ausente o no lista => vacío', () {
    expect(_playlist().artworkTiles, isEmpty);
    expect(_playlist('x').artworkTiles, isEmpty);
  });

  test('4 teselas => 4', () {
    final List<Map<String, dynamic>> four = <Map<String, dynamic>>[
      for (final String id in <String>['a', 'b', 'c', 'd']) _tile(id),
    ];
    expect(
      _playlist(four).artworkTiles.map((ServerArtwork t) => t.artworkId),
      <String>['a', 'b', 'c', 'd'],
    );
  });

  test('2 teselas => solo la primera', () {
    final RecentContext context = _playlist(<Map<String, dynamic>>[
      _tile('a'),
      _tile('b'),
    ]);
    expect(context.artworkTiles.map((ServerArtwork t) => t.artworkId), <String>[
      'a',
    ]);
  });

  test('otros kind no llevan teselas', () {
    final RecentContext album = parseRecentlyPlayed(
      _body('album', <String, dynamic>{
        'id': 'al',
        'title': 'T',
        'artwork_tiles': <Map<String, dynamic>>[_tile('a')],
      }),
    ).single;
    final RecentContext artist = parseRecentlyPlayed(
      _body('artist', <String, dynamic>{
        'id': 'ar',
        'name': 'N',
        'artwork_tiles': <Map<String, dynamic>>[_tile('a')],
      }),
    ).single;
    expect(album.artworkTiles, isEmpty);
    expect(artist.artworkTiles, isEmpty);
  });

  test('artworksOfRecentContexts incluye las teselas', () {
    final RecentContext context = _playlist(<Map<String, dynamic>>[
      _tile('a'),
      _tile('b'),
      _tile('c'),
      _tile('d'),
    ]);
    expect(
      artworksOfRecentContexts(<RecentContext>[
        context,
      ]).map((ServerArtwork t) => t.artworkId),
      containsAll(<String>['a', 'b', 'c', 'd']),
    );
  });
}
