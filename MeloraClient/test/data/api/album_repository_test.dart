// Pruebas de `DioAlbumRepository` (vista única de álbum, §2.1): la ruta
// `GET /api/v1/albums/{ref}` con la referencia codificada, y la traducción de
// los fallos HTTP a `ExternalPageError`. Mismo doble de transporte que
// `external_page_repository_test.dart`.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/external_page_repository.dart';

import '../../support/album_page_json.dart';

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

DioAlbumRepository _repositoryWith(_FakeAdapter adapter) {
  final Dio dio = createMeloraDio(platformName: 'windows');
  dio.httpClientAdapter = adapter;
  return DioAlbumRepository(dio);
}

const String _server = 'https://music.melora.io/';

Future<ExternalPageError> _errorFor(
  FutureOr<ResponseBody> Function(RequestOptions options) handler,
) async {
  final ExternalPageResult<AlbumPage> result = await _repositoryWith(
    _FakeAdapter(handler),
  ).page(baseUrl: _server, ref: 'al-1');
  return (result as ExternalPageFailure<AlbumPage>).error;
}

void main() {
  group('GET /api/v1/albums/{ref}', () {
    test('pide la ruta con la ref de un UUID y parsea la página', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _json(200, albumPageJson(title: 'Back In Black')),
      );

      final ExternalPageResult<AlbumPage> result = await _repositoryWith(
        adapter,
      ).page(baseUrl: _server, ref: 'al-1');

      expect(
        (result as ExternalPageSuccess<AlbumPage>).page.album?.title,
        'Back In Black',
      );
      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io/api/v1/albums/al-1',
      );
      expect(adapter.requests.single.method, 'GET');
    });

    test('la ref ytm: se codifica como un solo segmento de ruta', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _json(200, albumPageJson()),
      );

      await _repositoryWith(
        adapter,
      ).page(baseUrl: 'https://music.melora.io', ref: 'ytm:MPREb_abc-DEF_123');

      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io/api/v1/albums/ytm%3AMPREb_abc-DEF_123',
      );
    });

    test('404 -> notFound, 422 -> invalidBrowseId, 503 -> unavailable', () async {
      for (final (int code, ExternalPageError error)
          in <(int, ExternalPageError)>[
            (404, ExternalPageError.notFound),
            (422, ExternalPageError.invalidBrowseId),
            (503, ExternalPageError.unavailable),
          ]) {
        expect(
          await _errorFor((_) => _json(code, <String, dynamic>{})),
          error,
          reason: '$code',
        );
      }
    });

    test('otro código de servidor (500) -> network', () async {
      expect(
        await _errorFor((_) => _json(500, <String, dynamic>{})),
        ExternalPageError.network,
      );
    });

    test('sin respuesta (fallo de transporte) -> network', () async {
      expect(
        await _errorFor((RequestOptions options) {
          throw DioException.connectionError(
            requestOptions: options,
            reason: 'sin conexión',
          );
        }),
        ExternalPageError.network,
      );
    });

    test('200 que no es un objeto o con forma rota -> invalidResponse', () async {
      expect(
        await _errorFor((_) => _json(200, <dynamic>[])),
        ExternalPageError.invalidResponse,
      );
      expect(
        await _errorFor(
          (_) => _json(200, albumPageJson()..remove('external')),
        ),
        ExternalPageError.invalidResponse,
      );
    });
  });
}
