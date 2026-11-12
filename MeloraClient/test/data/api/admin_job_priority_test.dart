// M24c-7 C7a: «Download next» / «Remove priority» en el repositorio y el flag
// `download_next_available` de la ficha (§7.3). Los cuerpos tienen la forma que
// emite el servidor y la ficha pasa por `fromJson` y por el parser del evento.
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/realtime_events.dart';

import '../../support/admin_queue_fixtures.dart';

const String _path = '/api/v1/admin/downloads/jobs/j-1/priority';

ResponseBody _problem(String code, int status) =>
    queueJson(<String, Object?>{'code': code, 'message': 'x'}, status);

Map<String, Object?> _accountBody({Object? flag = _absent}) =>
    <String, Object?>{
      'account': <String, Object?>{
        'user_id': 'u-marta',
        'display_name': 'Marta',
        'username': 'marta',
      },
      'jobs': <Object?>[
        <String, Object?>{
          'job_id': 'j-1',
          'track_id': 't1',
          'title': 'Thunderstruck',
          'artist': 'AC/DC',
          'artwork': null,
          'state': 'queued',
          'progress': <String, Object?>{'bytes_done': 0, 'bytes_total': null},
          'prioritised': false,
        },
      ],
      'generated_at': '2026-11-12T10:00:00.123456+00:00',
      if (flag != _absent) 'download_next_available': flag,
    };

const Object _absent = Object();

void main() {
  Future<AdminJobPriorityResult> put(QueueHandler handler) =>
      AdminDownloadsQueueRepository(
        Dio()..httpClientAdapter = QueueAdapter(handler),
      ).setJobPriority(baseUrl: 'http://melora.test/', jobId: 'j-1');

  Future<AdminJobPriorityResult> delete(QueueHandler handler) =>
      AdminDownloadsQueueRepository(
        Dio()..httpClientAdapter = QueueAdapter(handler),
      ).clearJobPriority(baseUrl: 'http://melora.test/', jobId: 'j-1');

  for (final bool isPut in <bool>[true, false]) {
    final String verb = isPut ? 'PUT' : 'DELETE';
    final Future<AdminJobPriorityResult> Function(QueueHandler) call = isPut
        ? put
        : delete;

    test('$verb usa el método y la ruta del contrato, sin cuerpo', () async {
      final QueueAdapter adapter = QueueAdapter(
        (_) =>
            queueJson(<String, Object?>{'job_id': 'j-1', 'prioritised': isPut}),
      );
      final AdminDownloadsQueueRepository repository =
          AdminDownloadsQueueRepository(Dio()..httpClientAdapter = adapter);
      if (isPut) {
        await repository.setJobPriority(
          baseUrl: 'http://melora.test',
          jobId: 'j-1',
        );
      } else {
        await repository.clearJobPriority(
          baseUrl: 'http://melora.test',
          jobId: 'j-1',
        );
      }
      expect(adapter.requests.single.method, verb);
      expect(adapter.requests.single.uri.path, _path);
      expect(adapter.requests.single.data, isNull);
    });

    test('$verb 200 trae el job y su estado', () async {
      final AdminJobPriorityApplied applied =
          await call(
                (_) => queueJson(<String, Object?>{
                  'job_id': 'j-1',
                  'prioritised': isPut,
                }),
              )
              as AdminJobPriorityApplied;
      expect(applied.jobId, 'j-1');
      expect(applied.prioritised, isPut);
    });

    test('$verb 404 job_not_found, 403, 503, 401 y cuerpo ilegible', () async {
      expect(
        await call((_) => _problem('downloads.job_not_found', 404)),
        isA<AdminJobPriorityNotFound>(),
      );
      expect(
        await call((_) => _problem('otro', 404)),
        isA<AdminJobPriorityFailure>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 403)),
        isA<AdminJobPriorityForbidden>(),
      );
      expect(
        await call((_) => _problem('unavailable', 503)),
        isA<AdminJobPriorityUnavailable>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 401)),
        isA<AdminJobPriorityFailure>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{'x': 1})),
        isA<AdminJobPriorityFailure>(),
      );
    });
  }

  test('PUT 409 job_not_queued; otro code es fallo', () async {
    expect(
      await put((_) => _problem('downloads.job_not_queued', 409)),
      isA<AdminJobPriorityNotQueued>(),
    );
    expect(
      await put((_) => _problem('downloads.otro', 409)),
      isA<AdminJobPriorityFailure>(),
    );
  });

  test('DELETE 409 no existe en el contrato: es fallo', () async {
    expect(
      await delete((_) => _problem('downloads.job_not_queued', 409)),
      isA<AdminJobPriorityFailure>(),
    );
  });

  group('download_next_available', () {
    AdminAccountQueue viaFromJson(Map<String, Object?> body) =>
        AdminAccountQueue.fromJson(
          jsonDecode(jsonEncode(body)) as Map<String, dynamic>,
        );

    test('true, false y ausente (ausente es false)', () {
      expect(
        viaFromJson(_accountBody(flag: true)).downloadNextAvailable,
        isTrue,
      );
      expect(
        viaFromJson(_accountBody(flag: false)).downloadNextAvailable,
        isFalse,
      );
      expect(viaFromJson(_accountBody()).downloadNextAvailable, isFalse);
      expect(
        viaFromJson(_accountBody(flag: 'true')).downloadNextAvailable,
        isFalse,
      );
    });

    test('llega por el evento admin.downloads_account.changed', () {
      AdminAccountQueue parse(Map<String, Object?> body) {
        final RealtimeEvent? event = parseRealtimeEvent(
          'admin.downloads_account.changed',
          jsonEncode(<String, Object?>{'v': 1, 'type': 't', 'data': body}),
        );
        return (event! as AdminDownloadsAccountChangedEvent).queue;
      }

      expect(parse(_accountBody(flag: true)).downloadNextAvailable, isTrue);
      expect(parse(_accountBody()).downloadNextAvailable, isFalse);
    });

    test('la mezcla de carátulas conserva el flag del evento nuevo', () {
      final AdminAccountQueue previous = viaFromJson(_accountBody(flag: false));
      final AdminAccountQueue next = viaFromJson(_accountBody(flag: true));
      expect(
        mergeAccountQueueArtwork(previous, next).downloadNextAvailable,
        isTrue,
      );
    });
  });
}
