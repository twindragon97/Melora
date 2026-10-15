// `POST /me/downloads/search-result` (M7 C6, m7-search.md §3.1.4): cada código
// estable llega como su valor del enum -- no como `network`, que la pantalla
// explicaría como «servidor inaccesible» -- y se distingue por el `code` y no
// por el estado HTTP, porque varios códigos comparten estado.

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body);

  final int? statusCode;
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
    if (statusCode == null) {
      throw DioException.connectionError(
        requestOptions: options,
        reason: 'sin red',
      );
    }
    return ResponseBody.fromString(
      body == null ? '' : jsonEncode(body),
      statusCode!,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }
}

({DioExternalDownloadRepository repository, _FixedAdapter adapter}) _repo(
  int? statusCode,
  Object? body,
) {
  final _FixedAdapter adapter = _FixedAdapter(statusCode, body);
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  )..httpClientAdapter = adapter;
  return (repository: DioExternalDownloadRepository(dio), adapter: adapter);
}

Future<ExternalDownloadResult> _call(int? status, Object? body) => _repo(
  status,
  body,
).repository.requestDownload(baseUrl: 'http://x/', videoId: 'abcdefghijk');

void main() {
  const Map<String, (int, ExternalDownloadErrorCode)> expected =
      <String, (int, ExternalDownloadErrorCode)>{
        'validation_error': (422, ExternalDownloadErrorCode.validationError),
        'rate_limited': (429, ExternalDownloadErrorCode.rateLimited),
        'search_result_click_in_flight': (
          409,
          ExternalDownloadErrorCode.clickInFlight,
        ),
        'search_result_daily_cap_reached': (
          429,
          ExternalDownloadErrorCode.dailyCapReached,
        ),
        'too_many_active_requests': (
          429,
          ExternalDownloadErrorCode.tooManyActiveRequests,
        ),
        'video_not_official': (422, ExternalDownloadErrorCode.videoNotOfficial),
        'video_not_audio': (422, ExternalDownloadErrorCode.videoNotAudio),
        'video_duration_missing': (
          422,
          ExternalDownloadErrorCode.videoDurationMissing,
        ),
        'video_details_incomplete': (
          422,
          ExternalDownloadErrorCode.videoDetailsIncomplete,
        ),
        'provider_unavailable': (
          503,
          ExternalDownloadErrorCode.providerUnavailable,
        ),
        'unavailable': (503, ExternalDownloadErrorCode.unavailable),
      };

  for (final MapEntry<String, (int, ExternalDownloadErrorCode)> entry
      in expected.entries) {
    test(
      '${entry.key} (${entry.value.$1}) llega como ${entry.value.$2}',
      () async {
        final ExternalDownloadResult result = await _call(
          entry.value.$1,
          <String, dynamic>{'code': entry.key},
        );
        expect(result, isA<ExternalDownloadFailure>());
        expect((result as ExternalDownloadFailure).code, entry.value.$2);
      },
    );
  }

  test('el código manda sobre el estado: 429 distingue tres', () async {
    final List<ExternalDownloadErrorCode> codes = <ExternalDownloadErrorCode>[
      for (final String code in <String>[
        'rate_limited',
        'search_result_daily_cap_reached',
        'too_many_active_requests',
      ])
        ((await _call(429, <String, dynamic>{'code': code}))
                as ExternalDownloadFailure)
            .code,
    ];
    expect(codes.toSet().length, 3);
  });

  test('403 sin código conocido es forbidden', () async {
    final ExternalDownloadResult result = await _call(403, <String, dynamic>{
      'code': 'auth.forbidden',
    });
    expect(
      (result as ExternalDownloadFailure).code,
      ExternalDownloadErrorCode.forbidden,
    );
  });

  test('sin respuesta es network; un código desconocido, no', () async {
    expect(
      ((await _call(null, null)) as ExternalDownloadFailure).code,
      ExternalDownloadErrorCode.network,
    );
    expect(
      ((await _call(500, <String, dynamic>{'code': 'inventado'}))
              as ExternalDownloadFailure)
          .code,
      ExternalDownloadErrorCode.invalidResponse,
    );
  });

  test(
    '202 accepted: trae el cuerpo de /me/downloads y llama a su ruta',
    () async {
      final r = _repo(202, <String, dynamic>{
        'result': 'accepted',
        'download': <String, dynamic>{
          'job_id': 'j',
          'track_id': 't',
          'state': 'queued',
        },
      });
      final ExternalDownloadResult result = await r.repository.requestDownload(
        baseUrl: 'http://x/',
        videoId: 'abcdefghijk',
      );
      expect(
        (result as ExternalDownloadSuccess).response.result,
        DownloadResult.accepted,
      );
      expect(r.adapter.lastRequest!.method, 'POST');
      expect(
        r.adapter.lastRequest!.uri.toString(),
        'http://x/api/v1/me/downloads/search-result',
      );
      expect(r.adapter.lastRequest!.data, <String, dynamic>{
        'video_id': 'abcdefghijk',
      });
    },
  );

  group('fetchDownload', () {
    Future<ExternalDownloadPollResult> poll(int? status) => _repo(
      status,
      null,
    ).repository.fetchDownload(baseUrl: 'http://x', jobId: 'job-1');

    test('404, 401 y 403 paran el sondeo', () async {
      for (final int status in <int>[404, 401, 403]) {
        expect(
          await poll(status),
          isA<ExternalDownloadPollGone>(),
          reason: '$status',
        );
      }
    });

    test('503 y sin red siguen sondeando', () async {
      expect(await poll(503), isA<ExternalDownloadPollRetry>());
      expect(await poll(null), isA<ExternalDownloadPollRetry>());
    });
  });
}
