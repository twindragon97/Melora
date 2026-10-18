// M10 v2 C5b: `GET /artists/{id}` trae `on_your_server` y `youtube_music_browse_id`
// aditivos; el cliente los lee sin romperse si faltan o vienen mal.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/catalog_responses.dart';

import '../../support/search_screen_fixtures.dart';

Map<String, dynamic> _json() => <String, dynamic>{
  'id': 'artist-1',
  'name': 'Test Artist',
  'albums': <dynamic>[],
};

void main() {
  test('sin `on_your_server` queda en null', () {
    expect(ArtistDetailResponse.fromJson(_json()).onYourServer, isNull);
  });

  test('con `on_your_server` lee pistas, álbumes y total', () {
    final ArtistDetailResponse response = ArtistDetailResponse.fromJson(
      _json()
        ..['on_your_server'] = <String, dynamic>{
          'tracks': <dynamic>[localTrackRowFixture()],
          'albums': <dynamic>[],
          'total_tracks': 7,
        },
    );

    expect(response.onYourServer!.tracks, hasLength(1));
    expect(response.onYourServer!.totalTracks, 7);
  });

  test('un `on_your_server` mal formado no rompe el detalle', () {
    final ArtistDetailResponse response = ArtistDetailResponse.fromJson(
      _json()..['on_your_server'] = 'roto',
    );

    expect(response.onYourServer, isNull);
    expect(response.name, 'Test Artist');
  });
}
