import 'dart:convert';
import 'dart:typed_data';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/backup_status_repository.dart';

/// Cuerpo con la forma que emite `routes/admin_backup.py` (`_read_disk` más
/// los tres campos de la nocturna), no un mapa inventado.
Map<String, dynamic> serverBody({
  String state = 'ok',
  Object? lastBackupAt = '2026-11-25T03:00:01.123456+00:00',
  Object? attemptStartedAt = '2026-11-25T03:00:00.000123+00:00',
  int retainedCount = 3,
  List<Map<String, String>> notCounted = const <Map<String, String>>[],
  int? notCountedTotal,
  Object? lastfmPurgePending = false,
}) {
  return <String, dynamic>{
    'state': state,
    'last_backup_at': lastBackupAt,
    'attempt_started_at': attemptStartedAt,
    'retained_count': retainedCount,
    'not_counted': notCounted,
    'not_counted_total': notCountedTotal ?? notCounted.length,
    'lastfm_purge_pending': lastfmPurgePending,
    'nightly_enabled': true,
    'nightly_run_hour': 3,
    'nightly_timezone': 'Europe/Madrid',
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
    test('se exponen sin compararlos: microsegundos intactos', () {
      final BackupStatus status = parse(serverBody());
      expect(status.attemptStartedAt!.microsecond, 123);
      expect(status.lastBackupAt!.microsecondsSinceEpoch % 1000000, 123456);
    });
  });

  group('la nocturna', () {
    test('hora y zona vienen del servidor', () {
      final BackupStatus status = parse(serverBody());
      expect(status.nightlyEnabled, isTrue);
      expect(status.nightlyRunHour, 3);
      expect(status.nightlyTimezone, 'Europe/Madrid');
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
      },
    );
  });
}
