/// M20 C2: `spotify_imports_repository.dart` y los campos nuevos del detalle de
/// playlist contra `m20-spotify-import.md` §1.2-§1.8.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/spotify_imports_repository.dart';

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
      jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

const String _base = 'http://melora.test';
const String _root = '$_base/api/v1/me/spotify-imports';
const String _id = '123e4567-e89b-42d3-a456-426614174000';

Dio _dio(_FixedAdapter adapter) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return dio;
}

Map<String, dynamic> _summaryJson() => <String, dynamic>{
  'id': _id,
  'name': 'All Out 80s',
  'description': null,
  'track_count': 120,
  'created_at': '2026-10-01T10:00:00Z',
  'updated_at': '2026-10-02T10:00:00Z',
  'revision': 3,
};

Map<String, dynamic> _importJson({
  String state = 'resolving',
  String? failureClass,
}) => <String, dynamic>{
  'id': 'imp-1',
  'state': state,
  'failure_class': failureClass,
  'spotify_id': '37i9dQZF1DX4UtSsGT1Sbe',
  'spotify_url': 'https://open.spotify.com/playlist/37i9dQZF1DX4UtSsGT1Sbe',
  'playlist_id': _id,
  'name': 'All Out 80s',
  'download_requested': true,
  'bulk_id': null,
  'is_personalized_mix': false,
  'counts': <String, dynamic>{
    'total': 150,
    'skipped_local': 1,
    'skipped_episode': 2,
    'matched': 120,
    'already_on_server': 40,
    'downloaded': 30,
    'pending': 12,
    'needs_pick': 10,
    'not_found': 8,
    'download_failed': 2,
  },
  'paused_until': '2026-10-30T00:00:00Z',
  'created_at': '2026-10-29T10:00:00Z',
  'finished_at': null,
};

Map<String, dynamic> _detailBody(
  Map<String, dynamic> extra,
) => <String, dynamic>{
  'playlist': <String, dynamic>{..._summaryJson(), 'total_duration_ms': 5000},
  'track_list': <String, dynamic>{'kind': 'playlist', 'id': _id},
  'items': <dynamic>[],
  ...extra,
};

Future<PlaylistDetail> _getDetail(Map<String, dynamic> body) async {
  final DioPlaylistsRepository repository = DioPlaylistsRepository(
    _dio(_FixedAdapter(200, body)),
  );
  final PlaylistsResult<PlaylistDetail> result = await repository.get(
    baseUrl: _base,
    playlistId: _id,
  );
  return (result as PlaylistsSuccess<PlaylistDetail>).value;
}

SpotifyImportErrorCode _codeOf(SpotifyImportResult<Object?> result) =>
    (result as SpotifyImportFailureResult<Object?>).code;

void main() {
  group('detalle de playlist (m20 §1.5)', () {
    test(
      'lee origin, unresolved_count, unresolved_items y active_import',
      () async {
        final PlaylistDetail detail = await _getDetail(
          _detailBody(<String, dynamic>{
            'playlist': <String, dynamic>{
              ..._summaryJson(),
              'total_duration_ms': 5000,
              'unresolved_count': 3,
              'origin': <String, dynamic>{
                'provider': 'spotify',
                'url': 'https://open.spotify.com/playlist/abc',
                'imported_at': '2026-10-29T10:00:00Z',
              },
            },
            'unresolved_items': <dynamic>[
              <String, dynamic>{
                'item_id': 'u1',
                'added_at': '2026-10-29T10:00:00Z',
                'position': 3,
                'resolution_id': 'r1',
                'status': 'needs_pick',
                'title': 'Tema',
                'artists': <String>['A', 'B'],
                'album': null,
                'duration_ms': 215000,
                'campo_futuro': 1,
              },
              <String, dynamic>{
                'item_id': 'u2',
                'added_at': '2026-10-29T10:00:00Z',
                'position': 5,
                'resolution_id': 'r2',
                'status': 'estado_nuevo',
                'title': 'Otro',
                'artists': <String>[],
              },
            ],
            'active_import': <String, dynamic>{
              'id': 'imp-1',
              'state': 'resolving',
              'pending': 12,
              'total': 150,
            },
          }),
        );

        expect(detail.summary.trackCount, 120);
        expect(detail.summary.unresolvedCount, 3);
        expect(detail.summary.origin!.provider, 'spotify');
        expect(detail.summary.origin!.url, endsWith('/playlist/abc'));
        expect(detail.unresolvedItems, hasLength(2));
        final UnresolvedPlaylistItem first = detail.unresolvedItems.first;
        expect(first.position, 3);
        expect(first.status, UnresolvedStatus.needsPick);
        expect(first.artists, <String>['A', 'B']);
        expect(first.durationMs, 215000);
        expect(detail.unresolvedItems.last.status, UnresolvedStatus.notFound);
        expect(detail.activeImport!.pending, 12);
        expect(detail.activeImport!.total, 150);
      },
    );

    test(
      'sin unresolved_items, origin ni active_import sigue parseando',
      () async {
        final PlaylistDetail detail = await _getDetail(_detailBody(const {}));

        expect(detail.unresolvedItems, isEmpty);
        expect(detail.activeImport, isNull);
        expect(detail.summary.origin, isNull);
        expect(detail.summary.unresolvedCount, 0);
        expect(detail.totalDurationMs, 5000);
      },
    );

    test('origin incompleto o active_import nulo no rompen', () async {
      final PlaylistDetail detail = await _getDetail(
        _detailBody(<String, dynamic>{
          'playlist': <String, dynamic>{
            ..._summaryJson(),
            'total_duration_ms': 5000,
            'origin': <String, dynamic>{'provider': 'spotify'},
          },
          'active_import': null,
        }),
      );

      expect(detail.summary.origin, isNull);
      expect(detail.activeImport, isNull);
    });

    test('copyWith propaga los campos nuevos', () async {
      final PlaylistDetail detail = await _getDetail(
        _detailBody(<String, dynamic>{
          'playlist': <String, dynamic>{
            ..._summaryJson(),
            'total_duration_ms': 5000,
            'unresolved_count': 1,
            'origin': <String, dynamic>{
              'provider': 'spotify',
              'url': 'https://open.spotify.com/playlist/abc',
              'imported_at': '2026-10-29T10:00:00Z',
            },
          },
          'unresolved_items': <dynamic>[
            <String, dynamic>{
              'item_id': 'u1',
              'added_at': '2026-10-29T10:00:00Z',
              'position': 1,
              'resolution_id': 'r1',
              'status': 'pending',
              'title': 'T',
              'artists': <String>[],
            },
          ],
          'active_import': <String, dynamic>{
            'id': 'i',
            'state': 'reading',
            'pending': 0,
          },
        }),
      );

      final PlaylistDetail copy = detail.copyWith(
        summary: detail.summary.copyWith(trackCount: 119, revision: 4),
      );

      expect(copy.summary.trackCount, 119);
      expect(copy.summary.unresolvedCount, 1);
      expect(copy.summary.origin, isNotNull);
      expect(copy.unresolvedItems, hasLength(1));
      expect(copy.activeImport, isNotNull);
    });
  });

  group('plazos de lectura', () {
    Dio dioWithDefault(_FixedAdapter adapter) {
      final Dio dio = _dio(adapter);
      dio.options.receiveTimeout = const Duration(seconds: 8);
      return dio;
    }

    test('linkTrack, linkAlbum y preview llevan su plazo largo', () async {
      final _FixedAdapter track = _FixedAdapter(200, <String, dynamic>{
        'outcome': 'pick',
        'resolution_id': 'r1',
      });
      await DioSpotifyImportsRepository(
        dioWithDefault(track),
      ).linkTrack(baseUrl: _base, url: 'u');
      expect(
        track.lastRequest!.receiveTimeout,
        kSpotifyTrackLinkReceiveTimeout,
      );

      final _FixedAdapter album = _FixedAdapter(200, <String, dynamic>{
        'outcome': 'saved',
        'album_ref': 'a1',
      });
      await DioSpotifyImportsRepository(
        dioWithDefault(album),
      ).linkAlbum(baseUrl: _base, url: 'u');
      expect(
        album.lastRequest!.receiveTimeout,
        kSpotifyAlbumLinkReceiveTimeout,
      );

      final _FixedAdapter preview = _FixedAdapter(200, <String, dynamic>{});
      await DioSpotifyImportsRepository(
        dioWithDefault(preview),
      ).preview(baseUrl: _base, url: 'u');
      expect(
        preview.lastRequest!.receiveTimeout,
        kSpotifyPreviewReceiveTimeout,
      );
    });

    test('create, get y listActive conservan el plazo de 8 s', () async {
      const Duration eight = Duration(seconds: 8);
      final _FixedAdapter adapter = _FixedAdapter(200, <String, dynamic>{});
      final DioSpotifyImportsRepository repo = DioSpotifyImportsRepository(
        dioWithDefault(adapter),
      );
      await repo.create(baseUrl: _base, url: 'u', download: false);
      expect(adapter.lastRequest!.receiveTimeout, eight);
      await repo.get(baseUrl: _base, importId: 'x');
      expect(adapter.lastRequest!.receiveTimeout, eight);
      await repo.listActive(baseUrl: _base);
      expect(adapter.lastRequest!.receiveTimeout, eight);
    });
  });

  group('importaciones', () {
    test('preview: POST con la url y parsea el cuerpo de §1.2', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, <String, dynamic>{
        'kind': 'playlist',
        'spotify_id': '37i9dQZF1DX4UtSsGT1Sbe',
        'name': 'All Out 80s',
        'name_truncated': true,
        'description': null,
        'description_truncated': false,
        'owner_name': 'Spotify',
        'total': 150,
        'skipped_local': 1,
        'skipped_episode': 0,
        'is_personalized_mix': true,
        'sample': <dynamic>[
          <String, dynamic>{
            'title': 'Tema',
            'artists': <String>['A'],
            'duration_ms': 215000,
          },
        ],
        'already_imported': <dynamic>[
          <String, dynamic>{
            'playlist_id': 'p1',
            'name': 'Copia',
            'imported_at': '2026-10-01T10:00:00Z',
          },
        ],
        'can_download': true,
        'campo_futuro': <String, dynamic>{},
      });
      final DioSpotifyImportsRepository repository =
          DioSpotifyImportsRepository(_dio(adapter));

      final result = await repository.preview(
        baseUrl: '$_base/',
        url: 'https://open.spotify.com/playlist/x',
      );

      expect(adapter.lastRequest!.method, 'POST');
      expect(adapter.lastRequest!.uri.toString(), '$_root/preview');
      expect(adapter.lastRequest!.data, <String, Object?>{
        'url': 'https://open.spotify.com/playlist/x',
      });
      final SpotifyImportPreview preview =
          (result as SpotifyImportSuccess<SpotifyImportPreview>).value;
      expect(preview.name, 'All Out 80s');
      expect(preview.nameTruncated, isTrue);
      expect(preview.isPersonalizedMix, isTrue);
      expect(preview.total, 150);
      expect(preview.sample.single.durationMs, 215000);
      expect(preview.alreadyImported.single.playlistId, 'p1');
      expect(preview.canDownload, isTrue);
    });

    test('create: envía download y allow_duplicate y parsea counts', () async {
      final _FixedAdapter adapter = _FixedAdapter(202, _importJson());
      final DioSpotifyImportsRepository repository =
          DioSpotifyImportsRepository(_dio(adapter));

      final result = await repository.create(
        baseUrl: _base,
        url: 'spotify:playlist:x',
        download: true,
        allowDuplicate: true,
      );

      expect(adapter.lastRequest!.uri.toString(), _root);
      expect(adapter.lastRequest!.data, <String, Object?>{
        'url': 'spotify:playlist:x',
        'download': true,
        'allow_duplicate': true,
      });
      final SpotifyImport job =
          (result as SpotifyImportSuccess<SpotifyImport>).value;
      expect(job.state, SpotifyImportState.resolving);
      expect(job.state.isActive, isTrue);
      expect(job.counts.total, 150);
      expect(job.counts.needsPick, 10);
      expect(job.counts.downloadFailed, 2);
      expect(job.pausedUntil, DateTime.utc(2026, 10, 30));
      expect(job.finishedAt, isNull);
    });

    test('get: failure_class conocida y desconocida', () async {
      final SpotifyImport known =
          ((await DioSpotifyImportsRepository(
                    _dio(
                      _FixedAdapter(
                        200,
                        _importJson(
                          state: 'failed',
                          failureClass: 'incomplete',
                        ),
                      ),
                    ),
                  ).get(baseUrl: _base, importId: 'a/b'))
                  as SpotifyImportSuccess<SpotifyImport>)
              .value;
      final SpotifyImport unknown =
          ((await DioSpotifyImportsRepository(
                    _dio(
                      _FixedAdapter(
                        200,
                        _importJson(state: 'failed', failureClass: 'rara'),
                      ),
                    ),
                  ).get(baseUrl: _base, importId: 'x'))
                  as SpotifyImportSuccess<SpotifyImport>)
              .value;

      expect(known.failureClass, SpotifyImportFailure.incomplete);
      expect(unknown.failureClass, SpotifyImportFailure.unavailable);
    });

    test('get: el id se codifica en la ruta', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, _importJson());
      await DioSpotifyImportsRepository(
        _dio(adapter),
      ).get(baseUrl: _base, importId: 'a/b?c');

      expect(adapter.lastRequest!.uri.toString(), '$_root/a%2Fb%3Fc');
    });

    test(
      'get: un state desconocido es unknown y cuenta como en curso',
      () async {
        final result = await DioSpotifyImportsRepository(
          _dio(_FixedAdapter(200, _importJson(state: 'rara'))),
        ).get(baseUrl: _base, importId: 'x');

        final SpotifyImport job =
            (result as SpotifyImportSuccess<SpotifyImport>).value;
        expect(job.state, SpotifyImportState.unknown);
        expect(job.state.isActive, isTrue);
      },
    );

    test(
      'listActive: una fila con state desconocido no tumba la lista',
      () async {
        final result = await DioSpotifyImportsRepository(
          _dio(
            _FixedAdapter(200, <String, dynamic>{
              'items': <dynamic>[_importJson(), _importJson(state: 'rara')],
            }),
          ),
        ).listActive(baseUrl: _base);

        final List<SpotifyImport> items =
            (result as SpotifyImportSuccess<List<SpotifyImport>>).value;
        expect(items, hasLength(2));
        expect(items.last.state, SpotifyImportState.unknown);
      },
    );

    test('listActive: GET ?active=true', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, <String, dynamic>{
        'items': <dynamic>[_importJson(), _importJson(state: 'reading')],
      });

      final result = await DioSpotifyImportsRepository(
        _dio(adapter),
      ).listActive(baseUrl: _base);

      expect(adapter.lastRequest!.uri.toString(), '$_root?active=true');
      expect(
        (result as SpotifyImportSuccess<List<SpotifyImport>>).value,
        hasLength(2),
      );
    });

    test('linkAlbum: saved y choose se distinguen por outcome', () async {
      final saved = await DioSpotifyImportsRepository(
        _dio(
          _FixedAdapter(200, <String, dynamic>{
            'outcome': 'saved',
            'album_ref': 'ytm:MPREb_1',
          }),
        ),
      ).linkAlbum(baseUrl: _base, url: 'u');
      final choose = await DioSpotifyImportsRepository(
        _dio(
          _FixedAdapter(200, <String, dynamic>{
            'outcome': 'choose',
            'album_ref': 'ytm:no-debe-importar',
            'candidates': <dynamic>[
              <String, dynamic>{
                'browse_id': 'MPREb_2',
                'title': 'Disco',
                'artists': <String>['A'],
                'year': 1984,
                'track_count': 10,
                'artwork': null,
              },
            ],
          }),
        ),
      ).linkAlbum(baseUrl: _base, url: 'u');

      expect(
        ((saved as SpotifyImportSuccess<SpotifyAlbumLinkOutcome>).value
                as SpotifyAlbumSaved)
            .albumRef,
        'ytm:MPREb_1',
      );
      final SpotifyAlbumChoose picked =
          (choose as SpotifyImportSuccess<SpotifyAlbumLinkOutcome>).value
              as SpotifyAlbumChoose;
      expect(picked.candidates.single.browseId, 'MPREb_2');
      expect(picked.candidates.single.year, 1984);
    });

    test('linkTrack: pick; un outcome desconocido es inválido', () async {
      final pick = await DioSpotifyImportsRepository(
        _dio(
          _FixedAdapter(200, <String, dynamic>{
            'outcome': 'pick',
            'resolution_id': 'r1',
          }),
        ),
      ).linkTrack(baseUrl: _base, url: 'u');
      final unknown = await DioSpotifyImportsRepository(
        _dio(_FixedAdapter(200, <String, dynamic>{'outcome': 'otro'})),
      ).linkTrack(baseUrl: _base, url: 'u');

      expect(
        ((pick as SpotifyImportSuccess<SpotifyTrackLinkOutcome>).value
                as SpotifyTrackPick)
            .resolutionId,
        'r1',
      );
      expect(_codeOf(unknown), SpotifyImportErrorCode.invalidResponse);
    });

    group('errores (§1.8)', () {
      Future<SpotifyImportFailureResult<SpotifyImport>> failing(
        int status,
        Map<String, dynamic> body,
      ) async {
        return await DioSpotifyImportsRepository(
              _dio(_FixedAdapter(status, body)),
            ).create(baseUrl: _base, url: 'u', download: false)
            as SpotifyImportFailureResult<SpotifyImport>;
      }

      const Map<String, (int, SpotifyImportErrorCode)>
      table = <String, (int, SpotifyImportErrorCode)>{
        'spotify_import.url_unsupported': (
          422,
          SpotifyImportErrorCode.urlUnsupported,
        ),
        'spotify_import.not_found': (404, SpotifyImportErrorCode.notFound),
        'spotify_import.album_not_found': (
          404,
          SpotifyImportErrorCode.albumNotFound,
        ),
        'spotify_import.track_not_found': (
          404,
          SpotifyImportErrorCode.trackNotFound,
        ),
        'spotify_import.unavailable': (503, SpotifyImportErrorCode.unavailable),
        'spotify_import.rate_limited': (
          503,
          SpotifyImportErrorCode.rateLimited,
        ),
        'spotify_import.upstream_timeout': (
          504,
          SpotifyImportErrorCode.upstreamTimeout,
        ),
        'spotify_import.too_many_requests': (
          429,
          SpotifyImportErrorCode.tooManyRequests,
        ),
        'spotify_import.too_many_active': (
          429,
          SpotifyImportErrorCode.tooManyActive,
        ),
        'spotify_import.daily_limit': (429, SpotifyImportErrorCode.dailyLimit),
        'spotify_import.download_forbidden': (
          403,
          SpotifyImportErrorCode.downloadForbidden,
        ),
        'playlist.limit_reached': (
          409,
          SpotifyImportErrorCode.playlistLimitReached,
        ),
      };

      for (final MapEntry<String, (int, SpotifyImportErrorCode)> entry
          in table.entries) {
        test('${entry.key} -> ${entry.value.$2.name}', () async {
          final result = await failing(entry.value.$1, <String, dynamic>{
            'code': entry.key,
          });
          expect(result.code, entry.value.$2);
        });
      }

      test('acepta el código anidado en error', () async {
        final result = await failing(404, <String, dynamic>{
          'error': <String, dynamic>{'code': 'spotify_import.not_found'},
        });
        expect(result.code, SpotifyImportErrorCode.notFound);
      });

      test('already_imported lleva las copias existentes', () async {
        final result = await failing(409, <String, dynamic>{
          'code': 'spotify_import.already_imported',
          'already_imported': <dynamic>[
            <String, dynamic>{
              'playlist_id': 'p1',
              'name': 'Copia',
              'imported_at': '2026-10-01T10:00:00Z',
            },
          ],
        });
        expect(result.code, SpotifyImportErrorCode.alreadyImported);
        expect(result.alreadyImported.single.playlistId, 'p1');
      });

      test('wrong_kind lleva el tipo real', () async {
        final result = await failing(422, <String, dynamic>{
          'code': 'spotify_import.wrong_kind',
          'kind': 'album',
        });
        expect(result.code, SpotifyImportErrorCode.wrongKind);
        expect(result.wrongKind, 'album');
      });

      test('sin código: se decide por estado; 500 es unexpected', () async {
        expect(
          (await failing(429, <String, dynamic>{})).code,
          SpotifyImportErrorCode.tooManyRequests,
        );
        expect(
          (await failing(500, <String, dynamic>{})).code,
          SpotifyImportErrorCode.unexpected,
        );
      });

      test('sin respuesta: network', () async {
        final Dio dio = Dio()..httpClientAdapter = _ThrowingAdapter();
        final result = await DioSpotifyImportsRepository(
          dio,
        ).get(baseUrl: _base, importId: 'x');
        expect(_codeOf(result), SpotifyImportErrorCode.network);
      });
    });
  });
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
