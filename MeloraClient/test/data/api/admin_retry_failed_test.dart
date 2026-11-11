// M24c-6 C6a: reintento masivo de admin en el repositorio. Los cuerpos tienen
// la forma que emite el servidor (§6.2 y §6.3.1): `retryable_failed` va en la
// RAÍZ del problem+json del 409.
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';

import '../../support/admin_queue_fixtures.dart';

const String _path = '/api/v1/admin/downloads/failed-jobs/retry';

ResponseBody _countChanged(int current) => queueJson(<String, Object?>{
  'code': 'downloads.retry_count_changed',
  'message': 'cambió',
  'retryable_failed': current,
}, 409);

void main() {
  Future<AdminRetryFailedResult> call(QueueHandler handler) =>
      AdminDownloadsQueueRepository(
        Dio()..httpClientAdapter = QueueAdapter(handler),
      ).retryFailedJobs(baseUrl: 'http://melora.test/', expected: 7);

  test('POST con {"expected": n} en la ruta del contrato', () async {
    final QueueAdapter adapter = QueueAdapter(
      (_) => queueJson(<String, Object?>{'retried_jobs': 7, 'requesters': 2}),
    );
    await AdminDownloadsQueueRepository(
      Dio()..httpClientAdapter = adapter,
    ).retryFailedJobs(baseUrl: 'http://melora.test', expected: 7);
    expect(adapter.requests.single.method, 'POST');
    expect(adapter.requests.single.uri.path, _path);
    expect(adapter.requests.single.data, <String, Object>{'expected': 7});
  });

  test('200 trae reintentados y cuentas', () async {
    final AdminRetryFailedResult result = await call(
      (_) => queueJson(<String, Object?>{'retried_jobs': 7, 'requesters': 2}),
    );
    final AdminRetryFailedApplied applied = result as AdminRetryFailedApplied;
    expect(applied.retriedJobs, 7);
    expect(applied.requesters, 2);
  });

  test('409 retry_count_changed trae el número actual de la raíz', () async {
    final AdminRetryFailedResult result = await call((_) => _countChanged(5));
    expect((result as AdminRetryFailedCountChanged).retryableFailed, 5);
  });

  test('409 con otro code o sin número no se confunde', () async {
    expect(
      await call(
        (_) => queueJson(<String, Object?>{
          'code': 'downloads.otro',
          'retryable_failed': 5,
        }, 409),
      ),
      isA<AdminRetryFailedFailure>(),
    );
    expect(
      await call(
        (_) => queueJson(<String, Object?>{
          'code': 'downloads.retry_count_changed',
        }, 409),
      ),
      isA<AdminRetryFailedFailure>(),
    );
  });

  test('422, 403, 503, 401 y cuerpo ilegible se traducen sin lanzar', () async {
    expect(
      await call(
        (_) => queueJson(<String, Object?>{
          'code': 'downloads.retry_too_many',
        }, 422),
      ),
      isA<AdminRetryFailedTooMany>(),
    );
    expect(
      await call((_) => queueJson(<String, Object?>{'code': 'x'}, 422)),
      isA<AdminRetryFailedFailure>(),
    );
    expect(
      await call((_) => queueJson(<String, Object?>{}, 403)),
      isA<AdminRetryFailedForbidden>(),
    );
    expect(
      await call(
        (_) => queueJson(<String, Object?>{'code': 'unavailable'}, 503),
      ),
      isA<AdminRetryFailedUnavailable>(),
    );
    expect(
      await call((_) => queueJson(<String, Object?>{}, 401)),
      isA<AdminRetryFailedFailure>(),
    );
    expect(
      await call((_) => queueJson(<String, Object?>{'x': 1})),
      isA<AdminRetryFailedFailure>(),
    );
  });
}
