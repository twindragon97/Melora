import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/backup_start_repository.dart';

/// Cuerpo `problem+json` con la forma de `problem_response`: las siete claves
/// fijas (`retry_after_s` siempre presente, `null` si no aplica) más `extra`.
Map<String, dynamic> problemBody(
  int status,
  String code, {
  Object? retryAfterSeconds,
  Map<String, dynamic> extra = const <String, dynamic>{},
}) {
  return <String, dynamic>{
    'type': 'about:blank',
    'title': 'Conflicto',
    'status': status,
    'detail': 'texto del servidor',
    'code': code,
    'request_id': 'req-1',
    'retry_after_s': retryAfterSeconds,
    ...extra,
  };
}

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body, {this.headers = const {}});

  final int statusCode;
  final Object body;
  final Map<String, List<String>> headers;
  String? lastMethod;
  String? lastPath;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    lastMethod = options.method;
    lastPath = options.path;
    return ResponseBody.fromString(
      jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
        ...headers,
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

class _NetworkDownAdapter implements HttpClientAdapter {
  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    throw DioException.connectionError(
      requestOptions: options,
      reason: 'sin red',
    );
  }

  @override
  void close({bool force = false}) {}
}

DioBackupStartRepository repositoryAnswering(
  int statusCode,
  Object body, {
  Map<String, List<String>> headers = const {},
}) {
  final Dio dio = Dio()
    ..httpClientAdapter = _FixedAdapter(statusCode, body, headers: headers);
  return DioBackupStartRepository(dio);
}

Future<BackupStartResult> start(DioBackupStartRepository repository) =>
    repository.start(baseUrl: 'http://melora.test/');

BackupStartRefused expectRefused(BackupStartResult result) {
  expect(result, isA<BackupStartRefused>());
  return result as BackupStartRefused;
}

void main() {
  test(
    '202 arranca, con el started_at del servidor, por POST sin cuerpo',
    () async {
      final _FixedAdapter adapter = _FixedAdapter(202, <String, dynamic>{
        'status': 'started',
        'started_at': '2026-11-25T10:00:00.123456+00:00',
      });
      final DioBackupStartRepository repository = DioBackupStartRepository(
        Dio()..httpClientAdapter = adapter,
      );

      final BackupStartResult result = await start(repository);

      expect(result, isA<BackupStartAccepted>());
      expect(
        (result as BackupStartAccepted).startedAt,
        DateTime.parse('2026-11-25T10:00:00.123456+00:00'),
      );
      expect(adapter.lastMethod, 'POST');
      expect(adapter.lastPath, 'http://melora.test/api/v1/admin/backups');
    },
  );

  group('las nueve negativas', () {
    const List<(int, String, BackupRefusal, bool)> cases =
        <(int, String, BackupRefusal, bool)>[
          (409, 'backup.busy', BackupRefusal.busy, true),
          (409, 'backup.restore_pending', BackupRefusal.restorePending, true),
          (409, 'backup.not_configured', BackupRefusal.notConfigured, false),
          (409, 'backup.too_recent', BackupRefusal.tooRecent, true),
          (
            503,
            'backup.restore_unverifiable',
            BackupRefusal.restoreUnverifiable,
            false,
          ),
          (
            503,
            'backup.interval_unverifiable',
            BackupRefusal.intervalUnverifiable,
            false,
          ),
          (
            503,
            'backup.attempt_mark_unwritable',
            BackupRefusal.attemptMarkUnwritable,
            false,
          ),
          (503, 'unavailable', BackupRefusal.unavailable, true),
          (500, 'backup.failed', BackupRefusal.failed, false),
        ];

    for (final (int status, String code, BackupRefusal refusal, bool canRetry)
        in cases) {
      test('$status $code', () async {
        final BackupStartRefused result = expectRefused(
          await start(repositoryAnswering(status, problemBody(status, code))),
        );

        expect(result.refusal, refusal);
        expect(result.canRetry, canRetry);
      });
    }
  });

  test(
    'too_recent expone retry_after_s, next_allowed_at y la cabecera',
    () async {
      final BackupStartRefused result = expectRefused(
        await start(
          repositoryAnswering(
            409,
            problemBody(
              409,
              'backup.too_recent',
              retryAfterSeconds: 1800,
              extra: <String, dynamic>{
                'next_allowed_at': '2026-11-25T11:00:00+00:00',
              },
            ),
            headers: <String, List<String>>{
              'retry-after': <String>['1800'],
            },
          ),
        ),
      );

      expect(result.refusal, BackupRefusal.tooRecent);
      expect(result.retryAfterSeconds, 1800);
      expect(result.nextAllowedAt, DateTime.parse('2026-11-25T11:00:00+00:00'));
      expect(result.retryAfterHeaderSeconds, 1800);
    },
  );

  test('retry_after_s null o fraccionario no rompe el parseo', () async {
    final BackupStartRefused plain = expectRefused(
      await start(repositoryAnswering(409, problemBody(409, 'backup.busy'))),
    );
    expect(plain.retryAfterSeconds, isNull);
    expect(plain.nextAllowedAt, isNull);
    expect(plain.retryAfterHeaderSeconds, isNull);

    final BackupStartRefused fractional = expectRefused(
      await start(
        repositoryAnswering(
          503,
          problemBody(503, 'unavailable', retryAfterSeconds: 2.2),
        ),
      ),
    );
    expect(fractional.retryAfterSeconds, 3);
  });

  test('los dos 503 de volumen y de base no se colapsan', () async {
    final BackupStartRefused transient = expectRefused(
      await start(repositoryAnswering(503, problemBody(503, 'unavailable'))),
    );
    final BackupStartRefused volume = expectRefused(
      await start(
        repositoryAnswering(
          503,
          problemBody(503, 'backup.interval_unverifiable'),
        ),
      ),
    );

    expect(transient.refusal, isNot(volume.refusal));
    expect(transient.canRetry, isTrue);
    expect(volume.canRetry, isFalse);
  });

  group('lo que no se reconoce no es un exito ni tira el parseo', () {
    test('un code desconocido con estado conocido', () async {
      final BackupStartResult result = await start(
        repositoryAnswering(409, problemBody(409, 'backup.algo_nuevo')),
      );

      expect(result, isA<BackupStartFailure>());
      final BackupStartFailure failure = result as BackupStartFailure;
      expect(failure.statusCode, 409);
      expect(failure.rawCode, 'backup.algo_nuevo');
      expect(failure.canRetry, isFalse);
    });

    test(
      'backup.failed con 503 sigue siendo failed y no reintentable',
      () async {
        final BackupStartRefused result = expectRefused(
          await start(
            repositoryAnswering(503, problemBody(503, 'backup.failed')),
          ),
        );

        expect(result.refusal, BackupRefusal.failed);
        expect(result.canRetry, isFalse);
      },
    );

    test('un 503 con code desconocido admite reintento', () async {
      final BackupStartFailure failure =
          await start(repositoryAnswering(503, problemBody(503, 'otro')))
              as BackupStartFailure;

      expect(failure.canRetry, isTrue);
    });

    test('un estado inesperado con cuerpo que no es un mapa', () async {
      final BackupStartResult result = await start(
        repositoryAnswering(502, 'Bad Gateway'),
      );

      expect(result, isA<BackupStartFailure>());
      expect((result as BackupStartFailure).statusCode, 502);
      expect(result.rawCode, isNull);
    });

    test('un 200 no es un 202', () async {
      final BackupStartResult result = await start(
        repositoryAnswering(200, <String, dynamic>{'status': 'started'}),
      );

      expect(result, isA<BackupStartFailure>());
    });

    test('un 403 sin code', () async {
      final BackupStartResult result = await start(
        repositoryAnswering(403, <String, dynamic>{'detail': 'no'}),
      );

      expect(result, isA<BackupStartFailure>());
      expect((result as BackupStartFailure).canRetry, isFalse);
    });
  });

  test('un fallo de red es un fallo sin estado y admite reintento', () async {
    final DioBackupStartRepository repository = DioBackupStartRepository(
      Dio()..httpClientAdapter = _NetworkDownAdapter(),
    );

    final BackupStartResult result = await start(repository);

    expect(result, isA<BackupStartFailure>());
    final BackupStartFailure failure = result as BackupStartFailure;
    expect(failure.statusCode, isNull);
    expect(failure.canRetry, isTrue);
  });
}
