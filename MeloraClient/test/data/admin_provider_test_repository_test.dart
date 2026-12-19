// POST /admin/providers/{id}/test. Los cuerpos son los que emite el
// servidor: 200 con `result`, 429 problem+json con `retry_after_s`.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_providers_repository.dart';

class _Adapter implements HttpClientAdapter {
  _Adapter(this.status, this.body, [this.headers = const <String, String>{}]);

  final int status;
  final Object? body;
  final Map<String, String> headers;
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
        for (final MapEntry<String, String> h in headers.entries)
          h.key: <String>[h.value],
      },
    );
  }
}

Future<ProviderTestOutcome> _test(_Adapter adapter, ProviderKind kind) =>
    DioAdminProvidersRepository(
      Dio()..httpClientAdapter = adapter,
    ).testProvider(baseUrl: 'http://melora.test/', kind: kind);

Map<String, dynamic> _ok() => <String, dynamic>{
  'provider': 'lastfm',
  'result': 'failed',
  'reason': 'invalid_key',
  'latency_ms': null,
  'checked_at': '2026-11-12T12:00:00Z',
};

void main() {
  test('POST sin cuerpo a la ruta de cada proveedor', () async {
    final Map<ProviderKind, String> paths = <ProviderKind, String>{
      ProviderKind.youtubeMusic: 'youtube_music',
      ProviderKind.spotifyImport: 'spotify_import',
      ProviderKind.lastfm: 'lastfm',
    };
    for (final MapEntry<ProviderKind, String> entry in paths.entries) {
      final _Adapter adapter = _Adapter(200, _ok());
      await _test(adapter, entry.key);
      expect(adapter.calls.single.method, 'POST');
      expect(
        adapter.calls.single.uri.toString(),
        'http://melora.test/api/v1/admin/providers/${entry.value}/test',
      );
      expect(adapter.calls.single.data, isNull);
    }
  });

  test('el Test de ListenBrainz espera más que el plazo general', () async {
    final _Adapter adapter = _Adapter(200, _ok());
    await _test(adapter, ProviderKind.listenbrainz);
    expect(
      adapter.calls.single.uri.toString(),
      'http://melora.test/api/v1/admin/providers/listenbrainz/test',
    );
    expect(
      adapter.calls.single.receiveTimeout,
      kListenbrainzTestReceiveTimeout,
    );
    expect(
      adapter.calls.single.receiveTimeout! >= const Duration(seconds: 190),
      isTrue,
    );
  });

  test('los demas Tests no cambian el plazo del cliente', () async {
    for (final ProviderKind kind in <ProviderKind>[
      ProviderKind.youtubeMusic,
      ProviderKind.spotifyImport,
      ProviderKind.lastfm,
    ]) {
      final _Adapter adapter = _Adapter(200, _ok());
      await _test(adapter, kind);
      expect(adapter.calls.single.receiveTimeout, isNull);
    }
  });

  test('200 failed con motivo', () async {
    final ProviderTestOutcome outcome = await _test(
      _Adapter(200, _ok()),
      ProviderKind.lastfm,
    );
    expect(outcome, isA<ProviderTestDone>());
    final ProviderTestDone done = outcome as ProviderTestDone;
    expect(done.verdict, ProviderTestVerdict.failed);
    expect(done.reason, 'invalid_key');
    expect(done.latencyMs, isNull);
  });

  test('200 not_run es un veredicto, no un error', () async {
    final ProviderTestOutcome outcome = await _test(
      _Adapter(200, <String, dynamic>{..._ok(), 'result': 'not_run'}),
      ProviderKind.lastfm,
    );
    expect((outcome as ProviderTestDone).verdict, ProviderTestVerdict.notRun);
  });

  test('429 toma retry_after_s del cuerpo', () async {
    final ProviderTestOutcome outcome = await _test(
      _Adapter(
        429,
        <String, dynamic>{
          'code': 'provider_test.rate_limited',
          'retry_after_s': 42,
        },
        <String, String>{'retry-after': '40'},
      ),
      ProviderKind.youtubeMusic,
    );
    expect((outcome as ProviderTestCoolingDown).retryAfterSeconds, 42);
  });

  test(
    '429 sin retry_after_s usa la cabecera y, sin ella, un minuto',
    () async {
      final ProviderTestOutcome fromHeader = await _test(
        _Adapter(
          429,
          <String, dynamic>{'code': 'provider_test.rate_limited'},
          <String, String>{'retry-after': '17'},
        ),
        ProviderKind.youtubeMusic,
      );
      expect((fromHeader as ProviderTestCoolingDown).retryAfterSeconds, 17);

      final ProviderTestOutcome fallback = await _test(
        _Adapter(429, <String, dynamic>{'code': 'provider_test.rate_limited'}),
        ProviderKind.youtubeMusic,
      );
      expect(
        (fallback as ProviderTestCoolingDown).retryAfterSeconds,
        defaultProviderTestCooldownSeconds,
      );
    },
  );

  test('403 es «forbidden», no un fallo de red', () async {
    expect(
      await _test(
        _Adapter(403, <String, dynamic>{'code': 'x'}),
        ProviderKind.lastfm,
      ),
      isA<ProviderTestForbidden>(),
    );
    final AdminProvidersResult list = await DioAdminProvidersRepository(
      Dio()..httpClientAdapter = _Adapter(403, <String, dynamic>{'code': 'x'}),
    ).fetchProviders(baseUrl: 'http://melora.test/');
    expect(list, isA<AdminProvidersForbidden>());
  });

  test(
    '404, 503 y un cuerpo que no es el contrato son «unreachable»',
    () async {
      for (final int status in <int>[404, 503]) {
        expect(
          await _test(
            _Adapter(status, <String, dynamic>{'code': 'x'}),
            ProviderKind.lastfm,
          ),
          isA<ProviderTestUnreachable>(),
        );
      }
      expect(
        await _test(
          _Adapter(200, <String, dynamic>{'result': 'maybe'}),
          ProviderKind.lastfm,
        ),
        isA<ProviderTestUnreachable>(),
      );
    },
  );
}
