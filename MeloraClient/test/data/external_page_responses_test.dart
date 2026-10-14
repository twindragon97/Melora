// Parseo de `GET /api/v1/external/{artists,albums}/{browse_id}` (M7 §3.1.1)
// con una respuesta completa que mezcla fila del catálogo y fila externa.

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/search_responses.dart';

Map<String, dynamic> catalogTrackRow() => <String, dynamic>{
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

Map<String, dynamic> externalTrackRow() => <String, dynamic>{
  'video_id': 'vid-1',
  'title': 'Back In Black <b>x</b>',
  'artists': <dynamic>['AC/DC'],
  'album_title': 'Back In Black',
  'duration_ms': 255000,
  'explicit': false,
};

void main() {
  test('parsea la página de artista completa, local y externa mezcladas', () {
    final ExternalArtistPage page = ExternalArtistPage.fromJson(
      <String, dynamic>{
        'artist': <String, dynamic>{
          'browse_id': 'UCaaaaaaaaaaaaaaaaaaaaaa',
          'name': 'AC/DC',
          'monthly_listeners': '12M oyentes',
        },
        'top_tracks': <dynamic>[catalogTrackRow(), externalTrackRow()],
        'albums': <dynamic>[
          <String, dynamic>{
            'browse_id': 'MPREb_one',
            'title': 'Back In Black',
            'artists': <dynamic>['AC/DC'],
            'year': 1980,
          },
        ],
        'singles': <dynamic>[
          <String, dynamic>{
            'browse_id': 'MPREb_two',
            'title': 'Single',
            'artists': <dynamic>['AC/DC'],
            'year': null,
          },
        ],
        'related': <dynamic>[
          <String, dynamic>{
            'browse_id': 'UCbbbbbbbbbbbbbbbbbbbbbb',
            'name': 'Rival',
          },
        ],
        'external': <String, dynamic>{'status': 'ok'},
      },
    );

    expect(page.artist?.name, 'AC/DC');
    expect(page.artist?.monthlyListeners, '12M oyentes');
    expect(page.topTracks, hasLength(2));
    expect(page.topTracks[0], isA<ExternalPageTrackOnServer>());
    expect(page.topTracks[1], isA<ExternalPageTrackFromProvider>());
    final ExternalPageTrackFromProvider external =
        page.topTracks[1] as ExternalPageTrackFromProvider;
    // Texto plano: el marcado del proveedor llega tal cual, sin interpretar.
    expect(external.row.title, 'Back In Black <b>x</b>');
    expect(page.albums.single.year, 1980);
    expect(page.singles.single.year, isNull);
    expect(page.related.single.name, 'Rival');
    expect(page.externalStatus, ExternalStatus.ok);
  });

  test('monthly_listeners ausente es null', () {
    final ExternalArtistPage page = ExternalArtistPage.fromJson(
      <String, dynamic>{
        'artist': <String, dynamic>{
          'browse_id': 'UCaaaaaaaaaaaaaaaaaaaaaa',
          'name': 'X',
        },
        'top_tracks': <dynamic>[],
        'albums': <dynamic>[],
        'singles': <dynamic>[],
        'related': <dynamic>[],
        'external': <String, dynamic>{'status': 'ok'},
      },
    );
    expect(page.artist?.monthlyListeners, isNull);
  });

  test('artist unavailable con cuerpo vacío no es un fallo', () {
    final ExternalArtistPage page = ExternalArtistPage.fromJson(
      <String, dynamic>{
        'external': <String, dynamic>{'status': 'rate_limited'},
      },
    );
    expect(page.artist, isNull);
    expect(page.topTracks, isEmpty);
    expect(page.externalStatus, ExternalStatus.rateLimited);
  });

  test('artist ok sin artist es una respuesta inválida', () {
    expect(
      () => ExternalArtistPage.fromJson(<String, dynamic>{
        'external': <String, dynamic>{'status': 'ok'},
      }),
      throwsFormatException,
    );
  });

  test('parsea la página de álbum completa con year entero', () {
    final ExternalAlbumPage page = ExternalAlbumPage.fromJson(<String, dynamic>{
      'album': <String, dynamic>{
        'browse_id': 'MPREb_one',
        'title': 'Back In Black',
        'artists': <dynamic>['AC/DC'],
        'year': 1980,
      },
      'tracks': <dynamic>[catalogTrackRow(), externalTrackRow()],
      'external': <String, dynamic>{'status': 'ok'},
    });

    expect(page.album?.title, 'Back In Black');
    expect(page.album?.artists, <String>['AC/DC']);
    expect(page.album?.year, 1980);
    expect(page.tracks[0], isA<ExternalPageTrackOnServer>());
    expect(page.tracks[1], isA<ExternalPageTrackFromProvider>());
  });

  test('album year null y unavailable vacío', () {
    final ExternalAlbumPage withoutYear = ExternalAlbumPage.fromJson(
      <String, dynamic>{
        'album': <String, dynamic>{
          'browse_id': 'MPREb_one',
          'title': 'T',
          'artists': <dynamic>[],
          'year': null,
        },
        'tracks': <dynamic>[],
        'external': <String, dynamic>{'status': 'ok'},
      },
    );
    expect(withoutYear.album?.year, isNull);

    final ExternalAlbumPage unavailable = ExternalAlbumPage.fromJson(
      <String, dynamic>{
        'external': <String, dynamic>{'status': 'unavailable'},
      },
    );
    expect(unavailable.album, isNull);
    expect(unavailable.externalStatus, ExternalStatus.unavailable);
  });
}
