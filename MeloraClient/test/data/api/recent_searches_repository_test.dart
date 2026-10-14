// Pruebas del modelo y `DioRecentSearchesRepository` (M7 §3.1.2): parseo
// desconfiado y ruta/verbo de cada método. Mismo doble de transporte que
// `external_page_repository_test`.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/recent_searches_repository.dart';

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this._handler);

  final FutureOr<ResponseBody> Function(RequestOptions options) _handler;

  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    return _handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _json(int statusCode, Object body) {
  return ResponseBody.fromString(
    jsonEncode(body),
    statusCode,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/json'],
    },
  );
}

ResponseBody _noContent() => ResponseBody.fromString('', 204);

DioRecentSearchesRepository _repositoryWith(_FakeAdapter adapter) {
  final Dio dio = createMeloraDio(platformName: 'windows');
  dio.httpClientAdapter = adapter;
  return DioRecentSearchesRepository(dio);
}

const String _server = 'https://music.melora.io/';
const String _path = '/api/v1/me/recent-searches';

Map<String, dynamic> _body() => <String, dynamic>{
  'items': <dynamic>[
    <String, dynamic>{'id': 'a', 'query': 'thunderstruck'},
    <String, dynamic>{'id': 'b', 'query': '<b>acdc</b>'},
  ],
};

void main() {
  group('parseRecentSearches', () {
    test('lista completa, texto plano sin tocar', () {
      final List<RecentSearch> items = parseRecentSearches(_body());
      expect(items, const <RecentSearch>[
        RecentSearch(id: 'a', query: 'thunderstruck'),
        RecentSearch(id: 'b', query: '<b>acdc</b>'),
      ]);
    });

    test('una entrada rota se descarta y las demas se conservan', () {
      final List<RecentSearch> items = parseRecentSearches(<String, dynamic>{
        'items': <dynamic>[
          'no soy un objeto',
          <String, dynamic>{'query': 'sin id'},
          <String, dynamic>{'id': 'x'},
          <String, dynamic>{'id': 7, 'query': 'id numerico'},
          <String, dynamic>{'id': 'y', 'query': ''},
          <String, dynamic>{'id': 'ok', 'query': 'buena'},
        ],
      });
      expect(items, const <RecentSearch>[
        RecentSearch(id: 'ok', query: 'buena'),
      ]);
    });

    test('corta en 10 aunque el servidor mande mas', () {
      final List<RecentSearch> items = parseRecentSearches(<String, dynamic>{
        'items': <dynamic>[
          for (int i = 0; i < 15; i++)
            <String, dynamic>{'id': 'i$i', 'query': 'q$i'},
        ],
      });
      expect(items, hasLength(10));
    });

    test('sin items como lista lanza FormatException', () {
      expect(
        () => parseRecentSearches(<String, dynamic>{'items': 'no'}),
        throwsFormatException,
      );
      expect(
        () => parseRecentSearches(<String, dynamic>{}),
        throwsFormatException,
      );
    });
  });

  group('repositorio', () {
    test('list: GET a la coleccion y parsea', () async {
      final _FakeAdapter adapter = _FakeAdapter((_) => _json(200, _body()));
      final RecentSearchesResult result = await _repositoryWith(
        adapter,
      ).list(baseUrl: _server);
      expect(adapter.requests.single.method, 'GET');
      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io$_path',
      );
      expect((result as RecentSearchesSuccess).items, hasLength(2));
    });

    test('record: POST con {"query"} y devuelve la lista', () async {
      final _FakeAdapter adapter = _FakeAdapter((_) => _json(200, _body()));
      final RecentSearchesResult result = await _repositoryWith(
        adapter,
      ).record(baseUrl: _server, query: 'Thunderstruck');
      final RequestOptions request = adapter.requests.single;
      expect(request.method, 'POST');
      expect(request.uri.path, _path);
      expect(request.data, <String, dynamic>{'query': 'Thunderstruck'});
      expect((result as RecentSearchesSuccess).items, hasLength(2));
    });

    test('remove: DELETE a /{id}, con el id escapado', () async {
      final _FakeAdapter adapter = _FakeAdapter((_) => _noContent());
      final RecentSearchesResult result = await _repositoryWith(
        adapter,
      ).remove(baseUrl: _server, id: 'a/b');
      final RequestOptions request = adapter.requests.single;
      expect(request.method, 'DELETE');
      expect(request.uri.path, '$_path/a%2Fb');
      expect(result, isA<RecentSearchesSuccess>());
    });

    test('clear: DELETE a la coleccion', () async {
      final _FakeAdapter adapter = _FakeAdapter((_) => _noContent());
      final RecentSearchesResult result = await _repositoryWith(
        adapter,
      ).clear(baseUrl: _server);
      expect(adapter.requests.single.method, 'DELETE');
      expect(adapter.requests.single.uri.path, _path);
      expect(result, isA<RecentSearchesSuccess>());
    });

    test('errores: red, unavailable y cuerpo invalido', () async {
      final RecentSearchesResult network = await _repositoryWith(
        _FakeAdapter((_) => _json(500, <String, dynamic>{})),
      ).list(baseUrl: _server);
      expect((network as RecentSearchesFailure).code, CatalogErrorCode.network);

      final RecentSearchesResult unavailable = await _repositoryWith(
        _FakeAdapter(
          (_) => _json(503, <String, dynamic>{'code': 'unavailable'}),
        ),
      ).clear(baseUrl: _server);
      expect(
        (unavailable as RecentSearchesFailure).code,
        CatalogErrorCode.unavailable,
      );

      final RecentSearchesResult invalid = await _repositoryWith(
        _FakeAdapter((_) => _json(200, <String, dynamic>{'items': 3})),
      ).list(baseUrl: _server);
      expect(
        (invalid as RecentSearchesFailure).code,
        CatalogErrorCode.invalidResponse,
      );
    });
  });
}
