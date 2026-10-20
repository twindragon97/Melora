/// M14 C1: `bulk_downloads_repository.dart` contra el contrato de
/// `m14-download-all.md` §4. Fija lo que el cliente envía (método, ruta,
/// cuerpo), cada variante de respuesta, la decodificación tolerante y el
/// `active_bulk` de las cuatro listas.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/bulk_downloads_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';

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
const String _root = '$_base/api/v1/me/bulk-downloads';

Dio _dio(HttpClientAdapter adapter) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return dio;
}

({DioBulkDownloadsRepository repository, _FixedAdapter adapter}) _repo(
  int status,
  Object? body,
) {
  final _FixedAdapter adapter = _FixedAdapter(status, body);
  return (
    repository: DioBulkDownloadsRepository(_dio(adapter)),
    adapter: adapter,
  );
}

Map<String, dynamic> _summaryJson({int total = 10}) => <String, dynamic>{
  'total': total,
  'completed': 1,
  'available': 2,
  'downloading': 3,
  'queued': 4,
  'needs_pick': 5,
  'failed': 6,
  'cancelled': 7,
};

Map<String, dynamic> _bulkJson({
  String id = 'b-1',
  String state = 'in_progress',
}) => <String, dynamic>{
  'id': id,
  'source': <String, dynamic>{'kind': 'playlist', 'id': 'pl-1'},
  'state': state,
  'created_at': '2026-10-19T10:00:00Z',
  'item_count': 12,
  'download_summary': _summaryJson(total: 12),
  'revision': 3,
};

const BulkSource _playlist = BulkSource(
  kind: BulkSourceKind.playlist,
  id: 'pl-1',
);

void main() {
  group('forma de la petición', () {
    test('start: POST /me/bulk-downloads con el cuerpo del contrato', () async {
      final r = _repo(201, <String, dynamic>{
        'result': 'created',
        'bulk': _bulkJson(),
      });
      await r.repository.start(baseUrl: '$_base/', source: _playlist);
      expect(r.adapter.lastRequest!.method, 'POST');
      expect(r.adapter.lastRequest!.uri.toString(), _root);
      expect(r.adapter.lastRequest!.data, <String, Object?>{
        'source': <String, Object?>{'kind': 'playlist', 'id': 'pl-1'},
        'item_order': null,
        'scope': 'missing',
        'acknowledge_deferral': false,
      });
    });

    test('start: acknowledge_deferral viaja cuando se pide', () async {
      final r = _repo(201, <String, dynamic>{
        'result': 'created',
        'bulk': _bulkJson(),
      });
      await r.repository.start(
        baseUrl: _base,
        source: const BulkSource(
          kind: BulkSourceKind.externalAlbum,
          id: 'MPREb_abc',
        ),
        acknowledgeDeferral: true,
      );
      final Map<String, Object?> body =
          r.adapter.lastRequest!.data as Map<String, Object?>;
      expect(body['acknowledge_deferral'], true);
      expect(body['source'], <String, Object?>{
        'kind': 'external_album',
        'id': 'MPREb_abc',
      });
    });

    test('liked usa el id literal "liked"', () async {
      final r = _repo(200, <String, dynamic>{
        'result': 'nothing_missing',
        'download_summary': _summaryJson(),
      });
      await r.repository.start(
        baseUrl: _base,
        source: const BulkSource.liked(),
      );
      final Map<String, Object?> body =
          r.adapter.lastRequest!.data as Map<String, Object?>;
      expect(body['source'], <String, Object?>{'kind': 'liked', 'id': 'liked'});
    });

    test('un kind desconocido no se envía: validation sin red', () async {
      final r = _repo(201, <String, dynamic>{});
      final result = await r.repository.start(
        baseUrl: _base,
        source: const BulkSource(kind: BulkSourceKind.unknown, id: 'x'),
      );
      expect(r.adapter.lastRequest, isNull);
      expect(
        (result as BulkDownloadsFailure<StartBulkOutcome>).code,
        BulkDownloadsErrorCode.validation,
      );
    });

    test('preview: POST /preview con el mismo cuerpo', () async {
      final r = _repo(200, <String, dynamic>{
        'would_join': false,
        'total': 10,
        'missing': 8,
        'external_missing': 8,
        'fits_today': 5,
        'later': 3,
      });
      await r.repository.preview(baseUrl: _base, source: _playlist);
      expect(r.adapter.lastRequest!.method, 'POST');
      expect(r.adapter.lastRequest!.uri.toString(), '$_root/preview');
      expect(
        (r.adapter.lastRequest!.data as Map<String, Object?>)['scope'],
        'missing',
      );
    });

    test('list: GET /me/bulk-downloads sin cuerpo ni query', () async {
      final r = _repo(200, <String, dynamic>{'items': <Object>[]});
      await r.repository.list(baseUrl: _base);
      expect(r.adapter.lastRequest!.method, 'GET');
      expect(r.adapter.lastRequest!.uri.toString(), _root);
    });

    test('get: GET /{id} con el id escapado en la ruta', () async {
      final r = _repo(200, <String, dynamic>{'bulk': _bulkJson()});
      await r.repository.get(baseUrl: _base, bulkId: 'a/b?c');
      expect(r.adapter.lastRequest!.method, 'GET');
      expect(r.adapter.lastRequest!.uri.toString(), '$_root/a%2Fb%3Fc');
    });

    test('cancel: POST /{id}/cancel', () async {
      final r = _repo(200, <String, dynamic>{
        'bulk': _bulkJson(state: 'cancelled'),
      });
      final result = await r.repository.cancel(baseUrl: _base, bulkId: 'b-1');
      expect(r.adapter.lastRequest!.method, 'POST');
      expect(r.adapter.lastRequest!.uri.toString(), '$_root/b-1/cancel');
      expect(
        (result as BulkDownloadsSuccess<BulkSummary>).value.state,
        BulkState.cancelled,
      );
    });
  });

  group('variantes de respuesta de start', () {
    test('201 created', () async {
      final r = _repo(201, <String, dynamic>{
        'result': 'created',
        'bulk': _bulkJson(),
      });
      final result = await r.repository.start(
        baseUrl: _base,
        source: _playlist,
      );
      final StartBulkOutcome outcome =
          (result as BulkDownloadsSuccess<StartBulkOutcome>).value;
      expect(outcome, isA<BulkCreated>());
      final BulkSummary bulk = (outcome as BulkCreated).bulk;
      expect(bulk.id, 'b-1');
      expect(bulk.source.kind, BulkSourceKind.playlist);
      expect(bulk.source.id, 'pl-1');
      expect(bulk.state, BulkState.inProgress);
      expect(bulk.itemCount, 12);
      expect(bulk.revision, 3);
      expect(bulk.createdAt, DateTime.utc(2026, 10, 19, 10));
      expect(bulk.downloadSummary!.total, 12);
      expect(bulk.downloadSummary!.cancelled, 7);
    });

    test('200 joined conserva el mismo bulk id', () async {
      final r = _repo(200, <String, dynamic>{
        'result': 'joined',
        'bulk': _bulkJson(id: 'b-9'),
      });
      final result = await r.repository.start(
        baseUrl: _base,
        source: _playlist,
      );
      final StartBulkOutcome outcome =
          (result as BulkDownloadsSuccess<StartBulkOutcome>).value;
      expect(outcome, isA<BulkJoined>());
      expect((outcome as BulkJoined).bulk.id, 'b-9');
    });

    test('200 nothing_missing trae el resumen y ningún lote', () async {
      final r = _repo(200, <String, dynamic>{
        'result': 'nothing_missing',
        'download_summary': _summaryJson(total: 4),
      });
      final result = await r.repository.start(
        baseUrl: _base,
        source: _playlist,
      );
      final StartBulkOutcome outcome =
          (result as BulkDownloadsSuccess<StartBulkOutcome>).value;
      expect(outcome, isA<BulkNothingMissing>());
      expect((outcome as BulkNothingMissing).downloadSummary!.total, 4);
    });

    test(
      '409 bulk.deferral_not_acknowledged lleva fits_today y later',
      () async {
        final r = _repo(409, <String, dynamic>{
          'code': 'bulk.deferral_not_acknowledged',
          'fits_today': 7,
          'later': 13,
        });
        final result = await r.repository.start(
          baseUrl: _base,
          source: const BulkSource(
            kind: BulkSourceKind.externalAlbum,
            id: 'MPREb_abc',
          ),
        );
        final failure = result as BulkDownloadsFailure<StartBulkOutcome>;
        expect(failure.code, BulkDownloadsErrorCode.deferralNotAcknowledged);
        expect(failure.deferral!.fitsToday, 7);
        expect(failure.deferral!.later, 13);
      },
    );

    test('409 con otro código es unexpected, no un aviso de cupo', () async {
      final r = _repo(409, <String, dynamic>{'code': 'otra.cosa'});
      final result = await r.repository.start(
        baseUrl: _base,
        source: _playlist,
      );
      final failure = result as BulkDownloadsFailure<StartBulkOutcome>;
      expect(failure.code, BulkDownloadsErrorCode.unexpected);
      expect(failure.deferral, isNull);
    });

    test('409 de cupo sin los números es invalidResponse', () async {
      final r = _repo(409, <String, dynamic>{
        'code': 'bulk.deferral_not_acknowledged',
      });
      final result = await r.repository.start(
        baseUrl: _base,
        source: _playlist,
      );
      expect(
        (result as BulkDownloadsFailure<StartBulkOutcome>).code,
        BulkDownloadsErrorCode.invalidResponse,
      );
    });

    test('403, 404, 422 y 429 se distinguen', () async {
      const Map<int, BulkDownloadsErrorCode> expected =
          <int, BulkDownloadsErrorCode>{
            403: BulkDownloadsErrorCode.forbidden,
            404: BulkDownloadsErrorCode.notFound,
            422: BulkDownloadsErrorCode.validation,
            429: BulkDownloadsErrorCode.rateLimited,
            500: BulkDownloadsErrorCode.unexpected,
          };
      for (final MapEntry<int, BulkDownloadsErrorCode> entry
          in expected.entries) {
        final r = _repo(entry.key, <String, dynamic>{'code': 'x'});
        final result = await r.repository.start(
          baseUrl: _base,
          source: _playlist,
        );
        expect(
          (result as BulkDownloadsFailure<StartBulkOutcome>).code,
          entry.value,
          reason: 'estado ${entry.key}',
        );
      }
    });

    test('sin respuesta es network', () async {
      final repository = DioBulkDownloadsRepository(_dio(_ThrowingAdapter()));
      final result = await repository.start(baseUrl: _base, source: _playlist);
      expect(
        (result as BulkDownloadsFailure<StartBulkOutcome>).code,
        BulkDownloadsErrorCode.network,
      );
    });

    test('un result desconocido es invalidResponse', () async {
      final r = _repo(200, <String, dynamic>{'result': 'quizas'});
      final result = await r.repository.start(
        baseUrl: _base,
        source: _playlist,
      );
      expect(
        (result as BulkDownloadsFailure<StartBulkOutcome>).code,
        BulkDownloadsErrorCode.invalidResponse,
      );
    });
  });

  group('preview, list y get', () {
    test('preview con fits_today y later', () async {
      final r = _repo(200, <String, dynamic>{
        'would_join': true,
        'total': 10,
        'missing': 8,
        'external_missing': 6,
        'fits_today': 5,
        'later': 1,
        'clave_nueva': 'ignorada',
      });
      final result = await r.repository.preview(
        baseUrl: _base,
        source: _playlist,
      );
      final BulkPreview preview =
          (result as BulkDownloadsSuccess<BulkPreview>).value;
      expect(preview.wouldJoin, isTrue);
      expect(preview.total, 10);
      expect(preview.missing, 8);
      expect(preview.externalMissing, 6);
      expect(preview.fitsToday, 5);
      expect(preview.later, 1);
    });

    test('preview sin fits_today ni later los deja en null', () async {
      final r = _repo(200, <String, dynamic>{
        'would_join': false,
        'total': 2,
        'missing': 1,
        'external_missing': 0,
      });
      final result = await r.repository.preview(
        baseUrl: _base,
        source: _playlist,
      );
      final BulkPreview preview =
          (result as BulkDownloadsSuccess<BulkPreview>).value;
      expect(preview.fitsToday, isNull);
      expect(preview.later, isNull);
    });

    test('list devuelve los lotes en orden', () async {
      final r = _repo(200, <String, dynamic>{
        'items': <Object>[_bulkJson(id: 'a'), _bulkJson(id: 'b')],
      });
      final result = await r.repository.list(baseUrl: _base);
      final List<BulkSummary> bulks =
          (result as BulkDownloadsSuccess<List<BulkSummary>>).value;
      expect(bulks.map((BulkSummary b) => b.id), <String>['a', 'b']);
    });

    test(
      'list salta un lote ilegible y devuelve los buenos (R1d-L4)',
      () async {
        final r = _repo(200, <String, dynamic>{
          'items': <Object?>[
            _bulkJson(id: 'a'),
            'no soy un objeto',
            <String, dynamic>{'state': 'in_progress'},
            _bulkJson(id: 'b'),
          ],
        });
        final result = await r.repository.list(baseUrl: _base);
        final List<BulkSummary> bulks =
            (result as BulkDownloadsSuccess<List<BulkSummary>>).value;
        expect(bulks.map((BulkSummary b) => b.id), <String>['a', 'b']);
      },
    );

    test('list sin items es invalidResponse', () async {
      final r = _repo(200, <String, dynamic>{});
      final result = await r.repository.list(baseUrl: _base);
      expect(
        (result as BulkDownloadsFailure<List<BulkSummary>>).code,
        BulkDownloadsErrorCode.invalidResponse,
      );
    });

    test('get 404 es notFound', () async {
      final r = _repo(404, <String, dynamic>{'code': 'bulk.not_found'});
      final result = await r.repository.get(baseUrl: _base, bulkId: 'x');
      expect(
        (result as BulkDownloadsFailure<BulkSummary>).code,
        BulkDownloadsErrorCode.notFound,
      );
    });
  });

  group('decodificación tolerante', () {
    test('estado y kind desconocidos caen a valores seguros', () {
      final BulkSummary bulk = BulkSummary.fromJson(<String, dynamic>{
        'id': 'b-1',
        'state': 'estado_del_futuro',
        'source': <String, dynamic>{'kind': 'artist', 'id': 'a'},
        'clave_nueva': 1,
      });
      expect(bulk.state, BulkState.inProgress);
      expect(bulk.source.kind, BulkSourceKind.unknown);
    });

    test('un lote con solo id se lee con valores por defecto', () {
      final BulkSummary bulk = BulkSummary.fromJson(<String, dynamic>{
        'id': 'b-1',
      });
      expect(bulk.itemCount, 0);
      expect(bulk.createdAt, isNull);
      expect(bulk.downloadSummary, isNull);
      expect(bulk.revision, isNull);
    });

    test('un download_summary incompleto no invalida el lote', () {
      final BulkSummary bulk = BulkSummary.fromJson(<String, dynamic>{
        'id': 'b-1',
        'download_summary': <String, dynamic>{'total': 3},
      });
      expect(bulk.downloadSummary, isNull);
    });

    test('un lote sin id es una respuesta inválida', () {
      expect(
        () => BulkSummary.fromJson(<String, dynamic>{'state': 'completed'}),
        throwsFormatException,
      );
    });

    test('todos los estados del contrato se reconocen', () {
      for (final BulkState state in BulkState.values) {
        expect(BulkState.fromWire(state.wire), state);
      }
      expect(
        BulkState.fromWire('completed_with_errors'),
        BulkState.completedWithErrors,
      );
      expect(BulkState.fromWire('waiting_for_choices').isActive, isTrue);
      expect(BulkState.fromWire('partially_completed').isActive, isFalse);
    });
  });

  group('active_bulk en las cuatro listas', () {
    final Map<String, dynamic> active = <String, dynamic>{
      'id': 'b-7',
      'state': 'waiting_for_choices',
      'clave_nueva': true,
    };

    test('álbum de catálogo', () {
      final AlbumDetailResponse album = AlbumDetailResponse.fromJson(
        <String, dynamic>{
          'id': 'al-1',
          'title': 'T',
          'primary_artist_id': 'a-1',
          'primary_artist_name': 'A',
          'release_type': 'album',
          'edition': 'standard',
          'items': <Object>[],
          'track_list': <String, dynamic>{
            'kind': 'album',
            'id': 'al-1',
            'supports_bulk_download': true,
          },
          'download_summary': _summaryJson(),
          'active_bulk': active,
        },
      );
      expect(album.activeBulk!.id, 'b-7');
      expect(album.activeBulk!.state, BulkState.waitingForChoices);
    });

    test('álbum de catálogo: ausente y null dan null', () {
      Map<String, dynamic> body() => <String, dynamic>{
        'id': 'al-1',
        'title': 'T',
        'primary_artist_id': 'a-1',
        'primary_artist_name': 'A',
        'release_type': 'album',
        'edition': 'standard',
        'items': <Object>[],
        'track_list': <String, dynamic>{
          'kind': 'album',
          'supports_bulk_download': true,
        },
        'download_summary': _summaryJson(),
      };
      expect(AlbumDetailResponse.fromJson(body()).activeBulk, isNull);
      expect(
        AlbumDetailResponse.fromJson(body()..['active_bulk'] = null).activeBulk,
        isNull,
      );
    });

    test('active_bulk dentro de track_list también se lee', () {
      final ActiveBulk? bulk = activeBulkFromListBody(<String, dynamic>{
        'track_list': <String, dynamic>{'active_bulk': active},
      });
      expect(bulk!.id, 'b-7');
    });

    test('un active_bulk sin id se ignora', () {
      expect(
        activeBulkFromListBody(<String, dynamic>{
          'active_bulk': <String, dynamic>{'state': 'in_progress'},
        }),
        isNull,
      );
    });

    test('álbum externo', () {
      final ExternalAlbumPage page = ExternalAlbumPage.fromJson(
        <String, dynamic>{
          'external': <String, dynamic>{'status': 'ok'},
          'album': <String, dynamic>{
            'browse_id': 'MPREb_abc',
            'title': 'T',
            'artists': <String>['A'],
          },
          'tracks': <Object>[],
          'track_list': <String, dynamic>{
            'kind': 'external_album',
            'id': 'MPREb_abc',
            'supports_bulk_download': true,
          },
          'download_summary': _summaryJson(total: 9),
          'active_bulk': active,
        },
      );
      expect(page.activeBulk!.id, 'b-7');
      expect(page.downloadSummary!.total, 9);
    });

    test('playlist', () async {
      final _FixedAdapter adapter = _FixedAdapter(200, <String, dynamic>{
        'playlist': <String, dynamic>{
          'id': 'pl-1',
          'name': 'N',
          'description': null,
          'track_count': 0,
          'total_duration_ms': 0,
          'created_at': '2026-10-19T10:00:00Z',
          'updated_at': '2026-10-19T10:00:00Z',
          'revision': 1,
        },
        'items': <Object>[],
        'download_summary': _summaryJson(total: 2),
        'active_bulk': active,
      });
      final result = await DioPlaylistsRepository(
        _dio(adapter),
      ).get(baseUrl: _base, playlistId: 'pl-1');
      final PlaylistDetail detail =
          (result as PlaylistsSuccess<PlaylistDetail>).value;
      expect(detail.activeBulk!.id, 'b-7');
      expect(detail.downloadSummary!.total, 2);
    });

    test(
      'Liked: en la página, y los demás listados lo dejan en null',
      () async {
        final Map<String, dynamic> body = <String, dynamic>{
          'items': <Object>[],
          'next_cursor': null,
          'download_summary': _summaryJson(total: 5),
          'active_bulk': active,
        };
        final DioLibrarySavesRepository liked = DioLibrarySavesRepository(
          _dio(_FixedAdapter(200, body)),
        );
        final likedResult = await liked.likedTracks(baseUrl: _base);
        final LibraryPage<LikedTrackEntry> page =
            (likedResult as LibrarySavesSuccess<LibraryPage<LikedTrackEntry>>)
                .value;
        expect(page.activeBulk!.id, 'b-7');
        expect(page.downloadSummary!.total, 5);

        final DioLibrarySavesRepository albums = DioLibrarySavesRepository(
          _dio(_FixedAdapter(200, body)),
        );
        final albumsResult = await albums.savedAlbums(baseUrl: _base);
        final LibraryPage<SavedAlbumEntry> albumsPage =
            (albumsResult as LibrarySavesSuccess<LibraryPage<SavedAlbumEntry>>)
                .value;
        expect(albumsPage.activeBulk, isNull);
      },
    );
  });
}
