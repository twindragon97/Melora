// Parseo de `GET /api/v1/search` (M7 §3.1) con una respuesta completa.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/search_responses.dart';

Map<String, dynamic> _catalogTrackRow() => <String, dynamic>{
  'item_id': 'i-1',
  'position': 1,
  'track': <String, dynamic>{
    'id': 't-1',
    'title': 'Thunderstruck',
    'artists': <dynamic>[
      <String, dynamic>{
        'artist_id': 'a-1',
        'name': 'AC/DC',
        'role': 'primary',
        'position': 0,
      },
    ],
    'album': <String, dynamic>{
      'album_id': 'al-1',
      'title': 'The Razors Edge',
      'artwork': null,
    },
    'duration_ms': 292000,
    'isrc': null,
    'variant': <String, dynamic>{
      'version_type': 'original',
      'explicitness': 'clean',
      'version_label': null,
      'remaster_year': null,
      'is_official_audio': true,
    },
    'variant_key': 'vk-1',
    'availability': 'available',
    'artwork': null,
  },
  'user_state': <String, dynamic>{'is_liked': false, 'in_library': false},
  'availability': 'available',
  'playback_state': 'idle',
  'available_actions': <dynamic>['play'],
  'audio': <String, dynamic>{'asset_id': 'as-1', 'duration_ms': 291000},
};

Map<String, dynamic> _albumSummary() => <String, dynamic>{
  'id': 'al-1',
  'title': 'The Razors Edge',
  'release_date': '1990-09-24',
  'release_type': 'album',
  'edition': 'standard',
  'total_tracks': 10,
  'artwork': null,
};

void main() {
  test('parsea una respuesta completa', () {
    final SearchResponse response = SearchResponse.fromJson(<String, dynamic>{
      'query': 'thunderstruck',
      'type': 'all',
      'top_result': <String, dynamic>{
        'kind': 'track',
        'item': <String, dynamic>{
          'video_id': 'vid-top',
          'title': 'Thunderstruck <b>(Live)</b>',
          'artists': <dynamic>['AC/DC'],
          'album_title': null,
          'duration_ms': null,
          'explicit': false,
        },
      },
      'tracks': <String, dynamic>{
        'on_your_server': <dynamic>[_catalogTrackRow()],
        'not_on_your_server_yet': <dynamic>[
          <String, dynamic>{
            'video_id': 'vid-1',
            'title': 'Thunderstruck (Live)',
            'artists': <dynamic>['AC/DC', 'Guest'],
            'album_title': 'Live',
            'duration_ms': 300000,
            'explicit': true,
          },
        ],
      },
      'artists': <String, dynamic>{
        'on_your_server': <dynamic>[
          <String, dynamic>{'id': 'a-1', 'name': 'AC/DC'},
        ],
        'not_on_your_server_yet': <dynamic>[
          <String, dynamic>{'browse_id': 'UC123', 'name': 'ACDC Tribute'},
        ],
      },
      'albums': <String, dynamic>{
        'on_your_server': <dynamic>[_albumSummary()],
        'not_on_your_server_yet': <dynamic>[
          <String, dynamic>{
            'browse_id': 'MPREb_x',
            'title': 'Live',
            'artists': <dynamic>['AC/DC'],
            'year': 1980,
          },
        ],
      },
      'external': <String, dynamic>{'status': 'ok'},
    });

    expect(response.query, 'thunderstruck');
    expect(response.type, SearchType.all);
    expect(response.externalStatus, ExternalStatus.ok);
    expect(response.hasNoResults, isFalse);

    final SearchTopResult top = response.topResult!;
    expect(top.kind, TopResultKind.track);
    final ExternalTrackRow topTrack = top.item as ExternalTrackRow;
    expect(topTrack.videoId, 'vid-top');
    // Texto plano: el marcado del proveedor llega intacto, sin interpretar.
    expect(topTrack.title, 'Thunderstruck <b>(Live)</b>');
    expect(topTrack.durationMs, isNull);
    expect(topTrack.albumTitle, isNull);

    final TrackListItemResponse local = response.tracks.onYourServer.single;
    expect(local.track.id, 't-1');
    expect(local.assetId, 'as-1');
    final ExternalTrackRow external = response.tracks.notOnYourServerYet.single;
    expect(external.artists, <String>['AC/DC', 'Guest']);
    expect(external.albumTitle, 'Live');
    expect(external.durationMs, 300000);
    expect(external.explicit, isTrue);

    expect(response.artists.onYourServer.single.id, 'a-1');
    expect(response.artists.notOnYourServerYet.single.browseId, 'UC123');
    expect(response.albums.onYourServer.single.title, 'The Razors Edge');
    final ExternalAlbumRow externalAlbum =
        response.albums.notOnYourServerYet.single;
    expect(externalAlbum.browseId, 'MPREb_x');
    expect(externalAlbum.year, 1980);
  });

  test('chip, sin top_result, bloques vacíos y proveedor caído', () {
    final SearchResponse response = SearchResponse.fromJson(<String, dynamic>{
      'query': 'x',
      'type': 'songs',
      'top_result': null,
      'tracks': <String, dynamic>{
        'on_your_server': <dynamic>[],
        'not_on_your_server_yet': <dynamic>[],
      },
      'artists': <String, dynamic>{
        'on_your_server': <dynamic>[],
        'not_on_your_server_yet': <dynamic>[],
      },
      'albums': <String, dynamic>{
        'on_your_server': <dynamic>[],
        'not_on_your_server_yet': <dynamic>[],
      },
      'external': <String, dynamic>{'status': 'rate_limited'},
    });
    expect(response.type, SearchType.songs);
    expect(response.topResult, isNull);
    expect(response.hasNoResults, isTrue);
    expect(response.externalStatus, ExternalStatus.rateLimited);
  });

  test('un estado externo desconocido cae a unavailable', () {
    expect(ExternalStatus.fromWire('nuevo'), ExternalStatus.unavailable);
    expect(ExternalStatus.fromWire(null), ExternalStatus.unavailable);
  });

  test('una fila externa sin video_id rompe el parseo', () {
    expect(
      () => ExternalTrackRow.fromJson(<String, dynamic>{'title': 'x'}),
      throwsFormatException,
    );
  });

  test('un video_id o browse_id vacío o en blanco rompe el parseo (B4)', () {
    for (final String blank in <String>['', '   ', ' ']) {
      expect(
        () => ExternalTrackRow.fromJson(<String, dynamic>{
          'video_id': blank,
          'title': 'x',
        }),
        throwsFormatException,
        reason: 'video_id [$blank]',
      );
      expect(
        () => ExternalArtistRow.fromJson(<String, dynamic>{
          'browse_id': blank,
          'name': 'x',
        }),
        throwsFormatException,
        reason: 'artist [$blank]',
      );
      expect(
        () => ExternalAlbumRow.fromJson(<String, dynamic>{
          'browse_id': blank,
          'title': 'x',
          'artists': <dynamic>[],
        }),
        throwsFormatException,
        reason: 'album [$blank]',
      );
    }
  });

  test('year que no es entero se lee como null', () {
    for (final Object? bad in <Object?>['1980', 1980.5, true, null]) {
      expect(
        ExternalAlbumRow.fromJson(<String, dynamic>{
          'browse_id': 'MPREb_x',
          'title': 'T',
          'artists': <dynamic>[],
          'year': bad,
        }).year,
        isNull,
        reason: '$bad',
      );
    }
  });
}
