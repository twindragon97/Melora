// M24c-3 C4a: datos y estado de «Maximum parallel jobs». Los JSON tienen la
// forma del contrato (`{"max_parallel_jobs", "max_parallel_jobs_limit"}`) y
// pasan por `fromJson` real.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/admin_queue_fixtures.dart';

const String _path = '/api/v1/admin/downloads/settings/max-parallel-jobs';

Map<String, Object?> _setting(int value) => <String, Object?>{
  'max_parallel_jobs': value,
  'max_parallel_jobs_limit': 4,
};

ResponseBody _outOfRange() => queueJson(<String, Object?>{
  'code': 'downloads.max_parallel_jobs_out_of_range',
  'message': 'fuera de rango',
}, 422);

class _Rig {
  _Rig(QueueHandler handler) : adapter = QueueAdapter(handler) {
    container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(QueueSession.new),
        sessionDioProvider.overrideWithValue(
          Dio()..httpClientAdapter = adapter,
        ),
      ],
    );
    openScreen();
  }

  final QueueAdapter adapter;
  late final ProviderContainer container;
  late ProviderSubscription<AdminQueueParallelState> _screen;

  void openScreen() {
    _screen = container.listen(adminQueueParallelControllerProvider, (_, _) {});
  }

  Future<void> closeScreen() async {
    _screen.close();
    await Future<void>.delayed(Duration.zero);
  }

  AdminQueueParallelState get state =>
      container.read(adminQueueParallelControllerProvider);
  AdminQueueParallelController get controller =>
      container.read(adminQueueParallelControllerProvider.notifier);
  Future<void> set(int value) => controller.setMaxParallelJobs(value);
}

void main() {
  test('AdminDownloadsQueue.fromJson lee el tope del servidor', () {
    final AdminDownloadsQueue queue = AdminDownloadsQueue.fromJson(queueBody());
    expect(queue.maxParallelJobs, 2);
    expect(queue.maxParallelJobsLimit, 4);
  });

  group('AdminDownloadsQueueRepository.setMaxParallelJobs', () {
    Future<AdminQueueParallelResult> call(QueueHandler handler) =>
        AdminDownloadsQueueRepository(
          Dio()..httpClientAdapter = QueueAdapter(handler),
        ).setMaxParallelJobs(baseUrl: 'http://melora.test/', value: 3);

    test('PUT con {"value": n} en la ruta del contrato', () async {
      final QueueAdapter adapter = QueueAdapter((_) => queueJson(_setting(3)));
      await AdminDownloadsQueueRepository(
        Dio()..httpClientAdapter = adapter,
      ).setMaxParallelJobs(baseUrl: 'http://melora.test', value: 3);
      expect(adapter.requests.single.method, 'PUT');
      expect(adapter.requests.single.uri.path, _path);
      expect(adapter.requests.single.data, <String, Object>{'value': 3});
    });

    test('200 trae valor y tope', () async {
      final AdminQueueParallelResult result = await call(
        (_) => queueJson(_setting(3)),
      );
      final AdminQueueParallelSetting setting =
          (result as AdminQueueParallelApplied).setting;
      expect(setting.maxParallelJobs, 3);
      expect(setting.limit, 4);
    });

    test('422, 403, 503, 401 y cuerpo ilegible se traducen sin lanzar', () async {
      expect(
        await call((_) => _outOfRange()),
        isA<AdminQueueParallelOutOfRange>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 422)),
        isA<AdminQueueParallelFailure>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 403)),
        isA<AdminQueueParallelForbidden>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 503)),
        isA<AdminQueueParallelUnavailable>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 401)),
        isA<AdminQueueParallelFailure>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{'x': 1})),
        isA<AdminQueueParallelFailure>(),
      );
    });
  });

  group('AdminQueueParallelController', () {
    test('200: es optimista y luego confirma el valor del servidor', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> done = rig.set(3);
      expect(rig.state.isInFlight, isTrue);
      expect(rig.state.displayedMaxParallelJobs(2), 3);

      reply.complete(queueJson(_setting(3)));
      await done;
      expect(rig.state.isInFlight, isFalse);
      expect(rig.state.error, isNull);
      expect(rig.state.confirmed!.maxParallelJobs, 3);
      expect(rig.state.displayedMaxParallelJobs(2), 3);
      expect(rig.state.displayedLimit(4), 4);
    });

    test('el servidor manda: confirma su valor aunque difiera del pedido', () async {
      final _Rig rig = _Rig((_) => queueJson(_setting(2)));
      addTearDown(rig.container.dispose);
      await rig.set(3);
      expect(rig.state.displayedMaxParallelJobs(1), 2);
    });

    for (final (String name, ResponseBody Function() reply, AdminQueueParallelError error)
        in <(String, ResponseBody Function(), AdminQueueParallelError)>[
          (
            '503',
            () => queueJson(<String, Object?>{}, 503),
            AdminQueueParallelError.unavailable,
          ),
          ('422', _outOfRange, AdminQueueParallelError.outOfRange),
          (
            '500',
            () => queueJson(<String, Object?>{}, 500),
            AdminQueueParallelError.failed,
          ),
        ]) {
      test('$name: revierte y deja la marca de error', () async {
        final _Rig rig = _Rig((_) => reply());
        addTearDown(rig.container.dispose);

        final Future<void> done = rig.set(3);
        expect(rig.state.displayedMaxParallelJobs(2), 3);
        await done;

        expect(rig.state.displayedMaxParallelJobs(2), 2);
        expect(rig.state.isInFlight, isFalse);
        expect(rig.state.error, error);
      });
    }

    test('un fallo de red revierte y deja la marca', () async {
      final _Rig rig = _Rig(
        (RequestOptions options) => throw DioException.connectionError(
          requestOptions: options,
          reason: 'sin red',
        ),
      );
      addTearDown(rig.container.dispose);
      await rig.set(3);
      expect(rig.state.displayedMaxParallelJobs(2), 2);
      expect(rig.state.error, AdminQueueParallelError.failed);
    });

    test('403: marca forbidden y relee la cola', () async {
      final _Rig rig = _Rig(
        (RequestOptions o) => o.method == 'PUT'
            ? queueJson(<String, Object?>{}, 403)
            : queueJson(queueBody()),
      );
      addTearDown(rig.container.dispose);
      rig.container.listen(adminDownloadsQueueLiveProvider, (_, _) {});
      await rig.container.read(adminDownloadsQueueLiveProvider.future);
      final int readsBefore = rig.adapter.requests
          .where((RequestOptions o) => o.method == 'GET')
          .length;

      await rig.set(3);
      await rig.container.read(adminDownloadsQueueLiveProvider.future);

      expect(rig.state.error, AdminQueueParallelError.forbidden);
      expect(rig.state.displayedMaxParallelJobs(2), 2);
      expect(
        rig.adapter.requests.where((RequestOptions o) => o.method == 'GET'),
        hasLength(greaterThan(readsBefore)),
      );
    });

    test('la marca de error dura hasta reintentar', () async {
      int calls = 0;
      final _Rig rig = _Rig(
        (_) => ++calls == 1
            ? queueJson(<String, Object?>{}, 503)
            : queueJson(_setting(3)),
      );
      addTearDown(rig.container.dispose);
      await rig.set(3);
      expect(rig.state.error, isNotNull);
      await rig.set(3);
      expect(rig.state.error, isNull);
      expect(rig.state.displayedMaxParallelJobs(2), 3);
    });

    test('la respuesta que llega con otra sesion activa se ignora', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> done = rig.set(3);
      final QueueSession session =
          rig.container.read(sessionControllerProvider.notifier)
              as QueueSession;
      final SessionState current = rig.container.read(
        sessionControllerProvider,
      );
      session.replaceState(
        current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
      );
      reply.complete(queueJson(_setting(3)));
      await done;

      expect(rig.state.confirmed, isNull);
      expect(rig.state.error, isNull);
      expect(rig.state.displayedMaxParallelJobs(2), 2);
    });

    test('doble toque con una peticion en vuelo: una sola peticion', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> first = rig.set(3);
      await rig.set(4);
      expect(rig.state.displayedMaxParallelJobs(2), 3);

      reply.complete(queueJson(_setting(3)));
      await first;
      expect(rig.adapter.requests, hasLength(1));
      expect(rig.adapter.requests.single.data, <String, Object>{'value': 3});
    });

    test('dropConfirmed: con su secuencia suelta, con otra no', () async {
      final _Rig rig = _Rig((_) => queueJson(_setting(3)));
      addTearDown(rig.container.dispose);
      await rig.set(3);
      rig.controller.dropConfirmed(0);
      expect(rig.state.confirmed, isNotNull);
      rig.controller.dropConfirmed(1);
      expect(rig.state.confirmed, isNull);
      expect(rig.state.confirmationSeq, 1);
      expect(rig.state.displayedMaxParallelJobs(2), 2);
    });

    group('reconciliar con una lectura', () {
      Future<_Rig> confirmedThree() async {
        final _Rig rig = _Rig((_) => queueJson(_setting(3)));
        addTearDown(rig.container.dispose);
        await rig.set(3);
        expect(rig.state.confirmationSeq, 1);
        return rig;
      }

      test('coincide: suelta, sea cual sea su seq', () async {
        final _Rig rig = await confirmedThree();
        expect(
          rig.state.isSupersededBy(
            maxParallelJobs: 3,
            requestedAtConfirmationSeq: 0,
          ),
          isTrue,
        );
      });

      test('lectura vieja que discrepa no suelta', () async {
        final _Rig rig = await confirmedThree();
        expect(
          rig.state.isSupersededBy(
            maxParallelJobs: 2,
            requestedAtConfirmationSeq: 0,
          ),
          isFalse,
        );
        expect(rig.state.displayedMaxParallelJobs(2), 3);
      });

      test('lectura posterior que discrepa suelta', () async {
        final _Rig rig = await confirmedThree();
        expect(
          rig.state.isSupersededBy(
            maxParallelJobs: 2,
            requestedAtConfirmationSeq: 1,
          ),
          isTrue,
        );
      });

      test('la secuencia es independiente de la de la pausa', () async {
        final _Rig rig = _Rig(
          (RequestOptions o) => o.uri.path.endsWith('/pause')
              ? queueJson(<String, Object?>{
                  'paused': true,
                  'paused_at': null,
                  'paused_by': null,
                })
              : o.method == 'PUT'
              ? queueJson(_setting(3))
              : queueJson(queueBody()),
        );
        addTearDown(rig.container.dispose);
        rig.container.listen(adminQueuePauseControllerProvider, (_, _) {});
        rig.container.listen(adminDownloadsQueueLiveProvider, (_, _) {});
        await rig.container
            .read(adminQueuePauseControllerProvider.notifier)
            .setPaused(true);
        expect(rig.state.confirmationSeq, 0);

        await rig.set(3);
        final AdminQueueReading after = await rig.container.read(
          adminDownloadsQueueLiveProvider.future,
        );
        expect(rig.state.confirmationSeq, 1);
        expect(after.parallelConfirmationSeqAtRequest, 1);
        expect(after.confirmationSeqAtRequest, 1);
        expect(
          rig.container.read(adminQueuePauseControllerProvider).confirmationSeq,
          1,
        );
      });
    });

    test('la marca de error no sobrevive a la pantalla', () async {
      final _Rig rig = _Rig((_) => queueJson(<String, Object?>{}, 503));
      addTearDown(rig.container.dispose);
      await rig.set(3);
      expect(rig.state.error, AdminQueueParallelError.unavailable);

      await rig.closeScreen();
      rig.openScreen();
      expect(rig.state.error, isNull);
    });
  });
}
