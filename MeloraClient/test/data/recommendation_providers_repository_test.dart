// `GET /me/recommendation-providers`: la forma real del servidor, los ids que
// este cliente aún no conoce y el servidor anterior sin la ruta.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/recommendation_providers_repository.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.status, this.body);

  final int status;
  final Object? body;
  final List<RequestOptions> calls = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    calls.add(options);
    return ResponseBody.fromString(
      jsonEncode(body),
      status,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}

const String _serverBody = '''
{"providers": [
  {"id": "lastfm", "state": "active", "capabilities": ["similar_artists","artist_tags","artist_top_tracks","tag_tracks","track_duration"]},
  {"id": "listenbrainz", "state": "unavailable", "capabilities": []}
]}
''';

Future<RecommendationProvidersResult> _fetch(int status, Object? body) {
  final _Adapter adapter = _Adapter(status, body);
  return DioRecommendationProvidersRepository(
    Dio()..httpClientAdapter = adapter,
  ).fetchProviders(baseUrl: 'http://melora.test/');
}

void main() {
  test('lee la forma real del servidor y pide la ruta exacta', () async {
    final _Adapter adapter = _Adapter(200, jsonDecode(_serverBody));
    final RecommendationProvidersResult result =
        await DioRecommendationProvidersRepository(
          Dio()..httpClientAdapter = adapter,
        ).fetchProviders(baseUrl: 'http://melora.test/');

    expect(
      adapter.calls.single.uri.toString(),
      'http://melora.test/api/v1/me/recommendation-providers',
    );
    final RecommendationProvidersLoaded loaded =
        result as RecommendationProvidersLoaded;
    expect(loaded.providers, hasLength(2));
    final RecommendationProvider lastFm = loaded.byId(
      RecommendationProviderId.lastfm,
    )!;
    expect(lastFm.state, RecommendationProviderState.active);
    expect(lastFm.capabilities, contains('track_duration'));
    final RecommendationProvider listenBrainz = loaded.byId(
      RecommendationProviderId.listenbrainz,
    )!;
    expect(listenBrainz.state, RecommendationProviderState.unavailable);
    expect(listenBrainz.capabilities, isEmpty);
  });

  test('un id desconocido se ignora sin invalidar la lista', () async {
    final RecommendationProvidersResult result = await _fetch(
      200,
      <String, Object?>{
        'providers': <Object?>[
          <String, Object?>{
            'id': 'someday',
            'state': 'active',
            'capabilities': <String>[],
          },
          'no es un mapa',
          <String, Object?>{
            'id': 'listenbrainz',
            'state': 'paused',
            'capabilities': <String>['similar_artists'],
          },
        ],
      },
    );

    final RecommendationProvidersLoaded loaded =
        result as RecommendationProvidersLoaded;
    expect(loaded.providers, hasLength(1));
    expect(
      loaded.byId(RecommendationProviderId.listenbrainz)!.state,
      RecommendationProviderState.paused,
    );
  });

  test(
    'un estado desconocido de un id conocido cuenta como unavailable',
    () async {
      final RecommendationProvidersResult result = await _fetch(
        200,
        <String, Object?>{
          'providers': <Object?>[
            <String, Object?>{'id': 'lastfm', 'state': 'degraded'},
          ],
        },
      );

      expect(
        (result as RecommendationProvidersLoaded)
            .byId(RecommendationProviderId.lastfm)!
            .state,
        RecommendationProviderState.unavailable,
      );
    },
  );

  test('un servidor anterior sin la ruta (404) no es un error', () async {
    expect(
      await _fetch(404, <String, Object?>{'detail': 'Not Found'}),
      isA<RecommendationProvidersNotSupported>(),
    );
  });

  test('un 503 no es un servidor anterior: es un fallo', () async {
    expect(
      await _fetch(503, <String, Object?>{'detail': 'down'}),
      isA<RecommendationProvidersUnavailable>(),
    );
  });

  test('un cuerpo sin la lista providers no es utilizable', () async {
    expect(
      await _fetch(200, <String, Object?>{'other': 1}),
      isA<RecommendationProvidersUnavailable>(),
    );
  });
}
