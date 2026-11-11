// M24c-4 C5a: ficha de una cuenta en la cola de admin (repositorio, estado y
// fusión de carátulas). Cuerpos con la forma que emite el servidor (§4.2).
import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/admin_queue_fixtures.dart';

const String _path = '/api/v1/admin/downloads/queue/accounts/u-marta';

Map<String, Object?> _job(
  String id, {
  String state = 'downloading',
  Map<String, Object?>? artwork,
  int? bytesTotal,
  bool prioritised = false,
}) => <String, Object?>{
  'job_id': id,
  'track_id': 't-$id',
  'title': 'Thunderstruck',
  'artist': 'AC/DC',
  'artwork': artwork,
  'state': state,
  'progress': <String, Object?>{'bytes_done': 10, 'bytes_total': bytesTotal},
  'prioritised': prioritised,
  'campo_nuevo': 1,
};

Map<String, Object?> _body(List<Map<String, Object?>> jobs) =>
    <String, Object?>{
      'account': <String, Object?>{
        'user_id': 'u-marta',
        'display_name': 'Marta',
        'username': 'marta',
        'otro': true,
      },
      'jobs': jobs,
      'generated_at': '2026-11-11T10:00:00.123456+00:00',
    };

Map<String, Object?> _art(String id, {String? url}) => <String, Object?>{
  'artwork_id': id,
  'state': 'available',
  'blurhash': 'LEHV6n',
  'url': ?url,
};

AdminAccountQueue _queue(List<Map<String, Object?>> jobs) =>
    AdminAccountQueue.fromJson(_body(jobs));

void main() {
  group('fetchAccountQueue', () {
    Future<AdminAccountQueueResult> fetch(
      QueueHandler handler, {
      QueueAdapter? adapter,
    }) =>
        AdminDownloadsQueueRepository(
          Dio()..httpClientAdapter = adapter ?? QueueAdapter(handler),
        ).fetchAccountQueue(
          baseUrl: 'http://melora.test/',
          userId: 'u-marta',
          register: true,
        );

    test('lee la forma del servidor y manda register', () async {
      final QueueAdapter adapter = QueueAdapter(
        (_) => queueJson(
          _body(<Map<String, Object?>>[
            _job(
              'j1',
              bytesTotal: 100,
              artwork: _art('a1', url: 'u/{profile}'),
            ),
            _job('j2', state: 'queued', prioritised: true),
            _job('j3', state: 'algo_nuevo'),
          ]),
        ),
      );
      final AdminAccountQueue queue =
          ((await fetch((_) => throw StateError('x'), adapter: adapter))
                  as AdminAccountQueueLoaded)
              .queue;
      expect(queue.account.displayName, 'Marta');
      expect(queue.jobs, hasLength(3));
      expect(queue.jobs[0].state, AdminAccountJobState.downloading);
      expect(queue.jobs[0].bytesTotal, 100);
      expect(queue.jobs[0].artwork!.urlTemplate, 'u/{profile}');
      expect(queue.jobs[1].isPrioritised, isTrue);
      expect(queue.jobs[1].bytesTotal, isNull);
      expect(queue.jobs[1].artwork, isNull);
      // Un estado desconocido no rompe: se trata como en cola.
      expect(queue.jobs[2].state, AdminAccountJobState.queued);
      expect(adapter.requests.single.uri.path, _path);
      expect(adapter.requests.single.uri.queryParameters['register'], 'true');
    });

    test('cuenta sin jobs es un 200 con lista vacia', () async {
      final AdminAccountQueueResult result = await fetch(
        (_) => queueJson(_body(<Map<String, Object?>>[])),
      );
      expect((result as AdminAccountQueueLoaded).queue.jobs, isEmpty);
    });

    test('404 users.not_found, 403, 503 y el resto', () async {
      expect(
        await fetch(
          (_) => queueJson(<String, Object?>{'code': 'users.not_found'}, 404),
        ),
        isA<AdminAccountQueueNotFound>(),
      );
      expect(
        await fetch((_) => queueJson(<String, Object?>{}, 404)),
        isA<AdminAccountQueueFailure>(),
      );
      expect(
        await fetch((_) => queueJson(<String, Object?>{}, 403)),
        isA<AdminAccountQueueForbidden>(),
      );
      expect(
        await fetch((_) => queueJson(<String, Object?>{}, 503)),
        isA<AdminAccountQueueUnavailable>(),
      );
      expect(
        await fetch((_) => queueJson(<String, Object?>{}, 500)),
        isA<AdminAccountQueueFailure>(),
      );
    });

    test('un cuerpo fuera de contrato es un fallo, no una excepcion', () async {
      expect(
        await fetch((_) => queueJson(<String, Object?>{'account': 1})),
        isA<AdminAccountQueueFailure>(),
      );
      expect(
        await fetch((_) => queueJson(<Object?>[])),
        isA<AdminAccountQueueFailure>(),
      );
    });
  });

  group('mergeAccountQueueArtwork', () {
    test('conserva la url firmada si coincide el artwork_id', () {
      final AdminAccountQueue previous = _queue(<Map<String, Object?>>[
        _job('j1', artwork: _art('a1', url: 'u/{profile}')),
      ]);
      final AdminAccountQueue next = _queue(<Map<String, Object?>>[
        _job('j1', state: 'queued', artwork: _art('a1')),
      ]);
      final AdminAccountQueue merged = mergeAccountQueueArtwork(previous, next);
      expect(merged.jobs.single.artwork!.urlTemplate, 'u/{profile}');
      expect(merged.jobs.single.state, AdminAccountJobState.queued);
    });

    test('no la conserva si el artwork_id cambia', () {
      final AdminAccountQueue merged = mergeAccountQueueArtwork(
        _queue(<Map<String, Object?>>[
          _job('j1', artwork: _art('a1', url: 'u/{profile}')),
        ]),
        _queue(<Map<String, Object?>>[_job('j1', artwork: _art('a2'))]),
      );
      expect(merged.jobs.single.artwork!.urlTemplate, isNull);
    });

    test('si el nuevo trae url, gana la nueva; job nuevo queda como llega', () {
      final AdminAccountQueue merged = mergeAccountQueueArtwork(
        _queue(<Map<String, Object?>>[
          _job('j1', artwork: _art('a1', url: 'viejo/{profile}')),
        ]),
        _queue(<Map<String, Object?>>[
          _job('j1', artwork: _art('a1', url: 'nuevo/{profile}')),
          _job('j9', artwork: _art('a9')),
        ]),
      );
      expect(merged.jobs[0].artwork!.urlTemplate, 'nuevo/{profile}');
      expect(
        merged.jobs[1].artwork,
        const ServerArtwork(
          artworkId: 'a9',
          state: ServerArtworkState.available,
          blurhash: 'LEHV6n',
        ),
      );
    });
  });

  group('adminAccountQueueProvider', () {
    ProviderContainer make(QueueAdapter adapter) {
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(QueueSession.new),
          sessionDioProvider.overrideWithValue(
            Dio()..httpClientAdapter = adapter,
          ),
        ],
      );
      addTearDown(container.dispose);
      return container;
    }

    test('sella la lectura con la sesion y pide esa cuenta', () async {
      final QueueAdapter adapter = QueueAdapter(
        (_) => queueJson(_body(<Map<String, Object?>>[_job('j1')])),
      );
      final ProviderContainer container = make(adapter);
      final AdminAccountReading reading = await container.read(
        adminAccountQueueProvider('u-marta').future,
      );
      expect(reading.isFor('http://melora.test', 'u-joel'), isTrue);
      expect(reading.isFor('http://otro.test', 'u-joel'), isFalse);
      expect(reading.isFor('http://melora.test', 'u-otro'), isFalse);
      expect(reading.result, isA<AdminAccountQueueLoaded>());
      expect(adapter.requests.single.uri.path, _path);
    });

    test('sin permiso no pide nada', () async {
      final QueueAdapter adapter = QueueAdapter(
        (_) => queueJson(<String, Object?>{}),
      );
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(_NoPermissionSession.new),
          sessionDioProvider.overrideWithValue(
            Dio()..httpClientAdapter = adapter,
          ),
        ],
      );
      addTearDown(container.dispose);
      final AdminAccountReading reading = await container.read(
        adminAccountQueueProvider('u-marta').future,
      );
      expect(reading.result, isA<AdminAccountQueueForbidden>());
      expect(adapter.requests, isEmpty);
    });

    test('cambiar de servidor relee y sella con el servidor nuevo', () async {
      final QueueAdapter adapter = QueueAdapter(
        (_) => queueJson(_body(<Map<String, Object?>>[])),
      );
      final ProviderContainer container = make(adapter);
      final ProviderSubscription<AsyncValue<AdminAccountReading>> keepAlive =
          container.listen(adminAccountQueueProvider('u-marta'), (_, _) {});
      addTearDown(keepAlive.close);
      final AdminAccountReading first = await container.read(
        adminAccountQueueProvider('u-marta').future,
      );
      expect(first.isFor('http://melora.test', 'u-joel'), isTrue);

      final SessionState current = container.read(sessionControllerProvider);
      (container.read(sessionControllerProvider.notifier) as QueueSession)
          .replaceState(
            current.copyWith(
              server: const ServerInfo(
                serverName: 'Otro',
                url: 'http://otro.test',
                productId: 'melora',
                apiVersion: 'v1',
                minimumClientVersion: '1.0.0',
                authenticationRequired: true,
                serverVersion: '1.4.0',
                serverFeatures: <String>[],
              ),
            ),
          );
      final AdminAccountReading second = await container.read(
        adminAccountQueueProvider('u-marta').future,
      );
      expect(second.isFor('http://otro.test', 'u-joel'), isTrue);
      expect(second.isFor('http://melora.test', 'u-joel'), isFalse);
      expect(adapter.requests, hasLength(2));
    });
  });
}

class _NoPermissionSession extends QueueSession {
  @override
  Set<Permission> get permissions => const <Permission>{};
}
