/// M10 C1: `library_saves_repository.dart` contra el contrato de
/// `m10-saves.md` §2.2. Fija lo que el cliente envía (método, ruta, `id` en la
/// query y nunca en la ruta) y cómo distingue los errores.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';

import '../../support/search_screen_fixtures.dart' show localTrackRowFixture;

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body);

  final int statusCode;
  final Object? body;

  RequestOptions? lastRequest;

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastRequest = options;
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

class _ThrowingAdapter implements HttpClientAdapter {
  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    throw DioException.connectionError(
      requestOptions: options,
      reason: 'sin conexión',
    );
  }
}

const String _base = 'http://melora.test';
const String _root = '$_base/api/v1/me/library';
const String _id = '123e4567-e89b-42d3-a456-426614174000';
const String _hostile = '../x?y#z&id=otro';

({DioLibrarySavesRepository repository, _FixedAdapter adapter}) _repo(
  int status,
  Object? body,
) {
  final _FixedAdapter adapter = _FixedAdapter(status, body);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return (repository: DioLibrarySavesRepository(dio), adapter: adapter);
}

Map<String, dynamic> _album() => <String, dynamic>{
  'id': 'al-1',
  'title': 'The Razors Edge',
  'release_date': '1990-09-24',
  'release_type': 'album',
  'total_tracks': 9,
  'artwork': null,
  'primary_artist': <String, dynamic>{'id': 'a-1', 'name': 'AC/DC'},
};

void main() {
  group('lecturas', () {
    test('summary: GET /me/library/summary y los cuatro contadores', () async {
      final r = _repo(200, <String, dynamic>{
        'liked_tracks': 12,
        'playlists': 3,
        'saved_albums': 5,
        'followed_artists': 2,
      });

      final result = await r.repository.summary(baseUrl: '$_base/');

      expect(r.adapter.lastRequest!.method, 'GET');
      expect(r.adapter.lastRequest!.uri.toString(), '$_root/summary');
      final summary = (result as LibrarySavesSuccess<LibrarySummary>).value;
      expect(summary.likedTracks, 12);
      expect(summary.playlists, 3);
      expect(summary.savedAlbums, 5);
      expect(summary.followedArtists, 2);
    });

    test(
      'likedTracks: fila común, added_at y cursor de ida y vuelta',
      () async {
        final r = _repo(200, <String, dynamic>{
          'track_list': <String, dynamic>{
            'kind': 'liked_songs',
            'id': null,
            'supports_bulk_download': false,
            'revision': null,
          },
          'items': <Map<String, dynamic>>[
            <String, dynamic>{
              'added_at': '2026-10-02T10:00:00Z',
              'row': <String, dynamic>{
                ...localTrackRowFixture(),
                'item_id': 'liked-t-1',
              },
            },
          ],
          'next_cursor': 'opaco/+=',
        });

        final first = await r.repository.likedTracks(baseUrl: _base, limit: 25);

        final RequestOptions firstRequest = r.adapter.lastRequest!;
        expect(firstRequest.method, 'GET');
        expect(firstRequest.uri.path, '/api/v1/me/library/tracks');
        expect(firstRequest.uri.queryParameters, <String, String>{
          'limit': '25',
        });
        final page =
            (first as LibrarySavesSuccess<LibraryPage<LikedTrackEntry>>).value;
        expect(page.items.single.row.itemId, 'liked-t-1');
        expect(page.items.single.addedAt, DateTime.utc(2026, 10, 2, 10));
        // El cursor se devuelve tal cual y se reenvía tal cual.
        expect(page.nextCursor, 'opaco/+=');

        await r.repository.likedTracks(baseUrl: _base, cursor: page.nextCursor);

        expect(r.adapter.lastRequest!.uri.queryParameters, <String, String>{
          'cursor': 'opaco/+=',
        });
      },
    );

    test('savedAlbums: parsea álbum, artista principal y saved_at', () async {
      final r = _repo(200, <String, dynamic>{
        'items': <Map<String, dynamic>>[
          <String, dynamic>{
            'saved_at': '2026-10-03T08:00:00Z',
            'album': _album(),
          },
        ],
        'next_cursor': null,
      });

      final result = await r.repository.savedAlbums(baseUrl: _base);

      expect(r.adapter.lastRequest!.uri.toString(), '$_root/albums');
      final page =
          (result as LibrarySavesSuccess<LibraryPage<SavedAlbumEntry>>).value;
      final SavedAlbumEntry entry = page.items.single;
      expect(entry.savedAt, DateTime.utc(2026, 10, 3, 8));
      expect(entry.album.title, 'The Razors Edge');
      expect(entry.album.releaseDate, DateTime.utc(1990, 9, 24));
      expect(entry.album.totalTracks, 9);
      expect(entry.album.primaryArtist.name, 'AC/DC');
      expect(page.nextCursor, isNull);
    });

    test('savedAlbums: browse_id aditivo, null si no viene', () async {
      final r = _repo(200, <String, dynamic>{
        'items': <Map<String, dynamic>>[
          <String, dynamic>{
            'saved_at': '2026-10-03T08:00:00Z',
            'album': <String, dynamic>{..._album(), 'browse_id': 'MPREb_x'},
          },
          <String, dynamic>{
            'saved_at': '2026-10-02T08:00:00Z',
            'album': _album(),
          },
        ],
        'next_cursor': null,
      });

      final result = await r.repository.savedAlbums(baseUrl: _base);

      final page =
          (result as LibrarySavesSuccess<LibraryPage<SavedAlbumEntry>>).value;
      expect(page.items[0].album.browseId, 'MPREb_x');
      expect(page.items[1].album.browseId, isNull);
    });

    test(
      'followedArtists: parsea artista, album_count y followed_at',
      () async {
        final r = _repo(200, <String, dynamic>{
          'items': <Map<String, dynamic>>[
            <String, dynamic>{
              'followed_at': '2026-10-04T09:00:00Z',
              'artist': <String, dynamic>{
                'id': 'a-1',
                'name': 'AC/DC',
                'artwork': null,
              },
              'album_count': 4,
            },
          ],
          'next_cursor': '',
        });

        final result = await r.repository.followedArtists(baseUrl: _base);

        expect(r.adapter.lastRequest!.uri.toString(), '$_root/artists');
        final page =
            (result as LibrarySavesSuccess<LibraryPage<FollowedArtistEntry>>)
                .value;
        expect(page.items.single.artist.name, 'AC/DC');
        expect(page.items.single.albumCount, 4);
        expect(page.items.single.followedAt, DateTime.utc(2026, 10, 4, 9));
        // Un cursor vacío es "no hay más", no un cursor.
        expect(page.nextCursor, isNull);
      },
    );

    test('likedContains: ids separados por coma en la query', () async {
      final r = _repo(200, <String, dynamic>{
        'liked': <String, dynamic>{'t-1': true, 't-2': false},
      });

      final result = await r.repository.likedContains(
        baseUrl: _base,
        trackIds: <String>['t-1', 't-2'],
      );

      final RequestOptions request = r.adapter.lastRequest!;
      expect(request.method, 'GET');
      expect(request.uri.path, '/api/v1/me/library/tracks/contains');
      expect(request.uri.queryParameters, <String, String>{'ids': 't-1,t-2'});
      expect(
        (result as LibrarySavesSuccess<Map<String, bool>>).value,
        <String, bool>{'t-1': true, 't-2': false},
      );
    });

    test('likedContains: vacío o más de 50 ids no sale al servidor', () async {
      final r = _repo(200, <String, dynamic>{'liked': <String, dynamic>{}});

      final empty = await r.repository.likedContains(
        baseUrl: _base,
        trackIds: <String>[],
      );
      final tooMany = await r.repository.likedContains(
        baseUrl: _base,
        trackIds: List<String>.generate(maxContainsIds + 1, (int i) => '$i'),
      );

      expect(r.adapter.lastRequest, isNull);
      expect(
        (empty as LibrarySavesFailure<Map<String, bool>>).code,
        LibrarySavesErrorCode.validation,
      );
      expect(
        (tooMany as LibrarySavesFailure<Map<String, bool>>).code,
        LibrarySavesErrorCode.validation,
      );
    });
  });

  group('escrituras', () {
    Future<void> expectWrite({
      required String method,
      required String entity,
      required Future<Object?> Function(DioLibrarySavesRepository r, String id)
      call,
      required int status,
      required Object? body,
    }) async {
      final r = _repo(status, body);

      await call(r.repository, _id);

      final RequestOptions request = r.adapter.lastRequest!;
      expect(request.method, method);
      expect(request.uri.path, '/api/v1/me/library/$entity');
      expect(request.uri.queryParameters, <String, String>{'id': _id});
      expect(request.data, isNull);
    }

    test(
      'PUT y DELETE de cada relación: ruta, método e id en la query',
      () async {
        await expectWrite(
          method: 'PUT',
          entity: 'tracks',
          call: (r, id) => r.likeTrack(baseUrl: _base, trackId: id),
          status: 200,
          body: <String, dynamic>{'liked_at': '2026-10-01T00:00:00Z'},
        );
        await expectWrite(
          method: 'DELETE',
          entity: 'tracks',
          call: (r, id) => r.unlikeTrack(baseUrl: _base, trackId: id),
          status: 204,
          body: null,
        );
        await expectWrite(
          method: 'PUT',
          entity: 'albums',
          call: (r, id) => r.saveAlbum(baseUrl: _base, albumId: id),
          status: 200,
          body: <String, dynamic>{'saved_at': '2026-10-01T00:00:00Z'},
        );
        await expectWrite(
          method: 'DELETE',
          entity: 'albums',
          call: (r, id) => r.unsaveAlbum(baseUrl: _base, albumId: id),
          status: 204,
          body: null,
        );
        await expectWrite(
          method: 'PUT',
          entity: 'artists',
          call: (r, id) => r.followArtist(baseUrl: _base, artistId: id),
          status: 200,
          body: <String, dynamic>{'followed_at': '2026-10-01T00:00:00Z'},
        );
        await expectWrite(
          method: 'DELETE',
          entity: 'artists',
          call: (r, id) => r.unfollowArtist(baseUrl: _base, artistId: id),
          status: 204,
          body: null,
        );
      },
    );

    test('PUT devuelve la fecha de la relación', () async {
      final r = _repo(200, <String, dynamic>{
        'liked_at': '2026-10-01T12:30:00Z',
      });

      final result = await r.repository.likeTrack(baseUrl: _base, trackId: _id);

      expect(
        (result as LibrarySavesSuccess<DateTime>).value,
        DateTime.utc(2026, 10, 1, 12, 30),
      );
    });

    test('DELETE 204 es éxito', () async {
      final r = _repo(204, null);

      final result = await r.repository.unfollowArtist(
        baseUrl: _base,
        artistId: _id,
      );

      expect(result, isA<LibrarySavesSuccess<void>>());
    });

    test(
      'un id hostil viaja codificado en la query y no toca la ruta',
      () async {
        Future<RequestOptions> requestOf(
          Future<Object?> Function(DioLibrarySavesRepository r) call,
        ) async {
          final r = _repo(200, <String, dynamic>{
            'liked_at': '2026-10-01T00:00:00Z',
            'saved_at': '2026-10-01T00:00:00Z',
            'followed_at': '2026-10-01T00:00:00Z',
          });
          await call(r.repository);
          return r.adapter.lastRequest!;
        }

        final List<RequestOptions> requests = <RequestOptions>[
          await requestOf(
            (r) => r.likeTrack(baseUrl: _base, trackId: _hostile),
          ),
          await requestOf(
            (r) => r.unlikeTrack(baseUrl: _base, trackId: _hostile),
          ),
          await requestOf(
            (r) => r.saveAlbum(baseUrl: _base, albumId: _hostile),
          ),
          await requestOf(
            (r) => r.unsaveAlbum(baseUrl: _base, albumId: _hostile),
          ),
          await requestOf(
            (r) => r.followArtist(baseUrl: _base, artistId: _hostile),
          ),
          await requestOf(
            (r) => r.unfollowArtist(baseUrl: _base, artistId: _hostile),
          ),
        ];

        for (final RequestOptions request in requests) {
          expect(request.uri.hasFragment, isFalse);
          expect(
            request.uri.path,
            matches(RegExp(r'^/api/v1/me/library/(tracks|albums|artists)$')),
          );
          expect(request.uri.queryParametersAll['id'], <String>[_hostile]);
          expect(request.uri.toString(), isNot(contains(_hostile)));
        }
      },
    );
  });

  group('errores', () {
    Future<LibrarySavesErrorCode> codeOfStatus(int status) async {
      final r = _repo(status, <String, dynamic>{'code': 'x'});
      // El Dio de la prueba rechaza lo que no es 2xx, como el de sesión.
      final result = await r.repository.likeTrack(baseUrl: _base, trackId: _id);
      return (result as LibrarySavesFailure<DateTime>).code;
    }

    test('403, 404, 422 y 429 tienen su código', () async {
      expect(await codeOfStatus(403), LibrarySavesErrorCode.forbidden);
      expect(await codeOfStatus(404), LibrarySavesErrorCode.notFound);
      expect(await codeOfStatus(422), LibrarySavesErrorCode.validation);
      expect(await codeOfStatus(429), LibrarySavesErrorCode.rateLimited);
    });

    test('413 y 5xx son inesperados, no red', () async {
      expect(await codeOfStatus(413), LibrarySavesErrorCode.unexpected);
      expect(await codeOfStatus(500), LibrarySavesErrorCode.unexpected);
      expect(await codeOfStatus(503), LibrarySavesErrorCode.unexpected);
    });

    test('404 de PUT y error de red se distinguen', () async {
      final notFound = await _repo(404, <String, dynamic>{
        'code': 'library.track_not_found',
      }).repository.likeTrack(baseUrl: _base, trackId: _id);
      final Dio dio = Dio()..httpClientAdapter = _ThrowingAdapter();
      final offline = await DioLibrarySavesRepository(
        dio,
      ).likeTrack(baseUrl: _base, trackId: _id);

      expect(
        (notFound as LibrarySavesFailure<DateTime>).code,
        LibrarySavesErrorCode.notFound,
      );
      expect(
        (offline as LibrarySavesFailure<DateTime>).code,
        LibrarySavesErrorCode.network,
      );
    });

    test('sin respuesta es red también en DELETE y en lecturas', () async {
      final repository = DioLibrarySavesRepository(
        Dio()..httpClientAdapter = _ThrowingAdapter(),
      );

      expect(
        (await repository.unlikeTrack(baseUrl: _base, trackId: _id)
                as LibrarySavesFailure<void>)
            .code,
        LibrarySavesErrorCode.network,
      );
      expect(
        (await repository.summary(baseUrl: _base)
                as LibrarySavesFailure<LibrarySummary>)
            .code,
        LibrarySavesErrorCode.network,
      );
    });

    test('un 404 de DELETE es notFound, no éxito', () async {
      final result = await _repo(
        404,
        <String, dynamic>{},
      ).repository.unsaveAlbum(baseUrl: _base, albumId: _id);

      expect(
        (result as LibrarySavesFailure<void>).code,
        LibrarySavesErrorCode.notFound,
      );
    });

    test(
      'cuerpos que no encajan con el contrato dan invalidResponse',
      () async {
        Future<LibrarySavesErrorCode> codeOf(
          Object? body,
          Future<LibrarySavesResult<Object?>> Function(
            DioLibrarySavesRepository r,
          )
          call,
        ) async {
          final result = await call(_repo(200, body).repository);
          return (result as LibrarySavesFailure<Object?>).code;
        }

        // Cuerpo que no es objeto.
        expect(
          await codeOf(<dynamic>[], (r) => r.summary(baseUrl: _base)),
          LibrarySavesErrorCode.invalidResponse,
        );
        // Falta un contador.
        expect(
          await codeOf(<String, dynamic>{
            'liked_tracks': 1,
          }, (r) => r.summary(baseUrl: _base)),
          LibrarySavesErrorCode.invalidResponse,
        );
        // Falta items.
        expect(
          await codeOf(<String, dynamic>{
            'next_cursor': null,
          }, (r) => r.savedAlbums(baseUrl: _base)),
          LibrarySavesErrorCode.invalidResponse,
        );
        // Una fila rota hace fallar la página entera, no deja un hueco.
        expect(
          await codeOf(<String, dynamic>{
            'items': <dynamic>[
              <String, dynamic>{'followed_at': 'no-es-fecha'},
            ],
          }, (r) => r.followedArtists(baseUrl: _base)),
          LibrarySavesErrorCode.invalidResponse,
        );
        // Fecha ilegible en la respuesta del PUT.
        expect(
          await codeOf(<String, dynamic>{
            'liked_at': 'ayer',
          }, (r) => r.likeTrack(baseUrl: _base, trackId: _id)),
          LibrarySavesErrorCode.invalidResponse,
        );
        // `contains` con un valor que no es bool.
        expect(
          await codeOf(<String, dynamic>{
            'liked': <String, dynamic>{'t-1': 'sí'},
          }, (r) => r.likedContains(baseUrl: _base, trackIds: <String>['t-1'])),
          LibrarySavesErrorCode.invalidResponse,
        );
      },
    );
  });

  group('externos (M10 C17)', () {
    const String browseId = 'UCexternal_123-abc';

    test('summary: followed_external_artists, 0 si no viene', () async {
      final base = <String, dynamic>{
        'liked_tracks': 1,
        'playlists': 2,
        'saved_albums': 3,
        'followed_artists': 4,
      };
      final withField = await _repo(200, <String, dynamic>{
        ...base,
        'followed_external_artists': 7,
      }).repository.summary(baseUrl: _base);
      final without = await _repo(200, base).repository.summary(baseUrl: _base);

      expect(
        (withField as LibrarySavesSuccess<LibrarySummary>)
            .value
            .followedExternalArtists,
        7,
      );
      expect(
        (without as LibrarySavesSuccess<LibrarySummary>)
            .value
            .followedExternalArtists,
        0,
      );
    });

    test('follow: PUT con browse_id en la query, nunca en la ruta', () async {
      final r = _repo(200, <String, dynamic>{
        'followed_at': '2026-10-02T10:00:00Z',
      });

      final result = await r.repository.followExternalArtist(
        baseUrl: _base,
        browseId: _hostile,
      );

      expect(r.adapter.lastRequest!.method, 'PUT');
      expect(r.adapter.lastRequest!.path, '$_root/external-artists');
      expect(r.adapter.lastRequest!.queryParameters, <String, dynamic>{
        'browse_id': _hostile,
      });
      expect(
        (result as LibrarySavesSuccess<DateTime>).value,
        DateTime.utc(2026, 10, 2, 10),
      );
    });

    test('unfollow: DELETE con browse_id, 204 es exito', () async {
      final r = _repo(204, null);

      final result = await r.repository.unfollowExternalArtist(
        baseUrl: _base,
        browseId: browseId,
      );

      expect(r.adapter.lastRequest!.method, 'DELETE');
      expect(r.adapter.lastRequest!.path, '$_root/external-artists');
      expect(r.adapter.lastRequest!.queryParameters, <String, dynamic>{
        'browse_id': browseId,
      });
      expect(result, isA<LibrarySavesSuccess<void>>());
    });

    test(
      'followedExternalArtists: filas, catalog_artist_id y cursor',
      () async {
        final r = _repo(200, <String, dynamic>{
          'items': <Map<String, dynamic>>[
            <String, dynamic>{
              'followed_at': '2026-10-02T10:00:00Z',
              'artist': <String, dynamic>{
                'provider': 'youtube_music',
                'browse_id': browseId,
                'name': 'Avantasia',
                'catalog_artist_id': null,
              },
            },
            <String, dynamic>{
              'followed_at': '2026-10-01T10:00:00Z',
              'artist': <String, dynamic>{
                'provider': 'youtube_music',
                'browse_id': 'UCotro',
                'name': 'AC/DC',
                'catalog_artist_id': _id,
              },
            },
          ],
          'next_cursor': 'opaco/+=',
        });

        final result = await r.repository.followedExternalArtists(
          baseUrl: _base,
          cursor: 'c0',
          limit: 25,
        );

        expect(r.adapter.lastRequest!.method, 'GET');
        expect(r.adapter.lastRequest!.path, '$_root/external-artists');
        expect(r.adapter.lastRequest!.queryParameters, <String, dynamic>{
          'cursor': 'c0',
          'limit': 25,
        });
        final page =
            (result
                    as LibrarySavesSuccess<
                      LibraryPage<ExternalFollowedArtistEntry>
                    >)
                .value;
        expect(page.nextCursor, 'opaco/+=');
        expect(page.items.first.followedAt, DateTime.utc(2026, 10, 2, 10));
        expect(page.items.first.artist.provider, 'youtube_music');
        expect(page.items.first.artist.browseId, browseId);
        expect(page.items.first.artist.name, 'Avantasia');
        expect(page.items.first.artist.catalogArtistId, isNull);
        expect(page.items.last.artist.catalogArtistId, _id);
      },
    );

    test('followedExternalArtists: fila rota es invalidResponse', () async {
      final result = await _repo(200, <String, dynamic>{
        'items': <dynamic>[
          <String, dynamic>{
            'followed_at': '2026-10-02T10:00:00Z',
            'artist': <String, dynamic>{'provider': 'youtube_music'},
          },
        ],
      }).repository.followedExternalArtists(baseUrl: _base);

      expect(
        (result as LibrarySavesFailure<Object?>).code,
        LibrarySavesErrorCode.invalidResponse,
      );
    });

    test('summary: saved_external_albums, 0 si no viene', () async {
      final base = <String, dynamic>{
        'liked_tracks': 1,
        'playlists': 2,
        'saved_albums': 3,
        'followed_artists': 4,
      };
      final withField = await _repo(200, <String, dynamic>{
        ...base,
        'saved_external_albums': 6,
      }).repository.summary(baseUrl: _base);
      final without = await _repo(200, base).repository.summary(baseUrl: _base);

      expect(
        (withField as LibrarySavesSuccess<LibrarySummary>)
            .value
            .savedExternalAlbums,
        6,
      );
      expect(
        (without as LibrarySavesSuccess<LibrarySummary>)
            .value
            .savedExternalAlbums,
        0,
      );
    });

    test('saveExternalAlbum: PUT /external-albums con browse_id', () async {
      final r = _repo(200, <String, dynamic>{
        'saved_at': '2026-10-02T10:00:00Z',
      });

      final result = await r.repository.saveExternalAlbum(
        baseUrl: _base,
        browseId: _hostile,
      );

      expect(r.adapter.lastRequest!.method, 'PUT');
      expect(r.adapter.lastRequest!.path, '$_root/external-albums');
      expect(r.adapter.lastRequest!.queryParameters, <String, dynamic>{
        'browse_id': _hostile,
      });
      expect(
        (result as LibrarySavesSuccess<DateTime>).value,
        DateTime.utc(2026, 10, 2, 10),
      );
    });

    test('unsaveExternalAlbum: DELETE con browse_id, 204 es exito', () async {
      final r = _repo(204, null);

      final result = await r.repository.unsaveExternalAlbum(
        baseUrl: _base,
        browseId: browseId,
      );

      expect(r.adapter.lastRequest!.method, 'DELETE');
      expect(r.adapter.lastRequest!.path, '$_root/external-albums');
      expect(r.adapter.lastRequest!.queryParameters, <String, dynamic>{
        'browse_id': browseId,
      });
      expect(result, isA<LibrarySavesSuccess<void>>());
    });

    test('savedExternalAlbums: filas, artist_name nulo y cursor', () async {
      final r = _repo(200, <String, dynamic>{
        'items': <Map<String, dynamic>>[
          <String, dynamic>{
            'saved_at': '2026-10-02T10:00:00Z',
            'album': <String, dynamic>{
              'provider': 'youtube_music',
              'browse_id': 'MPREb_1',
              'title': 'The Razors Edge',
              'artist_name': 'AC/DC',
            },
          },
          <String, dynamic>{
            'saved_at': '2026-10-01T10:00:00Z',
            'album': <String, dynamic>{
              'provider': 'youtube_music',
              'browse_id': 'MPREb_2',
              'title': 'Sin artista',
              'artist_name': null,
            },
          },
        ],
        'next_cursor': 'opaco/+=',
      });

      final result = await r.repository.savedExternalAlbums(
        baseUrl: _base,
        cursor: 'c0',
        limit: 25,
      );

      expect(r.adapter.lastRequest!.method, 'GET');
      expect(r.adapter.lastRequest!.path, '$_root/external-albums');
      expect(r.adapter.lastRequest!.queryParameters, <String, dynamic>{
        'cursor': 'c0',
        'limit': 25,
      });
      final page =
          (result as LibrarySavesSuccess<LibraryPage<ExternalSavedAlbumEntry>>)
              .value;
      expect(page.nextCursor, 'opaco/+=');
      expect(page.items.first.savedAt, DateTime.utc(2026, 10, 2, 10));
      expect(page.items.first.album.provider, 'youtube_music');
      expect(page.items.first.album.browseId, 'MPREb_1');
      expect(page.items.first.album.title, 'The Razors Edge');
      expect(page.items.first.album.artistName, 'AC/DC');
      expect(page.items.last.album.artistName, isNull);
    });

    test('savedExternalAlbums: fila sin titulo es invalidResponse', () async {
      final result = await _repo(200, <String, dynamic>{
        'items': <dynamic>[
          <String, dynamic>{
            'saved_at': '2026-10-02T10:00:00Z',
            'album': <String, dynamic>{
              'provider': 'youtube_music',
              'browse_id': 'MPREb_1',
            },
          },
        ],
      }).repository.savedExternalAlbums(baseUrl: _base);

      expect(
        (result as LibrarySavesFailure<Object?>).code,
        LibrarySavesErrorCode.invalidResponse,
      );
    });

    test('errores tipados del seguimiento y del guardado', () async {
      Future<LibrarySavesErrorCode> saveError(int status, String code) async {
        final result = await _repo(status, <String, dynamic>{
          'code': code,
        }).repository.saveExternalAlbum(baseUrl: _base, browseId: browseId);
        return (result as LibrarySavesFailure<Object?>).code;
      }

      Future<LibrarySavesErrorCode> followError(int status, String code) async {
        final result = await _repo(status, <String, dynamic>{
          'code': code,
        }).repository.followExternalArtist(baseUrl: _base, browseId: browseId);
        return (result as LibrarySavesFailure<Object?>).code;
      }

      expect(await followError(404, 'x'), LibrarySavesErrorCode.notFound);
      expect(
        await followError(429, 'external.rate_limited'),
        LibrarySavesErrorCode.providerRateLimited,
      );
      expect(
        await followError(503, 'provider_unavailable'),
        LibrarySavesErrorCode.providerUnavailable,
      );
      expect(
        await followError(403, 'forbidden'),
        LibrarySavesErrorCode.forbidden,
      );
      // 429 del limitador de escritura de Melora: no es el del proveedor.
      expect(
        await followError(429, 'rate_limited'),
        LibrarySavesErrorCode.rateLimited,
      );
      expect(await saveError(404, 'x'), LibrarySavesErrorCode.notFound);
      expect(
        await saveError(429, 'external.rate_limited'),
        LibrarySavesErrorCode.providerRateLimited,
      );
      expect(
        await saveError(503, 'provider_unavailable'),
        LibrarySavesErrorCode.providerUnavailable,
      );
      expect(
        await saveError(403, 'forbidden'),
        LibrarySavesErrorCode.forbidden,
      );
      expect(
        await saveError(422, 'validation'),
        LibrarySavesErrorCode.validation,
      );
      // 503 de la base de datos, no del proveedor.
      expect(
        await saveError(503, 'unavailable'),
        LibrarySavesErrorCode.unexpected,
      );
    });

    test('guardar un album externo: codigos de la copia al catalogo', () async {
      Future<LibrarySavesErrorCode> saveError(int status, String code) async {
        final result = await _repo(status, <String, dynamic>{
          'code': code,
          'limit': 20,
        }).repository.saveExternalAlbum(baseUrl: _base, browseId: browseId);
        return (result as LibrarySavesFailure<Object?>).code;
      }

      expect(
        await saveError(429, 'catalog.album_import_daily_cap'),
        LibrarySavesErrorCode.importCapReached,
      );
      expect(
        await saveError(422, 'library.album_not_importable'),
        LibrarySavesErrorCode.notImportable,
      );
      expect(await saveError(404, 'not_found'), LibrarySavesErrorCode.notFound);
      expect(
        await saveError(403, 'forbidden'),
        LibrarySavesErrorCode.forbidden,
      );
    });

    test('guardar un album externo: el 200 con album_id sigue valiendo', () async {
      final result = await _repo(200, <String, dynamic>{
        'saved_at': '2026-10-02T10:00:00Z',
        'album_id': '5f0c1c1e-0000-4000-8000-000000000001',
      }).repository.saveExternalAlbum(baseUrl: _base, browseId: browseId);

      expect(
        (result as LibrarySavesSuccess<DateTime>).value,
        DateTime.utc(2026, 10, 2, 10),
      );
    });

    test('unfollow 404 y sin conexion', () async {
      final notFound = await _repo(
        404,
        <String, dynamic>{},
      ).repository.unfollowExternalArtist(baseUrl: _base, browseId: browseId);
      expect(
        (notFound as LibrarySavesFailure<void>).code,
        LibrarySavesErrorCode.notFound,
      );

      final offline = await DioLibrarySavesRepository(
        Dio()..httpClientAdapter = _ThrowingAdapter(),
      ).saveExternalAlbum(baseUrl: _base, browseId: browseId);
      expect(
        (offline as LibrarySavesFailure<Object?>).code,
        LibrarySavesErrorCode.network,
      );
    });
  });
}
