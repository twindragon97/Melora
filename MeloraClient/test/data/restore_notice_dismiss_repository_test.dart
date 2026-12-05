import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/restore_notice_dismiss_repository.dart';

class _RawAdapter implements HttpClientAdapter {
  _RawAdapter(this.statusCode, this.rawBody, {this.contentType});

  final int statusCode;
  final String rawBody;
  final String? contentType;
  RequestOptions? seen;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    seen = options;
    return ResponseBody.fromString(
      rawBody,
      statusCode,
      headers: <String, List<String>>{
        if (contentType != null)
          Headers.contentTypeHeader: <String>[contentType!],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

Future<RestoreNoticeDismissResult> dismissAnswering(
  int statusCode,
  String rawBody, {
  String? contentType = 'application/problem+json',
  HttpClientAdapter? adapter,
}) {
  final HttpClientAdapter used =
      adapter ?? _RawAdapter(statusCode, rawBody, contentType: contentType);
  final Dio dio = Dio()..httpClientAdapter = used;
  return DioRestoreNoticeDismissRepository(dio).dismiss(baseUrl: 'http://srv/');
}

void main() {
  test(
    '204 es retirado, y la llamada es un POST sin cuerpo a su ruta',
    () async {
      final _RawAdapter adapter = _RawAdapter(204, '');
      final RestoreNoticeDismissResult result = await dismissAnswering(
        204,
        '',
        adapter: adapter,
      );
      expect(result, isA<RestoreNoticeDismissed>());
      expect(adapter.seen!.method, 'POST');
      expect(
        adapter.seen!.uri.toString(),
        'http://srv/api/v1/admin/backups/restore-notice/dismiss',
      );
      expect(adapter.seen!.data, isNull);
    },
  );

  test('403 es fallo prohibido y no reintentable', () async {
    final RestoreNoticeDismissResult result = await dismissAnswering(
      403,
      '{"type":"about:blank","title":"Forbidden","status":403,'
      '"code":"forbidden"}',
    );
    final RestoreNoticeDismissFailure failure =
        result as RestoreNoticeDismissFailure;
    expect(failure.statusCode, 403);
    expect(failure.code, 'forbidden');
    expect(failure.isForbidden, isTrue);
    expect(failure.canRetry, isFalse);
  });

  test('503 unavailable lleva su código y es reintentable', () async {
    final RestoreNoticeDismissResult result = await dismissAnswering(
      503,
      '{"title":"Service Unavailable","status":503,"code":"unavailable"}',
    );
    final RestoreNoticeDismissFailure failure =
        result as RestoreNoticeDismissFailure;
    expect(failure.statusCode, 503);
    expect(failure.code, 'unavailable');
    expect(failure.canRetry, isTrue);
    expect(failure.isUnremovable, isFalse);
  });

  test('503 restore_notice_unremovable no es reintentable', () async {
    final RestoreNoticeDismissResult result = await dismissAnswering(
      503,
      '{"title":"Service Unavailable","status":503,'
      '"code":"backup.restore_notice_unremovable"}',
    );
    final RestoreNoticeDismissFailure failure =
        result as RestoreNoticeDismissFailure;
    expect(failure.code, 'backup.restore_notice_unremovable');
    expect(failure.isUnremovable, isTrue);
    expect(failure.canRetry, isFalse);
  });

  test('503 restore_notice_unverifiable no es reintentable', () async {
    final RestoreNoticeDismissResult result = await dismissAnswering(
      503,
      '{"title":"Service Unavailable","status":503,'
      '"code":"backup.restore_notice_unverifiable"}',
    );
    final RestoreNoticeDismissFailure failure =
        result as RestoreNoticeDismissFailure;
    expect(failure.statusCode, 503);
    expect(failure.code, 'backup.restore_notice_unverifiable');
    expect(failure.isUnverifiable, isTrue);
    expect(failure.isUnremovable, isFalse);
    expect(failure.canRetry, isFalse);
  });

  test('503 unavailable se distingue de no haber respuesta', () async {
    final RestoreNoticeDismissFailure unavailable =
        await dismissAnswering(
              503,
              '{"title":"Service Unavailable","status":503,'
              '"code":"unavailable"}',
            )
            as RestoreNoticeDismissFailure;
    const RestoreNoticeDismissFailure noAnswer = RestoreNoticeDismissFailure();

    expect(unavailable.canRetry, isTrue);
    expect(noAnswer.canRetry, isTrue);
    expect(unavailable.hasResponse, isTrue);
    expect(noAnswer.hasResponse, isFalse);
  });

  test('un cuerpo que no es JSON no tira: fallo sin code', () async {
    final RestoreNoticeDismissResult result = await dismissAnswering(
      503,
      'upstream down',
      contentType: 'text/plain',
    );
    final RestoreNoticeDismissFailure failure =
        result as RestoreNoticeDismissFailure;
    expect(failure.statusCode, 503);
    expect(failure.code, isNull);
  });
}
