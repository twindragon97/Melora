// M27 C1b: los modelos de respuesta leen `artwork` como `ServerArtwork?`.
// Presente y bien formado se parsea; ausente, cadena o `null` dan `null` sin
// alterar el resto del parseo. Y R-M5: `hasSameContentAs` ignora `url` y
// `expires_at`.
library;

import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/domain/server_artwork.dart';

import '../../support/album_page_json.dart';

Map<String, dynamic> _artworkJson({
  String id = 'art-1',
  String state = 'available',
  String? blurhash = 'LEHV6nWB2yk8',
  String url = 'https://m.test/art/art-1/{profile}?t=1',
  String expiresAt = '2026-10-26T00:00:00Z',
}) => <String, dynamic>{
  'artwork_id': id,
  'state': state,
  'blurhash': blurhash,
  'url': url,
  'expires_at': expiresAt,
};

/// Las tres formas que deben dar `null`: ausente, cadena heredada y `null`.
const List<String> _nullForms = <String>['absent', 'string', 'null'];

Map<String, dynamic> _withArtwork(
  Map<String, dynamic> base,
  String key,
  String form,
) {
  final Map<String, dynamic> copy = <String, dynamic>{...base};
  switch (form) {
    case 'absent':
      copy.remove(key);
    case 'string':
      copy[key] = 'https://old.test/cover.jpg';
    case 'null':
      copy[key] = null;
    case 'object':
      copy[key] = _artworkJson();
  }
  return copy;
}

void _expectParsed(ServerArtwork? actual) {
  expect(actual, isNotNull);
  expect(actual!.artworkId, 'art-1');
  expect(actual.state, ServerArtworkState.available);
  expect(actual.blurhash, 'LEHV6nWB2yk8');
  expect(actual.urlTemplate, 'https://m.test/art/art-1/{profile}?t=1');
  expect(actual.expiresAt, DateTime.utc(2026, 10, 26));
}

Map<String, dynamic> _albumSummary() => <String, dynamic>{
  'id': 'al-1',
  'title': 'Album',
  'release_date': '2020-05-15',
  'release_type': 'album',
  'edition': 'standard',
  'total_tracks': 3,
};

Map<String, dynamic> _albumDetail({
  required String albumDetailForm,
  required String trackForm,
  required String albumRefForm,
}) {
  Map<String, dynamic> track = <String, dynamic>{
    'id': 'track-1',
    'title': 'Track',
    'artists': <Map<String, dynamic>>[
      <String, dynamic>{
        'artist_id': 'artist-1',
        'name': 'Artist',
        'role': 'primary',
        'position': 0,
      },
    ],
    'album': _withArtwork(
      <String, dynamic>{'album_id': 'al-1', 'title': 'Album'},
      'artwork',
      albumRefForm,
    ),
    'duration_ms': 1000,
    'isrc': null,
    'variant': <String, dynamic>{
      'version_type': 'original',
      'explicitness': 'explicit',
      'version_label': null,
      'remaster_year': null,
      'is_official_audio': true,
    },
    'variant_key': 'k',
    'availability': 'metadata_only',
  };
  track = _withArtwork(track, 'artwork', trackForm);
  return _withArtwork(
    <String, dynamic>{
      'id': 'al-1',
      'title': 'Album',
      'primary_artist_id': 'artist-1',
      'primary_artist_name': 'Artist',
      'release_date': '2020-05-15',
      'release_type': 'album',
      'edition': 'standard',
      'total_tracks': 1,
      'items': <Map<String, dynamic>>[
        <String, dynamic>{
          'item_id': '1-1',
          'position': 1,
          'track': track,
          'user_state': <String, dynamic>{
            'is_liked': false,
            'in_library': false,
            'added_at': null,
          },
          'availability': 'not_available',
          'playback_state': 'idle',
          'download_progress': null,
          'pick_ref': null,
          'failure': null,
          'available_actions': <String>[],
        },
      ],
      'track_list': <String, dynamic>{
        'kind': 'album',
        'id': 'al-1',
        'supports_bulk_download': false,
        'revision': null,
      },
      'download_summary': <String, dynamic>{
        'total': 1,
        'available': 0,
        'downloading': 0,
        'queued': 0,
        'needs_pick': 0,
        'failed': 0,
        'cancelled': 0,
      },
    },
    'artwork',
    albumDetailForm,
  );
}

Map<String, dynamic> _downloadRow(Map<String, dynamic> snapshot) =>
    <String, dynamic>{
      'job_id': null,
      'track_id': null,
      'variant_key': null,
      'state': 'queued',
      'row_state': 'queued',
      'display_snapshot': <String, dynamic>{
        'title': 'T',
        'artists': <String>['A'],
        'duration': 1000,
        'thumbnail': null,
        ...snapshot,
      },
    };

DownloadListRow _rowWithArtwork(Map<String, dynamic>? artwork) =>
    DownloadListRow.fromJson(
      _downloadRow(<String, dynamic>{'artwork': ?artwork}),
    );

void main() {
  group('catálogo', () {
    test('AlbumSummaryResponse', () {
      _expectParsed(
        AlbumSummaryResponse.fromJson(
          _withArtwork(_albumSummary(), 'artwork', 'object'),
        ).artwork,
      );
      for (final String form in _nullForms) {
        final AlbumSummaryResponse parsed = AlbumSummaryResponse.fromJson(
          _withArtwork(_albumSummary(), 'artwork', form),
        );
        expect(parsed.artwork, isNull, reason: form);
        expect(parsed.title, 'Album', reason: form);
        expect(parsed.totalTracks, 3, reason: form);
      }
    });

    test(
      'AlbumPageHeader.browseId (D-261): aditivo, solo de copias y vivo',
      () {
        Map<String, dynamic> header() =>
            albumPageJson()['album'] as Map<String, dynamic>;

        expect(AlbumPageHeader.fromJson(header()).browseId, isNull);
        expect(
          AlbumPageHeader.fromJson(
            header()..['browse_id'] = 'MPREb_copy',
          ).browseId,
          'MPREb_copy',
        );
        for (final Object? absent in <Object?>[null, '', 7]) {
          final AlbumPageHeader parsed = AlbumPageHeader.fromJson(
            header()..['browse_id'] = absent,
          );
          expect(parsed.browseId, isNull, reason: '$absent');
          expect(parsed.title, 'The Razors Edge', reason: 'el resto no cambia');
        }
      },
    );

    test('AlbumPageHeader, TrackResponse y TrackAlbumRefResponse', () {
      Map<String, dynamic> headerOf(String form) => _withArtwork(
        albumPageJson()['album'] as Map<String, dynamic>,
        'artwork',
        form,
      );
      TrackListItemResponse rowOf(String trackForm, String albumRefForm) =>
          TrackListItemResponse.fromJson(
            (_albumDetail(
                          albumDetailForm: 'object',
                          trackForm: trackForm,
                          albumRefForm: albumRefForm,
                        )['items']
                        as List<dynamic>)
                    .first
                as Map<String, dynamic>,
          );

      _expectParsed(AlbumPageHeader.fromJson(headerOf('object')).artwork);
      final TrackListItemResponse present = rowOf('object', 'object');
      _expectParsed(present.track.artwork);
      _expectParsed(present.track.album!.artwork);

      for (final String form in _nullForms) {
        final AlbumPageHeader header = AlbumPageHeader.fromJson(headerOf(form));
        final TrackListItemResponse row = rowOf(form, form);
        expect(row.track.artwork, isNull, reason: form);
        expect(row.track.album!.artwork, isNull, reason: form);
        expect(header.title, 'The Razors Edge', reason: form);
        expect(row.track.title, 'Track', reason: form);
        expect(row.track.album!.title, 'Album', reason: form);
      }
    });
  });

  group('biblioteca', () {
    Map<String, dynamic> savedAlbum() => <String, dynamic>{
      'id': 'al-1',
      'title': 'Album',
      'release_date': '1990-09-24',
      'release_type': 'album',
      'total_tracks': 9,
      'primary_artist': <String, dynamic>{'id': 'a-1', 'name': 'AC/DC'},
    };

    test('SavedAlbum', () {
      _expectParsed(
        SavedAlbum.fromJson(
          _withArtwork(savedAlbum(), 'artwork', 'object'),
        ).artwork,
      );
      for (final String form in _nullForms) {
        final SavedAlbum parsed = SavedAlbum.fromJson(
          _withArtwork(savedAlbum(), 'artwork', form),
        );
        expect(parsed.artwork, isNull, reason: form);
        expect(parsed.title, 'Album', reason: form);
        expect(parsed.primaryArtist.name, 'AC/DC', reason: form);
      }
    });

    test('FollowedArtist, leído por el repositorio', () async {
      Future<FollowedArtist> read(String form) async {
        final Dio dio = Dio();
        dio.httpClientAdapter = _JsonAdapter(<String, dynamic>{
          'items': <Map<String, dynamic>>[
            <String, dynamic>{
              'followed_at': '2026-10-04T09:00:00Z',
              'artist': _withArtwork(
                <String, dynamic>{'id': 'a-1', 'name': 'AC/DC'},
                'artwork',
                form,
              ),
              'album_count': 4,
            },
          ],
          'next_cursor': '',
        });
        final result = await DioLibrarySavesRepository(
          dio,
        ).followedArtists(baseUrl: 'http://melora.test');
        return (result as LibrarySavesSuccess<LibraryPage<FollowedArtistEntry>>)
            .value
            .items
            .single
            .artist;
      }

      _expectParsed((await read('object')).artwork);
      for (final String form in _nullForms) {
        final FollowedArtist parsed = await read(form);
        expect(parsed.artwork, isNull, reason: form);
        expect(parsed.name, 'AC/DC', reason: form);
      }
    });
  });

  group('filas externas', () {
    test('ExternalTrackRow', () {
      final Map<String, dynamic> base = <String, dynamic>{
        'video_id': 'v1',
        'title': 'T',
        'artists': <String>['A'],
        'duration_ms': 1000,
      };
      _expectParsed(
        ExternalTrackRow.fromJson(
          _withArtwork(base, 'artwork', 'object'),
        ).artwork,
      );
      for (final String form in _nullForms) {
        final ExternalTrackRow parsed = ExternalTrackRow.fromJson(
          _withArtwork(base, 'artwork', form),
        );
        expect(parsed.artwork, isNull, reason: form);
        expect(parsed.title, 'T', reason: form);
        expect(parsed.durationMs, 1000, reason: form);
      }
    });

    test('ExternalArtistRow', () {
      final Map<String, dynamic> base = <String, dynamic>{
        'browse_id': 'b1',
        'name': 'N',
        'catalog_artist_id': 'c1',
      };
      _expectParsed(
        ExternalArtistRow.fromJson(
          _withArtwork(base, 'artwork', 'object'),
        ).artwork,
      );
      for (final String form in _nullForms) {
        final ExternalArtistRow parsed = ExternalArtistRow.fromJson(
          _withArtwork(base, 'artwork', form),
        );
        expect(parsed.artwork, isNull, reason: form);
        expect(parsed.catalogArtistId, 'c1', reason: form);
      }
    });

    test('ExternalAlbumRow', () {
      final Map<String, dynamic> base = <String, dynamic>{
        'browse_id': 'b1',
        'title': 'T',
        'artists': <String>['A'],
        'year': 1980,
      };
      final Map<String, dynamic> present = _withArtwork(
        base,
        'artwork',
        'object',
      );
      _expectParsed(ExternalAlbumRow.fromJson(present).artwork);
      for (final String form in _nullForms) {
        final Map<String, dynamic> json = _withArtwork(base, 'artwork', form);
        final ExternalAlbumRow row = ExternalAlbumRow.fromJson(json);
        expect(row.artwork, isNull, reason: form);
        expect(row.year, 1980, reason: form);
      }
    });

    test('ExternalArtistHeader', () {
      final Map<String, dynamic> base = <String, dynamic>{
        'browse_id': 'b1',
        'name': 'N',
        'monthly_listeners': '1M',
      };
      _expectParsed(
        ExternalArtistHeader.fromJson(
          _withArtwork(base, 'artwork', 'object'),
        ).artwork,
      );
      for (final String form in _nullForms) {
        final ExternalArtistHeader parsed = ExternalArtistHeader.fromJson(
          _withArtwork(base, 'artwork', form),
        );
        expect(parsed.artwork, isNull, reason: form);
        expect(parsed.monthlyListeners, '1M', reason: form);
      }
    });
  });

  group('descargas', () {
    test('display_snapshot.artwork se parsea y thumbnail no cambia', () {
      final DownloadDisplaySnapshot snapshot = _rowWithArtwork(
        _artworkJson(),
      ).displaySnapshot!;
      _expectParsed(snapshot.artwork);
      expect(snapshot.thumbnail, isNull);
      expect(snapshot.title, 'T');
    });

    test('ausente, cadena o null dan null', () {
      for (final Object? value in <Object?>[null, 'https://x.test/a.jpg']) {
        final DownloadDisplaySnapshot snapshot = DownloadListRow.fromJson(
          _downloadRow(<String, dynamic>{'artwork': value}),
        ).displaySnapshot!;
        expect(snapshot.artwork, isNull);
        expect(snapshot.title, 'T');
        expect(snapshot.durationMs, 1000);
      }
      expect(_rowWithArtwork(null).displaySnapshot!.artwork, isNull);
    });
  });

  group('R-M5 hasSameContentAs', () {
    test('solo cambian url y expires_at: mismo contenido', () {
      final DownloadListRow before = _rowWithArtwork(_artworkJson());
      final DownloadListRow renewed = _rowWithArtwork(
        _artworkJson(
          url: 'https://m.test/art/art-1/{profile}?t=2',
          expiresAt: '2026-10-27T00:00:00Z',
        ),
      );
      expect(before.hasSameContentAs(renewed), isTrue);
      expect(renewed.hasSameContentAs(before), isTrue);
    });

    test('cambian state, blurhash o artwork_id: contenido distinto', () {
      final DownloadListRow base = _rowWithArtwork(_artworkJson());
      for (final Map<String, dynamic> changed in <Map<String, dynamic>>[
        _artworkJson(state: 'pending'),
        _artworkJson(blurhash: 'otro'),
        _artworkJson(id: 'art-2'),
      ]) {
        expect(base.hasSameContentAs(_rowWithArtwork(changed)), isFalse);
      }
    });

    test('con y sin carátula: contenido distinto', () {
      final DownloadListRow withArtwork = _rowWithArtwork(_artworkJson());
      final DownloadListRow without = _rowWithArtwork(null);
      expect(withArtwork.hasSameContentAs(without), isFalse);
      expect(without.hasSameContentAs(withArtwork), isFalse);
      expect(without.hasSameContentAs(_rowWithArtwork(null)), isTrue);
    });
  });
}

class _JsonAdapter implements HttpClientAdapter {
  _JsonAdapter(this.body);

  final Object body;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<List<int>>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    return ResponseBody.fromString(
      jsonEncode(body),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}
