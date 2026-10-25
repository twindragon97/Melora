// Rotar, pausar y reanudar (M15 C1, ADR-0028 §6): ruta, método, cuerpo y
// traducción de 404, 409 (dos códigos) y 429 de `download_queue_repository.dart`.
library;

import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/download_queue_repository.dart';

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

({DownloadQueueRepository repository, _FixedAdapter adapter}) _repo(
  int? statusCode,
  Object? body,
) {
  final Dio dio = Dio(
    BaseOptions(validateStatus: (int? s) => s != null && s < 300),
  );
  final _FixedAdapter adapter = _FixedAdapter(statusCode, body);
  dio.httpClientAdapter = adapter;
  return (repository: DioDownloadQueueRepository(dio), adapter: adapter);
}

const String _base = 'https://music.melora.io/';
const Map<String, Object?> _rotated = <String, Object?>{
  'revision': 7,
  'version': 415,
};

Map<String, Object?> _problem(String code) => <String, Object?>{'code': code};

Future<DownloadQueueErrorCode> _rotateJobError(
  int? status,
  Object? body,
) async {
  final RotateResult result = await _repo(
    status,
    body,
  ).repository.rotateJob(baseUrl: _base, jobId: 'job-1');
  return (result as RotateFailure).code;
}

Future<DownloadQueueErrorCode> _rotateBulkError(
  int? status,
  Object? body,
) async {
  final RotateResult result = await _repo(
    status,
    body,
  ).repository.rotateBulkItem(baseUrl: _base, bulkId: 'b1', trackId: 't1');
  return (result as RotateFailure).code;
}

void main() {
  group('rotateBulkItem', () {
    test('POST a la ruta del lote con track_id en el cuerpo; lee revision y '
        'version', () async {
      final r = _repo(200, _rotated);
      final RotateResult result = await r.repository.rotateBulkItem(
        baseUrl: _base,
        bulkId: 'b 1',
        trackId: 't-9',
      );

      expect(r.adapter.lastRequest!.method, 'POST');
      expect(
        r.adapter.lastRequest!.uri.toString(),
        'https://music.melora.io/api/v1/me/bulk-downloads/b%201/rotate',
      );
      expect(r.adapter.lastRequest!.data, <String, dynamic>{'track_id': 't-9'});
      final RotateSuccess success = result as RotateSuccess;
      expect(success.response.revision, 7);
      expect(success.response.version, 415);
    });

    test('con external_video_id manda solo ese campo (D-243)', () async {
      final r = _repo(200, _rotated);
      await r.repository.rotateBulkItem(
        baseUrl: _base,
        bulkId: 'b1',
        externalVideoId: 'vid-1',
      );

      expect(r.adapter.lastRequest!.data, <String, dynamic>{
        'external_video_id': 'vid-1',
      });
    });

    test('404, 409 not_queued y 429 se traducen', () async {
      expect(
        await _rotateBulkError(404, _problem('not_found')),
        DownloadQueueErrorCode.notFound,
      );
      expect(
        await _rotateBulkError(409, _problem('conflict.not_queued')),
        DownloadQueueErrorCode.notQueued,
      );
      expect(
        await _rotateBulkError(429, _problem('rate_limited')),
        DownloadQueueErrorCode.rateLimited,
      );
    });
  });

  group('rotateJob', () {
    test('POST a la ruta del job sin cuerpo', () async {
      final r = _repo(200, _rotated);
      final RotateResult result = await r.repository.rotateJob(
        baseUrl: _base,
        jobId: 'job-1',
      );

      expect(r.adapter.lastRequest!.method, 'POST');
      expect(
        r.adapter.lastRequest!.uri.toString(),
        'https://music.melora.io/api/v1/me/downloads/job-1/rotate',
      );
      expect(r.adapter.lastRequest!.data, isNull);
      expect(result, isA<RotateSuccess>());
    });

    test('404, 409 not_queued, 409 not_in_bulk y 429 se traducen', () async {
      expect(
        await _rotateJobError(404, _problem('not_found')),
        DownloadQueueErrorCode.notFound,
      );
      expect(
        await _rotateJobError(409, _problem('conflict.not_queued')),
        DownloadQueueErrorCode.notQueued,
      );
      expect(
        await _rotateJobError(409, _problem('conflict.not_in_bulk')),
        DownloadQueueErrorCode.notInBulk,
      );
      expect(
        await _rotateJobError(429, _problem('rate_limited')),
        DownloadQueueErrorCode.rateLimited,
      );
    });

    test('409 con un código desconocido, sin red y cuerpo roto', () async {
      expect(
        await _rotateJobError(409, _problem('otra.cosa')),
        DownloadQueueErrorCode.invalidResponse,
      );
      expect(await _rotateJobError(null, null), DownloadQueueErrorCode.network);
      expect(
        await _rotateJobError(200, <String, Object?>{'revision': 'x'}),
        DownloadQueueErrorCode.invalidResponse,
      );
    });
  });

  group('pausar y reanudar', () {
    test('pause: POST a /pause y lee paused_by_you true', () async {
      final r = _repo(200, <String, Object?>{
        'paused_by_you': true,
        'version': 12,
      });
      final PauseResult result = await r.repository.pauseDownloads(
        baseUrl: _base,
      );

      expect(r.adapter.lastRequest!.method, 'POST');
      expect(
        r.adapter.lastRequest!.uri.toString(),
        'https://music.melora.io/api/v1/me/downloads/pause',
      );
      final PauseSuccess success = result as PauseSuccess;
      expect(success.response.pausedByYou, isTrue);
      expect(success.response.version, 12);
    });

    test('resume: POST a /resume y lee paused_by_you false', () async {
      final r = _repo(200, <String, Object?>{
        'paused_by_you': false,
        'version': 13,
      });
      final PauseResult result = await r.repository.resumeDownloads(
        baseUrl: _base,
      );

      expect(
        r.adapter.lastRequest!.uri.toString(),
        'https://music.melora.io/api/v1/me/downloads/resume',
      );
      final PauseSuccess success = result as PauseSuccess;
      expect(success.response.pausedByYou, isFalse);
      expect(success.response.version, 13);
    });

    test('404, 429, sin red y cuerpo roto se traducen en los dos', () async {
      final List<
        Future<PauseResult> Function(DownloadQueueRepository repository)
      >
      calls = <Future<PauseResult> Function(DownloadQueueRepository)>[
        (DownloadQueueRepository repo) => repo.pauseDownloads(baseUrl: _base),
        (DownloadQueueRepository repo) => repo.resumeDownloads(baseUrl: _base),
      ];
      for (final Future<PauseResult> Function(DownloadQueueRepository) call
          in calls) {
        Future<DownloadQueueErrorCode> codeOf(
          int? status,
          Object? body,
        ) async =>
            ((await call(_repo(status, body).repository)) as PauseFailure).code;

        expect(
          await codeOf(404, _problem('not_found')),
          DownloadQueueErrorCode.notFound,
        );
        expect(
          await codeOf(429, _problem('rate_limited')),
          DownloadQueueErrorCode.rateLimited,
        );
        expect(await codeOf(null, null), DownloadQueueErrorCode.network);
        expect(
          await codeOf(200, <String, Object?>{'version': 1}),
          DownloadQueueErrorCode.invalidResponse,
        );
      }
    });
  });
}
