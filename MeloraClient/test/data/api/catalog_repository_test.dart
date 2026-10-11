// Pruebas de `DioCatalogRepository`: traduce HTTP y `problem+json` a los
// resultados de `catalog_result.dart` (M6 §4, §7 paso 7). Mismo doble de
// transporte que `auth_repository_test.dart`: un `HttpClientAdapter` de
// `dio` que nunca abre un socket real.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_result.dart';

class _FakeAdapter implements HttpClientAdapter {
  _FakeAdapter(this._handler);

  final FutureOr<ResponseBody> Function(RequestOptions options) _handler;

  RequestOptions? lastRequest;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastRequest = options;
    return _handler(options);
  }

  @override
  void close({bool force = false}) {}
}

ResponseBody _jsonResponse(int statusCode, Map<String, dynamic> body) {
  return ResponseBody.fromString(
    jsonEncode(body),
    statusCode,
    headers: <String, List<String>>{
      Headers.contentTypeHeader: <String>['application/problem+json'],
    },
  );
}

ResponseBody _problem(int statusCode, String code) {
  return _jsonResponse(statusCode, <String, dynamic>{
    'type': 'about:blank',
    'title': 'error de prueba',
    'code': code,
    'detail': 'detalle de prueba',
  });
}

DioCatalogRepository _repositoryWith(_FakeAdapter adapter) {
  final Dio dio = createMeloraDio(platformName: 'windows');
  dio.httpClientAdapter = adapter;
  return DioCatalogRepository(dio);
}

Map<String, dynamic> _validArtistListBody() {
  return <String, dynamic>{
    'items': <Map<String, dynamic>>[
      <String, dynamic>{
        'id': 'artist-1',
        'name': 'Test Artist',
        'disambiguation': null,
      },
    ],
    'next_cursor': null,
  };
}

void main() {
  group('GET /api/v1/artists', () {
    test('200 bien formado -> ArtistListSuccess', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validArtistListBody()),
      );
      final ArtistListResult result = await _repositoryWith(
        adapter,
      ).listArtists(baseUrl: 'https://music.melora.io');

      expect(result, isA<ArtistListSuccess>());
      final ArtistListSuccess success = result as ArtistListSuccess;
      expect(success.response.items, hasLength(1));
      expect(success.response.items.single.id, 'artist-1');

      // La ruta en sí nunca se afirmaba aquí: un doble que sólo revisa el
      // cuerpo de la respuesta no vería un `baseUrl + ruta` mal construido
      // (el fallo real de M13, commit 73320a0, fue justo ese, en otro
      // repositorio, y ninguna prueba de su clase lo cazó).
      expect(
        adapter.lastRequest?.uri.toString(),
        'https://music.melora.io/api/v1/artists',
      );
      expect(adapter.lastRequest?.method, 'GET');
    });

    test('limit y cursor viajan como query parameters', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, _validArtistListBody()),
      );
      await _repositoryWith(adapter).listArtists(
        baseUrl: 'https://music.melora.io',
        limit: 25,
        cursor: 'opaque-cursor-xyz',
      );

      expect(
        adapter.lastRequest?.uri.path,
        '/api/v1/artists',
      );
      expect(adapter.lastRequest?.method, 'GET');
      expect(adapter.lastRequest?.queryParameters['limit'], 25);
      // El cursor se reenvía tal cual: nunca se interpreta ni se reconstruye.
      expect(
        adapter.lastRequest?.queryParameters['cursor'],
        'opaque-cursor-xyz',
      );
    });

    test('404 not_found -> ArtistListFailure(notFound)', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _problem(404, 'not_found'),
      );
      final ArtistListResult result = await _repositoryWith(
        adapter,
      ).listArtists(baseUrl: 'https://music.melora.io');

      expect((result as ArtistListFailure).code, CatalogErrorCode.notFound);
    });

    test(
      '400 validation.invalid_cursor -> ArtistListFailure(invalidCursor)',
      () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _problem(400, 'validation.invalid_cursor'),
        );
        final ArtistListResult result = await _repositoryWith(
          adapter,
        ).listArtists(baseUrl: 'https://music.melora.io');

        expect(
          (result as ArtistListFailure).code,
          CatalogErrorCode.invalidCursor,
        );
      },
    );

    test('503 unavailable -> ArtistListFailure(unavailable)', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _problem(503, 'unavailable'),
      );
      final ArtistListResult result = await _repositoryWith(
        adapter,
      ).listArtists(baseUrl: 'https://music.melora.io');

      expect((result as ArtistListFailure).code, CatalogErrorCode.unavailable);
    });

    test('sin respuesta (fallo de transporte) -> network', () async {
      final _FakeAdapter adapter = _FakeAdapter((options) {
        throw DioException.connectionError(
          requestOptions: options,
          reason: 'sin conexión',
        );
      });
      final ArtistListResult result = await _repositoryWith(
        adapter,
      ).listArtists(baseUrl: 'https://music.melora.io');

      expect((result as ArtistListFailure).code, CatalogErrorCode.network);
    });

    test('200 con forma inesperada -> invalidResponse, no lanza', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _jsonResponse(200, <String, dynamic>{'not_items': true}),
      );
      final ArtistListResult result = await _repositoryWith(
        adapter,
      ).listArtists(baseUrl: 'https://music.melora.io');

      expect(
        (result as ArtistListFailure).code,
        CatalogErrorCode.invalidResponse,
      );
    });
  });

  group(
    'GET /api/v1/artists/{id} y /api/v1/albums/{id}: mismos tres códigos',
    () {
      test('getArtist: 404 -> ArtistDetailFailure(notFound)', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _problem(404, 'not_found'),
        );
        final ArtistDetailResult result = await _repositoryWith(
          adapter,
        ).getArtist(baseUrl: 'https://music.melora.io', artistId: 'nope');

        expect((result as ArtistDetailFailure).code, CatalogErrorCode.notFound);
        // La ruta en sí, no sólo el cuerpo: ver "GET /api/v1/artists" más
        // arriba sobre por qué hace falta.
        expect(
          adapter.lastRequest?.uri.toString(),
          'https://music.melora.io/api/v1/artists/nope',
        );
        expect(adapter.lastRequest?.method, 'GET');
      });

      test('getAlbum: 503 -> AlbumDetailFailure(unavailable)', () async {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _problem(503, 'unavailable'),
        );
        final AlbumDetailResult result = await _repositoryWith(
          adapter,
        ).getAlbum(baseUrl: 'https://music.melora.io', albumId: 'nope');

        expect(
          (result as AlbumDetailFailure).code,
          CatalogErrorCode.unavailable,
        );
        expect(
          adapter.lastRequest?.uri.toString(),
          'https://music.melora.io/api/v1/albums/nope',
        );
        expect(adapter.lastRequest?.method, 'GET');
      });
    },
  );

  group(
    'cuánto pide esperar el servidor: cabecera y cuerpo no son lo mismo',
    () {
      // El sondeo de álbum (ADR-0009 §1) decide con esto cuándo reintentar, y
      // el servidor no usa siempre el mismo sitio. Medido el 2026-10-11:
      // `rate_limit.py:201` pone cabecera y campo en su `429`, pero el `503`
      // de catálogo pone **solo** el campo (`routes/catalog.py:129`), porque
      // `problem_response` no emite cabecera. Leyendo solo la cabecera, la
      // sugerencia del `503` se perdía en silencio.

      Future<AlbumDetailFailure> fallarCon(ResponseBody respuesta) async {
        final AlbumDetailResult resultado = await _repositoryWith(
          _FakeAdapter((_) => respuesta),
        ).getAlbum(baseUrl: 'https://music.melora.io', albumId: 'album-1');
        return resultado as AlbumDetailFailure;
      }

      test('503 con solo retry_after_s en el cuerpo: se lee igual', () async {
        final AlbumDetailFailure fallo = await fallarCon(
          _jsonResponse(503, <String, dynamic>{
            'type': 'about:blank',
            'title': 'No disponible',
            'code': 'unavailable',
            'detail': 'detalle de prueba',
            // Tal cual lo manda el servidor hoy: número, no texto, y sin
            // cabecera que lo acompañe.
            'retry_after_s': 5,
          }),
        );

        expect(
          fallo.retryAfter,
          const Duration(seconds: 5),
          reason:
              'el servidor pidió 5 s en el cuerpo; ignorarlos deja al sondeo '
              'esperando su propio backoff de 10-20-40 s',
        );
      });

      test('la cabecera gana cuando vienen las dos', () async {
        final AlbumDetailFailure fallo = await fallarCon(
          ResponseBody.fromString(
            jsonEncode(<String, dynamic>{
              'type': 'about:blank',
              'title': 'Demasiadas peticiones',
              'code': 'rate_limited',
              'detail': 'detalle de prueba',
              'retry_after_s': 30,
            }),
            429,
            headers: <String, List<String>>{
              Headers.contentTypeHeader: <String>['application/problem+json'],
              'retry-after': <String>['7'],
            },
          ),
        );

        expect(
          fallo.retryAfter,
          const Duration(seconds: 7),
          reason:
              'la cabecera es el mecanismo HTTP estándar y lo que vería un '
              'intermediario, así que manda sobre el campo del cuerpo',
        );
      });

      test(
        'sin ninguno de los dos: null, y quien llama usa su backoff',
        () async {
          final AlbumDetailFailure fallo = await fallarCon(
            _problem(503, 'unavailable'),
          );

          expect(fallo.retryAfter, isNull);
        },
      );
    },
  );
}
