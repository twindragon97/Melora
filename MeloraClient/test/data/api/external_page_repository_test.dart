// Pruebas de `DioExternalPageRepository` (M7 §3.1.1): validación de
// `browse_id` sin red y traducción de 404 / 422 / `unavailable` /
// `rate_limited`. Mismo doble de transporte que `catalog_repository_test`.

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';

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

DioExternalPageRepository _repositoryWith(_FakeAdapter adapter) {
  final Dio dio = createMeloraDio(platformName: 'windows');
  dio.httpClientAdapter = adapter;
  return DioExternalPageRepository(dio);
}

const String _server = 'https://music.melora.io/';
const String _artistId = 'UCaaaaaaaaaaaaaaaaaaaaaa';
const String _albumId = 'MPREb_abc-DEF_123';

Map<String, dynamic> _artistBody(String status) => <String, dynamic>{
  'artist': <String, dynamic>{'browse_id': _artistId, 'name': 'AC/DC'},
  'top_tracks': <dynamic>[],
  'albums': <dynamic>[],
  'singles': <dynamic>[],
  'related': <dynamic>[],
  'external': <String, dynamic>{'status': status},
};

void main() {
  group('artist', () {
    test('pide la ruta correcta y parsea', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _json(200, _artistBody('ok')),
      );
      final ExternalPageResult<ExternalArtistPage> result =
          await _repositoryWith(
            adapter,
          ).artist(baseUrl: _server, browseId: _artistId);

      expect(result, isA<ExternalPageSuccess<ExternalArtistPage>>());
      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io/api/v1/external/artists/$_artistId',
      );
      expect(adapter.requests.single.method, 'GET');
    });
    test('manda language como parámetro de consulta', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _json(200, _artistBody('ok')),
      );
      await _repositoryWith(
        adapter,
      ).artist(baseUrl: _server, browseId: _artistId, language: 'en');

      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io/api/v1/external/artists/$_artistId'
        '?language=en',
      );
    });

    test('browse_id fuera de formato falla sin red', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _json(200, _artistBody('ok')),
      );
      final DioExternalPageRepository repository = _repositoryWith(adapter);
      for (final String bad in <String>[
        '',
        'UCshort',
        '${_artistId}x',
        'MPREb_aaaaaaaaaaaaaaaaaaaaaa',
        'UCaaaaaaaaaaaaaaaaaaaa/..',
        'UCaaaaaaaaaaaaaaaaaaaa?x',
        'UCaaaaaaaaaaaaaaaaaaaa\n',
      ]) {
        final ExternalPageResult<ExternalArtistPage> result = await repository
            .artist(baseUrl: _server, browseId: bad);
        expect(
          (result as ExternalPageFailure<ExternalArtistPage>).error,
          ExternalPageError.invalidBrowseId,
          reason: bad,
        );
      }
      expect(adapter.requests, isEmpty);
    });

    test('unavailable y rate_limited son éxito con estado', () async {
      for (final (String wire, ExternalStatus expected)
          in <(String, ExternalStatus)>[
            ('unavailable', ExternalStatus.unavailable),
            ('rate_limited', ExternalStatus.rateLimited),
          ]) {
        final _FakeAdapter adapter = _FakeAdapter(
          (_) => _json(200, <String, dynamic>{
            'external': <String, dynamic>{'status': wire},
          }),
        );
        final ExternalPageResult<ExternalArtistPage> result =
            await _repositoryWith(
              adapter,
            ).artist(baseUrl: _server, browseId: _artistId);
        expect(
          (result as ExternalPageSuccess<ExternalArtistPage>)
              .page
              .externalStatus,
          expected,
        );
      }
    });

    test('404, 422, 503, 500 y cuerpo roto', () async {
      final Map<int, ExternalPageError> expected = <int, ExternalPageError>{
        404: ExternalPageError.notFound,
        422: ExternalPageError.invalidBrowseId,
        503: ExternalPageError.unavailable,
        500: ExternalPageError.network,
      };
      for (final MapEntry<int, ExternalPageError> entry in expected.entries) {
        final ExternalPageResult<ExternalArtistPage> result =
            await _repositoryWith(
              _FakeAdapter((_) => _json(entry.key, <String, dynamic>{})),
            ).artist(baseUrl: _server, browseId: _artistId);
        expect(
          (result as ExternalPageFailure<ExternalArtistPage>).error,
          entry.value,
          reason: '${entry.key}',
        );
      }
      final ExternalPageResult<ExternalArtistPage> broken =
          await _repositoryWith(
            _FakeAdapter((_) => _json(200, <String, dynamic>{'x': 1})),
          ).artist(baseUrl: _server, browseId: _artistId);
      expect(
        (broken as ExternalPageFailure<ExternalArtistPage>).error,
        ExternalPageError.invalidResponse,
      );
    });
  });

  group('album', () {
    test('pide la ruta correcta y parsea', () async {
      final _FakeAdapter adapter = _FakeAdapter(
        (_) => _json(200, <String, dynamic>{
          'album': <String, dynamic>{
            'browse_id': _albumId,
            'title': 'T',
            'artists': <dynamic>['A'],
            'year': 1980,
          },
          'tracks': <dynamic>[],
          'external': <String, dynamic>{'status': 'ok'},
        }),
      );
      final ExternalPageResult<ExternalAlbumPage> result =
          await _repositoryWith(
            adapter,
          ).album(baseUrl: _server, browseId: _albumId);

      expect(
        (result as ExternalPageSuccess<ExternalAlbumPage>).page.album?.year,
        1980,
      );
      expect(
        adapter.requests.single.uri.toString(),
        'https://music.melora.io/api/v1/external/albums/$_albumId',
      );
    });

    test('browse_id fuera de formato falla sin red', () async {
      final _FakeAdapter adapter = _FakeAdapter((_) => _json(200, {}));
      final DioExternalPageRepository repository = _repositoryWith(adapter);
      for (final String bad in <String>[
        '',
        'MPREb_',
        _artistId,
        'MPREb_a/b',
        'MPREb_${'a' * 33}',
        'mpreb_abc',
      ]) {
        final ExternalPageResult<ExternalAlbumPage> result = await repository
            .album(baseUrl: _server, browseId: bad);
        expect(
          (result as ExternalPageFailure<ExternalAlbumPage>).error,
          ExternalPageError.invalidBrowseId,
          reason: bad,
        );
      }
      expect(adapter.requests, isEmpty);
    });

    test('404 y 422 se traducen', () async {
      for (final (int code, ExternalPageError error)
          in <(int, ExternalPageError)>[
            (404, ExternalPageError.notFound),
            (422, ExternalPageError.invalidBrowseId),
          ]) {
        final ExternalPageResult<ExternalAlbumPage> result =
            await _repositoryWith(
              _FakeAdapter((_) => _json(code, <String, dynamic>{})),
            ).album(baseUrl: _server, browseId: _albumId);
        expect((result as ExternalPageFailure<ExternalAlbumPage>).error, error);
      }
    });
  });
}
