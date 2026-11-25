import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/backup_status_repository.dart';

/// Cuerpo con las ocho claves que emite `routes/admin_backup.py` más los tres
/// campos de la nocturna. `last_backup_at` sale del nombre del directorio
/// (`%Y%m%dT%H%M%SZ`): segundos, sin fracción. La marca de intento sí lleva
/// microsegundos.
Map<String, dynamic> serverBody({
  String state = 'ok',
  Object? lastBackupAt = '2026-11-25T03:00:01+00:00',
  Object? attemptStartedAt = '2026-11-25T03:00:00.000123+00:00',
  int retainedCount = 3,
  int? retentionLimit = 7,
  List<Map<String, String>> notCounted = const <Map<String, String>>[],
  int? notCountedTotal,
  Object? lastfmPurgePending = false,
  bool withNightly = true,
}) {
  return <String, dynamic>{
    'state': state,
    'last_backup_at': lastBackupAt,
    'attempt_started_at': attemptStartedAt,
    'retained_count': retainedCount,
    'retention_limit': ?retentionLimit,
    'not_counted': notCounted,
    'not_counted_total': notCountedTotal ?? notCounted.length,
    'lastfm_purge_pending': lastfmPurgePending,
    if (withNightly) ...<String, dynamic>{
      'nightly_enabled': true,
      'nightly_run_hour': 3,
      'nightly_timezone': 'Europe/Madrid',
    },
  };
}

BackupStatus parse(Map<String, dynamic> body) {
  final BackupStatus? status = BackupStatus.fromJson(
    jsonDecode(jsonEncode(body)),
  );
  expect(status, isNotNull);
  return status!;
}

class _FixedAdapter implements HttpClientAdapter {
  _FixedAdapter(this.statusCode, this.body);

  final int statusCode;
  final Object body;

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    return ResponseBody.fromString(
      jsonEncode(body),
      statusCode,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>[Headers.jsonContentType],
      },
    );
  }

  @override
  void close({bool force = false}) {}
}

DioBackupStatusRepository repositoryAnswering(int statusCode, Object body) {
  final Dio dio = Dio()..httpClientAdapter = _FixedAdapter(statusCode, body);
  return DioBackupStatusRepository(dio);
}

void main() {
  group('state', () {
    const Map<String, BackupHealthState> literals = <String, BackupHealthState>{
      'not_configured': BackupHealthState.notConfigured,
      'never_run': BackupHealthState.neverRun,
      'in_progress': BackupHealthState.inProgress,
      'failed': BackupHealthState.failed,
      'ok': BackupHealthState.ok,
      'mark_unreadable': BackupHealthState.markUnreadable,
      'mark_in_future': BackupHealthState.markInFuture,
    };

    for (final MapEntry<String, BackupHealthState> entry in literals.entries) {
      test('${entry.key} se parsea a ${entry.value}', () {
        final BackupStatus status = parse(serverBody(state: entry.key));
        expect(status.state, entry.value);
        expect(status.rawState, entry.key);
      });
    }

    test('un state desconocido no tira el parseo y conserva el literal', () {
      final BackupStatus status = parse(serverBody(state: 'paused_by_vacuum'));
      expect(status.state, BackupHealthState.unknown);
      expect(status.rawState, 'paused_by_vacuum');
      expect(status.retainedCount, 3);
    });

    test('mark_unreadable llega con attempt_started_at nulo', () {
      final BackupStatus status = parse(
        serverBody(state: 'mark_unreadable', attemptStartedAt: null),
      );
      expect(status.state, BackupHealthState.markUnreadable);
      expect(status.attemptStartedAt, isNull);
    });
  });

  group('last_manual_result_in_memory', () {
    const String startedAt = '2026-11-25T10:00:00.123456+00:00';

    Map<String, dynamic> finished(String status, {Object? error}) =>
        <String, dynamic>{
          'status': status,
          'started_at': startedAt,
          'finished_at': '2026-11-25T10:00:05.000000+00:00',
          'error': error,
          'attempt_mark_error': null,
          'retention_error': null,
          'partial_sweep_error': null,
        };

    BackupStatus withMemory(Object? memory) => parse(<String, dynamic>{
      ...serverBody(),
      'last_manual_result_in_memory': memory,
    });

    test('ausente: sin recuerdo, sin tirar el parseo', () {
      expect(parse(serverBody()).manualPass, isNull);
    });

    test('null, no-mapa y mapa sin status: sin recuerdo', () {
      expect(withMemory(null).manualPass, isNull);
      expect(withMemory('running').manualPass, isNull);
      expect(withMemory(<Object?>[]).manualPass, isNull);
      expect(
        withMemory(<String, dynamic>{'started_at': startedAt}).manualPass,
        isNull,
      );
    });

    test('running lleva solo started_at', () {
      final ManualPassMemory memory = withMemory(<String, dynamic>{
        'status': 'running',
        'started_at': startedAt,
      }).manualPass!;
      expect(memory.status, ManualPassStatus.running);
      expect(memory.technicalErrors, isEmpty);
    });

    const Map<String, ManualPassStatus> literals = <String, ManualPassStatus>{
      'done': ManualPassStatus.done,
      'skipped_lock_busy': ManualPassStatus.skippedLockBusy,
      'skipped_restore_pending': ManualPassStatus.skippedRestorePending,
      'skipped_restore_unverifiable':
          ManualPassStatus.skippedRestoreUnverifiable,
      'skipped_attempt_mark_unwritable':
          ManualPassStatus.skippedAttemptMarkUnwritable,
      'failed': ManualPassStatus.failed,
    };
    for (final MapEntry<String, ManualPassStatus> entry in literals.entries) {
      test('${entry.key} se parsea a ${entry.value}', () {
        final ManualPassMemory memory = withMemory(
          finished(entry.key),
        ).manualPass!;
        expect(memory.status, entry.value);
        expect(memory.rawStatus, entry.key);
      });
    }

    test('un status desconocido conserva el literal', () {
      final ManualPassMemory memory = withMemory(
        finished('paused_by_vacuum'),
      ).manualPass!;
      expect(memory.status, ManualPassStatus.unknown);
      expect(memory.rawStatus, 'paused_by_vacuum');
    });

    test('los *_error con valor pasan como nombres de clase; los nulos no', () {
      final ManualPassMemory memory = withMemory(
        finished('failed', error: 'OSError'),
      ).manualPass!;
      expect(memory.technicalErrors, <String, String>{'error': 'OSError'});
    });

    test('belongsTo: igualdad con el started_at del 202, nunca null', () {
      final ManualPassMemory memory = withMemory(
        finished('skipped_lock_busy'),
      ).manualPass!;
      expect(memory.belongsTo(DateTime.parse(startedAt)), isTrue);
      expect(
        memory.belongsTo(DateTime.parse('2026-11-25T10:00:00.123457+00:00')),
        isFalse,
      );
      expect(memory.belongsTo(null), isFalse);
      final ManualPassMemory noStart = withMemory(<String, dynamic>{
        'status': 'done',
      }).manualPass!;
      expect(noStart.belongsTo(DateTime.parse(startedAt)), isFalse);
    });
  });

  group('lastfm_purge_pending', () {
    test('true es pendiente', () {
      expect(
        parse(serverBody(lastfmPurgePending: true)).lastfmPurge,
        LastfmPurgeState.pending,
      );
    });

    test('false es no pendiente', () {
      expect(
        parse(serverBody(lastfmPurgePending: false)).lastfmPurge,
        LastfmPurgeState.notPending,
      );
    });

    test('null es «no se pudo comprobar», distinto de false', () {
      final LastfmPurgeState purge = parse(
        serverBody(lastfmPurgePending: null),
      ).lastfmPurge;
      expect(purge, LastfmPurgeState.unverifiable);
      expect(purge, isNot(LastfmPurgeState.notPending));
    });
  });

  group('not_counted', () {
    test(
      'el total puede ser mayor que la lista recortada y se guardan ambos',
      () {
        final BackupStatus status = parse(
          serverBody(
            notCounted: <Map<String, String>>[
              <String, String>{'name': 'a', 'reason': 'future_name'},
              <String, String>{'name': 'b', 'reason': 'unreadable'},
            ],
            notCountedTotal: 57,
          ),
        );
        expect(status.notCounted, hasLength(2));
        expect(status.notCountedTotal, 57);
        expect(
          status.notCounted.first.reason,
          BackupNotCountedReason.futureName,
        );
        expect(
          status.notCounted.last.reason,
          BackupNotCountedReason.unreadable,
        );
      },
    );

    test('una etiqueta de motivo desconocida no tira el parseo', () {
      final BackupStatus status = parse(
        serverBody(
          notCounted: <Map<String, String>>[
            <String, String>{'name': 'x', 'reason': 'etiqueta_del_futuro'},
          ],
        ),
      );
      expect(status.notCounted.single.reason, BackupNotCountedReason.unknown);
      expect(status.notCounted.single.rawReason, 'etiqueta_del_futuro');
    });
  });

  group('instantes', () {
    test('la marca de intento lleva microsegundos y el nombre, segundos', () {
      final BackupStatus status = parse(serverBody());
      expect(status.attemptStartedAt!.microsecond, 123);
      expect(status.lastBackupAt!.microsecond, 0);
      expect(status.lastBackupAt!.millisecond, 0);
    });
  });

  group('retention_limit', () {
    test('se guarda junto a la cuenta', () {
      final BackupStatus status = parse(serverBody());
      expect(status.retainedCount, 3);
      expect(status.retentionLimit, 7);
    });

    test('ausente en un servidor anterior es null', () {
      expect(parse(serverBody(retentionLimit: null)).retentionLimit, isNull);
    });
  });

  group('la nocturna', () {
    test('hora y zona vienen del servidor', () {
      final BackupStatus status = parse(serverBody());
      expect(status.nightlyEnabled, isTrue);
      expect(status.nightlyRunHour, 3);
      expect(status.nightlyTimezone, 'Europe/Madrid');
    });

    test('un servidor anterior, sin nocturna ni tope, da nulos', () {
      final BackupStatus status = parse(
        serverBody(withNightly: false, retentionLimit: null),
      );
      expect(status.nightlyEnabled, isNull);
      expect(status.nightlyRunHour, isNull);
      expect(status.nightlyTimezone, isNull);
      expect(status.retentionLimit, isNull);
    });
  });

  group('fromJson', () {
    test('un cuerpo sin state no es el contrato', () {
      expect(
        BackupStatus.fromJson(<String, dynamic>{'retained_count': 1}),
        isNull,
      );
      expect(BackupStatus.fromJson('texto'), isNull);
    });
  });

  group('repositorio', () {
    test('200 devuelve la lectura', () async {
      final BackupStatusResult result = await repositoryAnswering(
        200,
        serverBody(state: 'in_progress'),
      ).fetchStatus(baseUrl: 'http://srv/');
      expect(result, isA<BackupStatusApplied>());
      expect(
        (result as BackupStatusApplied).status.state,
        BackupHealthState.inProgress,
      );
    });

    test('503 backup_status_unavailable es un fallo con su código', () async {
      final BackupStatusResult result = await repositoryAnswering(
        503,
        <String, dynamic>{'code': 'backup_status_unavailable'},
      ).fetchStatus(baseUrl: 'http://srv');
      expect(result, isA<BackupStatusFailure>());
      expect((result as BackupStatusFailure).statusCode, 503);
      expect(result.isUnavailable, isTrue);
    });

    test(
      'un 200 con cuerpo raro es un fallo, no una lectura inventada',
      () async {
        final BackupStatusResult result = await repositoryAnswering(
          200,
          <String, dynamic>{'hola': 1},
        ).fetchStatus(baseUrl: 'http://srv');
        expect(result, isA<BackupStatusFailure>());
        expect((result as BackupStatusFailure).statusCode, 200);
      },
    );
  });
}
