/// M9 C2: `playlists_repository.dart` contra el contrato de
/// `m9-playlists.md` §2.2. El servidor aún no tiene las rutas: estas pruebas
/// fijan lo que el cliente envía y cómo distingue los errores.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/playlists_repository.dart';

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body, {this.headers = const {}});

  final int statusCode;
  final Object? body;
  final Map<String, String> headers;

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
        for (final MapEntry<String, String> h in headers.entries)
          h.key: <String>[h.value],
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
const String _root = '$_base/api/v1/me/playlists';
const String _id = '123e4567-e89b-42d3-a456-426614174000';
const String _item = '123e4567-e89b-42d3-a456-426614174001';

({DioPlaylistsRepository repository, _FixedAdapter adapter}) _repo(
  int status,
  Object? body, {
  Map<String, String> headers = const {},
}) {
  final _FixedAdapter adapter = _FixedAdapter(status, body, headers: headers);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  dio.httpClientAdapter = adapter;
  return (repository: DioPlaylistsRepository(dio), adapter: adapter);
}

Map<String, dynamic> _summary({int revision = 7}) => <String, dynamic>{
  'id': _id,
  'name': 'Gym',
  'description': null,
  'track_count': 24,
  'created_at': '2026-10-01T10:00:00Z',
  'updated_at': '2026-10-02T10:00:00Z',
  'revision': revision,
  'artwork': null,
};

Map<String, dynamic> _error(String code) => <String, dynamic>{
  'error': <String, dynamic>{'code': code},
};

void main() {
  test('list: GET /me/playlists y parsea los resúmenes', () async {
    final r = _repo(200, <String, dynamic>{
      'items': <Map<String, dynamic>>[_summary()],
    });

    final PlaylistsResult<List<PlaylistSummary>> result = await r.repository
        .list(baseUrl: '$_base/');

    expect(r.adapter.lastRequest!.method, 'GET');
    expect(r.adapter.lastRequest!.uri.toString(), _root);
    final success = result as PlaylistsSuccess<List<PlaylistSummary>>;
    expect(success.value.single.name, 'Gym');
    expect(success.value.single.trackCount, 24);
    expect(success.value.single.revision, 7);
  });

  test('get: expone el ETag como revisión y la duración total', () async {
    final r = _repo(
      200,
      <String, dynamic>{
        'playlist': <String, dynamic>{..._summary(), 'total_duration_ms': 5000},
        'track_list': <String, dynamic>{'kind': 'playlist', 'id': _id},
        'items': <dynamic>[],
      },
      headers: <String, String>{'etag': '"9"'},
    );

    final result = await r.repository.get(baseUrl: _base, playlistId: _id);

    expect(r.adapter.lastRequest!.uri.toString(), '$_root/$_id');
    final success = result as PlaylistsSuccess<PlaylistDetail>;
    expect(success.revision, 9);
    expect(success.value.totalDurationMs, 5000);
    expect(success.value.items, isEmpty);
  });

  test('create: POST con initial_track_id', () async {
    final r = _repo(201, _summary());

    await r.repository.create(
      baseUrl: _base,
      name: 'Gym',
      initialTrackId: 'track-1',
    );

    expect(r.adapter.lastRequest!.method, 'POST');
    expect(r.adapter.lastRequest!.uri.toString(), _root);
    expect(r.adapter.lastRequest!.data, <String, Object?>{
      'name': 'Gym',
      'description': null,
      'initial_track_id': 'track-1',
    });
  });

  test(
    'update: PATCH con If-Match entre comillas; description opcional',
    () async {
      final r = _repo(200, _summary(revision: 8));

      final result = await r.repository.update(
        baseUrl: _base,
        playlistId: _id,
        ifMatchRevision: 7,
        name: 'Gym 2',
        description: (value: null),
      );

      final RequestOptions request = r.adapter.lastRequest!;
      expect(request.method, 'PATCH');
      expect(request.headers['If-Match'], '"7"');
      expect(request.data, <String, Object?>{
        'name': 'Gym 2',
        'description': null,
      });
      expect((result as PlaylistsSuccess<PlaylistSummary>).revision, 8);
    },
  );

  test('update sin description no la envía', () async {
    final r = _repo(200, _summary());

    await r.repository.update(
      baseUrl: _base,
      playlistId: _id,
      ifMatchRevision: 7,
      name: 'Solo nombre',
    );

    expect(r.adapter.lastRequest!.data, <String, Object?>{
      'name': 'Solo nombre',
    });
  });

  test('delete: DELETE sin If-Match', () async {
    final r = _repo(204, null);

    final result = await r.repository.delete(baseUrl: _base, playlistId: _id);

    expect(r.adapter.lastRequest!.method, 'DELETE');
    expect(r.adapter.lastRequest!.uri.toString(), '$_root/$_id');
    expect(r.adapter.lastRequest!.headers.containsKey('If-Match'), isFalse);
    expect(result, isA<PlaylistsSuccess<void>>());
  });

  test('addItem: allow_duplicate y la revisión del cuerpo', () async {
    final r = _repo(201, <String, dynamic>{
      'item_id': _item,
      'position': 24,
      'revision': 8,
    });

    final result = await r.repository.addItem(
      baseUrl: _base,
      playlistId: _id,
      trackId: 'track-1',
      allowDuplicate: true,
    );

    final RequestOptions request = r.adapter.lastRequest!;
    expect(request.uri.toString(), '$_root/$_id/items');
    expect(request.data, <String, Object?>{
      'track_id': 'track-1',
      'allow_duplicate': true,
    });
    expect(request.headers.containsKey('If-Match'), isFalse);
    final success = result as PlaylistsSuccess<PlaylistItemAdded>;
    expect(success.value.itemId, _item);
    expect(success.value.position, 24);
    expect(success.revision, 8);
  });

  test('removeItem: DELETE por item_id; If-Match sólo si se da', () async {
    final r = _repo(204, null, headers: <String, String>{'etag': '"10"'});

    final result = await r.repository.removeItem(
      baseUrl: _base,
      playlistId: _id,
      itemId: _item,
      ifMatchRevision: 9,
    );

    expect(r.adapter.lastRequest!.method, 'DELETE');
    expect(r.adapter.lastRequest!.uri.toString(), '$_root/$_id/items/$_item');
    expect(r.adapter.lastRequest!.headers['If-Match'], '"9"');
    expect((result as PlaylistsSuccess<void>).revision, 10);
  });

  test('moveItem: POST /move con to_index e If-Match obligatorio', () async {
    final r = _repo(200, <String, dynamic>{'revision': 9});

    final result = await r.repository.moveItem(
      baseUrl: _base,
      playlistId: _id,
      itemId: _item,
      toIndex: 3,
      ifMatchRevision: 8,
    );

    final RequestOptions request = r.adapter.lastRequest!;
    expect(request.method, 'POST');
    expect(request.uri.toString(), '$_root/$_id/items/$_item/move');
    expect(request.headers['If-Match'], '"8"');
    expect(request.data, <String, Object?>{'to_index': 3});
    expect((result as PlaylistsSuccess<void>).revision, 9);
  });

  Future<PlaylistsErrorCode> addFailure(int status, Object? body) async {
    final r = _repo(status, body);
    final result = await r.repository.addItem(
      baseUrl: _base,
      playlistId: _id,
      trackId: 'track-1',
    );
    return (result as PlaylistsFailure<PlaylistItemAdded>).code;
  }

  test('los dos 409 se distinguen por el code', () async {
    expect(
      await addFailure(409, _error('playlist.track_already_present')),
      PlaylistsErrorCode.trackAlreadyPresent,
    );
    expect(
      await addFailure(409, _error('conflict.playlist_revision')),
      PlaylistsErrorCode.revisionConflict,
    );
  });

  test('428, 404, 422 y red quedan tipados', () async {
    expect(
      await addFailure(428, _error('precondition.if_match_required')),
      PlaylistsErrorCode.ifMatchRequired,
    );
    expect(
      await addFailure(404, _error('playlist.not_found')),
      PlaylistsErrorCode.notFound,
    );
    expect(
      await addFailure(404, _error('playlist.item_not_found')),
      PlaylistsErrorCode.itemNotFound,
    );
    expect(
      await addFailure(422, _error('playlist.unknown_track')),
      PlaylistsErrorCode.unknownTrack,
    );
    expect(await addFailure(422, null), PlaylistsErrorCode.validation);
  });

  test(
    '403, 409 limit_reached, 413 y 500 no se confunden con la red',
    () async {
      expect(
        await addFailure(409, _error('playlist.limit_reached')),
        PlaylistsErrorCode.limitReached,
      );
      expect(
        await addFailure(403, _error('auth.forbidden')),
        PlaylistsErrorCode.unexpected,
      );
      expect(await addFailure(413, null), PlaylistsErrorCode.unexpected);
      expect(await addFailure(500, null), PlaylistsErrorCode.unexpected);
      expect(await addFailure(429, null), PlaylistsErrorCode.unavailable);
    },
  );

  test('sin respuesta del servidor es network', () async {
    final Dio dio = Dio();
    dio.httpClientAdapter = _ThrowingAdapter();

    final result = await DioPlaylistsRepository(
      dio,
    ).addItem(baseUrl: _base, playlistId: _id, trackId: 'track-1');

    expect(
      (result as PlaylistsFailure<PlaylistItemAdded>).code,
      PlaylistsErrorCode.network,
    );
  });

  test('un id con ../x?y#z viaja codificado en cada ruta', () async {
    const String hostile = '../x?y#z';
    const String encoded = '..%2Fx%3Fy%23z';

    Future<String> pathOf(
      Future<Object?> Function(DioPlaylistsRepository repository) call,
    ) async {
      final r = _repo(200, <String, dynamic>{
        'playlist': _summary(),
        'items': <Object?>[],
        'item_id': _item,
        'position': 0,
        'revision': 1,
      });
      await call(r.repository);
      final Uri uri = r.adapter.lastRequest!.uri;
      expect(uri.hasQuery, isFalse);
      expect(uri.hasFragment, isFalse);
      return uri.toString();
    }

    expect(
      await pathOf((r) => r.get(baseUrl: _base, playlistId: hostile)),
      '$_root/$encoded',
    );
    expect(
      await pathOf(
        (r) => r.update(
          baseUrl: _base,
          playlistId: hostile,
          ifMatchRevision: 1,
          name: 'x',
        ),
      ),
      '$_root/$encoded',
    );
    expect(
      await pathOf((r) => r.delete(baseUrl: _base, playlistId: hostile)),
      '$_root/$encoded',
    );
    expect(
      await pathOf(
        (r) => r.addItem(baseUrl: _base, playlistId: hostile, trackId: 't'),
      ),
      '$_root/$encoded/items',
    );
    expect(
      await pathOf(
        (r) =>
            r.removeItem(baseUrl: _base, playlistId: hostile, itemId: hostile),
      ),
      '$_root/$encoded/items/$encoded',
    );
    expect(
      await pathOf(
        (r) => r.moveItem(
          baseUrl: _base,
          playlistId: hostile,
          itemId: hostile,
          toIndex: 0,
          ifMatchRevision: 1,
        ),
      ),
      '$_root/$encoded/items/$encoded/move',
    );
  });

  test('también entiende el code en la raíz (problem+json)', () async {
    expect(
      await addFailure(409, <String, dynamic>{
        'code': 'conflict.playlist_revision',
      }),
      PlaylistsErrorCode.revisionConflict,
    );
  });

  test('un cuerpo que no encaja da invalidResponse', () async {
    final r = _repo(200, <String, dynamic>{'items': 'no'});

    final result = await r.repository.list(baseUrl: _base);

    expect(
      (result as PlaylistsFailure<List<PlaylistSummary>>).code,
      PlaylistsErrorCode.invalidResponse,
    );
  });
}
