// M24c-2 C3a: datos y estado del interruptor de la pausa global. Los JSON son
// los que emite el servidor (`pause` con microsegundos y `paused_by` de las
// tres formas), pasados por `fromJson` real.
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

const String _pausePath = '/api/v1/admin/downloads/queue/pause';

Map<String, Object?> _pausedByAccount() => <String, Object?>{
  'paused': true,
  'paused_at': '2026-11-10T14:20:00.123456+00:00',
  'paused_by': <String, Object?>{'user_id': 'u-marta', 'display_name': 'marta'},
};

Map<String, Object?> _pausedByDeleted() => <String, Object?>{
  'paused': true,
  'paused_at': '2026-11-10T14:20:00.123456+00:00',
  'paused_by': <String, Object?>{'deleted': true},
};

Map<String, Object?> _notPaused() => <String, Object?>{
  'paused': false,
  'paused_at': null,
  'paused_by': null,
};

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
  late ProviderSubscription<AdminQueuePauseState> _screen;

  /// La pantalla de la cola es quien mantiene vivo al controlador (es
  /// autoDispose): abrirla es escucharlo y cerrarla, dejar de hacerlo.
  void openScreen() {
    _screen = container.listen(adminQueuePauseControllerProvider, (_, _) {});
  }

  Future<void> closeScreen() async {
    _screen.close();
    await Future<void>.delayed(Duration.zero);
  }

  AdminQueuePauseState get state =>
      container.read(adminQueuePauseControllerProvider);
  Future<void> setPaused(bool paused) => container
      .read(adminQueuePauseControllerProvider.notifier)
      .setPaused(paused);
}

void main() {
  group('AdminQueuePause.fromJson', () {
    test('paused_by con cuenta existente', () {
      final AdminQueuePause pause = AdminQueuePause.fromJson(
        _pausedByAccount(),
      );
      expect(pause.isPaused, isTrue);
      expect(pause.pausedAt, DateTime.utc(2026, 11, 10, 14, 20, 0, 123, 456));
      final AdminQueuePauseAuthorAccount author =
          pause.pausedBy! as AdminQueuePauseAuthorAccount;
      expect(author.userId, 'u-marta');
      expect(author.displayName, 'marta');
    });

    test('paused_by con cuenta borrada', () {
      final AdminQueuePause pause = AdminQueuePause.fromJson(
        _pausedByDeleted(),
      );
      expect(pause.pausedBy, isA<AdminQueuePauseAuthorDeleted>());
    });

    test('paused_by null', () {
      final AdminQueuePause pause = AdminQueuePause.fromJson(_notPaused());
      expect(pause.isPaused, isFalse);
      expect(pause.pausedAt, isNull);
      expect(pause.pausedBy, isNull);
    });
  });

  group('AdminDownloadsQueueRepository.setPaused', () {
    Future<AdminQueuePauseResult> call(
      QueueHandler handler, {
      required bool paused,
    }) => AdminDownloadsQueueRepository(
      Dio()..httpClientAdapter = QueueAdapter(handler),
    ).setPaused(baseUrl: 'http://melora.test/', paused: paused);

    test('PUT pausa y DELETE reanuda, en la misma ruta', () async {
      final QueueAdapter adapter = QueueAdapter(
        (_) => queueJson(_pausedByAccount()),
      );
      final AdminDownloadsQueueRepository repository =
          AdminDownloadsQueueRepository(Dio()..httpClientAdapter = adapter);
      await repository.setPaused(baseUrl: 'http://melora.test', paused: true);
      await repository.setPaused(baseUrl: 'http://melora.test', paused: false);
      expect(
        adapter.requests.map((RequestOptions r) => '${r.method} ${r.uri.path}'),
        <String>['PUT $_pausePath', 'DELETE $_pausePath'],
      );
    });

    test('200 trae el pause del servidor', () async {
      final AdminQueuePauseResult result = await call(
        (_) => queueJson(_pausedByDeleted()),
        paused: true,
      );
      final AdminQueuePause pause = (result as AdminQueuePauseApplied).pause;
      expect(pause.pausedBy, isA<AdminQueuePauseAuthorDeleted>());
    });

    test('403, 503, 401 y cuerpo ilegible se traducen sin lanzar', () async {
      expect(
        await call((_) => queueJson(<String, Object?>{}, 403), paused: true),
        isA<AdminQueuePauseForbidden>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 503), paused: true),
        isA<AdminQueuePauseUnavailable>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{}, 401), paused: true),
        isA<AdminQueuePauseFailure>(),
      );
      expect(
        await call((_) => queueJson(<String, Object?>{'x': 1}), paused: true),
        isA<AdminQueuePauseFailure>(),
      );
    });
  });

  group('AdminQueuePauseController', () {
    test('es optimista: cambia antes de que conteste el servidor', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> done = rig.setPaused(true);
      expect(rig.state.isInFlight, isTrue);
      expect(rig.state.displayedPaused(false), isTrue);

      reply.complete(queueJson(_pausedByAccount()));
      await done;
      expect(rig.state.isInFlight, isFalse);
      expect(rig.state.error, isNull);
      expect(rig.state.confirmed!.isPaused, isTrue);
      expect(
        rig.state.confirmed!.pausedBy,
        isA<AdminQueuePauseAuthorAccount>(),
      );
      expect(rig.state.displayedPaused(false), isTrue);
    });

    test('reanudar tambien es optimista', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> done = rig.setPaused(false);
      expect(rig.state.displayedPaused(true), isFalse);
      reply.complete(queueJson(_notPaused()));
      await done;
      expect(rig.state.displayedPaused(true), isFalse);
    });

    for (final (String name, int status, AdminQueuePauseError error)
        in <(String, int, AdminQueuePauseError)>[
          ('503', 503, AdminQueuePauseError.unavailable),
          ('403', 403, AdminQueuePauseError.forbidden),
          ('500', 500, AdminQueuePauseError.failed),
        ]) {
      test('$name: revierte y deja la marca de error', () async {
        final _Rig rig = _Rig((_) => queueJson(<String, Object?>{}, status));
        addTearDown(rig.container.dispose);

        final Future<void> done = rig.setPaused(true);
        expect(rig.state.displayedPaused(false), isTrue);
        await done;

        expect(rig.state.displayedPaused(false), isFalse);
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
      await rig.setPaused(true);
      expect(rig.state.displayedPaused(false), isFalse);
      expect(rig.state.error, AdminQueuePauseError.failed);
    });

    test('la marca de error dura hasta reintentar', () async {
      int calls = 0;
      final _Rig rig = _Rig(
        (_) => ++calls == 1
            ? queueJson(<String, Object?>{}, 503)
            : queueJson(_pausedByAccount()),
      );
      addTearDown(rig.container.dispose);
      await rig.setPaused(true);
      expect(rig.state.error, isNotNull);
      await rig.setPaused(true);
      expect(rig.state.error, isNull);
      expect(rig.state.displayedPaused(false), isTrue);
    });

    test('la respuesta que llega con otra sesion activa no se pinta '
        '(prueba el sello isFor: el reinicio ya vació el estado, pero la '
        'respuesta tardía lo volvería a llenar)', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> done = rig.setPaused(true);
      final QueueSession session =
          rig.container.read(sessionControllerProvider.notifier)
              as QueueSession;
      final SessionState current = rig.container.read(
        sessionControllerProvider,
      );
      session.replaceState(
        current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
      );
      reply.complete(queueJson(_pausedByAccount()));
      await done;

      expect(rig.state.confirmed, isNull);
      expect(rig.state.error, isNull);
      expect(rig.state.displayedPaused(false), isFalse);
    });

    test('doble toque con una peticion en vuelo: una sola peticion', () async {
      final Completer<ResponseBody> reply = Completer<ResponseBody>();
      final _Rig rig = _Rig((_) => reply.future);
      addTearDown(rig.container.dispose);

      final Future<void> first = rig.setPaused(true);
      final Future<void> second = rig.setPaused(false);
      await second;
      expect(rig.state.displayedPaused(false), isTrue);

      reply.complete(queueJson(_pausedByAccount()));
      await first;
      expect(rig.adapter.requests, hasLength(1));
      expect(rig.adapter.requests.single.method, 'PUT');
    });

    test('dropConfirmed devuelve el mando a la lectura', () async {
      final _Rig rig = _Rig((_) => queueJson(_pausedByAccount()));
      addTearDown(rig.container.dispose);
      await rig.setPaused(true);
      rig.container
          .read(adminQueuePauseControllerProvider.notifier)
          .dropConfirmed(1);
      expect(rig.state.confirmed, isNull);
      expect(rig.state.displayedPaused(false), isFalse);
    });

    test('dropConfirmed con la secuencia de otra confirmación no hace nada', () async {
      final _Rig rig = _Rig((_) => queueJson(_pausedByAccount()));
      addTearDown(rig.container.dispose);
      await rig.setPaused(true);
      rig.container
          .read(adminQueuePauseControllerProvider.notifier)
          .dropConfirmed(0);
      expect(rig.state.confirmed, isNotNull);
      expect(rig.state.displayedPaused(false), isTrue);
    });

    group('reconciliar con una lectura', () {
      // Tras confirmar «pausada» (seq 1).
      Future<_Rig> confirmedPaused() async {
        final _Rig rig = _Rig((_) => queueJson(_pausedByAccount()));
        addTearDown(rig.container.dispose);
        await rig.setPaused(true);
        expect(rig.state.confirmationSeq, 1);
        return rig;
      }

      test('coincide con lo confirmado: se suelta, sea cual sea su seq', () async {
        final _Rig rig = await confirmedPaused();
        expect(
          rig.state.isSupersededBy(
            isPaused: true,
            requestedAtConfirmationSeq: 0,
          ),
          isTrue,
        );
      });

      test('escenario A: lectura vieja que discrepa y contesta tarde no '
          'suelta', () async {
        final _Rig rig = await confirmedPaused();
        expect(
          rig.state.isSupersededBy(
            isPaused: false,
            requestedAtConfirmationSeq: 0,
          ),
          isFalse,
        );
        expect(rig.state.displayedPaused(false), isTrue);
      });

      test('lectura pedida después de confirmar y que discrepa: suelta', () async {
        final _Rig rig = await confirmedPaused();
        expect(
          rig.state.isSupersededBy(
            isPaused: false,
            requestedAtConfirmationSeq: 1,
          ),
          isTrue,
        );
      });

      test('sin confirmación no hay nada que soltar', () {
        final _Rig rig = _Rig((_) => queueJson(_notPaused()));
        addTearDown(rig.container.dispose);
        expect(
          rig.state.isSupersededBy(
            isPaused: true,
            requestedAtConfirmationSeq: 5,
          ),
          isFalse,
        );
      });

      test('dropConfirmed no baja el número de confirmación', () async {
        final _Rig rig = await confirmedPaused();
        rig.container
            .read(adminQueuePauseControllerProvider.notifier)
            .dropConfirmed(1);
        expect(rig.state.confirmationSeq, 1);
        await rig.setPaused(false);
        expect(rig.state.confirmationSeq, 2);
      });

      test('la lectura de la pantalla se sella al pedirse y la confirmación '
          'la relanza', () async {
        final _Rig rig = _Rig(
          (RequestOptions o) => o.method == 'PUT'
              ? queueJson(_pausedByAccount())
              : queueJson(queueBody()),
        );
        addTearDown(rig.container.dispose);
        rig.container.listen(adminDownloadsQueueLiveProvider, (_, _) {});

        final AdminQueueReading before = await rig.container.read(
          adminDownloadsQueueLiveProvider.future,
        );
        expect(before.confirmationSeqAtRequest, 0);

        await rig.setPaused(true);
        final AdminQueueReading after = await rig.container.read(
          adminDownloadsQueueLiveProvider.future,
        );
        expect(after.confirmationSeqAtRequest, 1);
        expect(
          rig.state.isSupersededBy(
            isPaused: false,
            requestedAtConfirmationSeq: after.confirmationSeqAtRequest,
          ),
          isTrue,
        );
      });
    });

    group('vida del controlador (autoDispose)', () {
      test('escenario B: al cerrar y reabrir no queda la confirmación vieja '
          '(otro admin pudo reanudar)', () async {
        final _Rig rig = await _confirmedThenClosed();
        rig.openScreen();
        expect(rig.state.confirmed, isNull);
        expect(rig.state.confirmationSeq, 0);
        expect(rig.state.displayedPaused(false), isFalse);
      });

      test('la marca de error no sobrevive a la pantalla', () async {
        final _Rig rig = _Rig((_) => queueJson(<String, Object?>{}, 503));
        addTearDown(rig.container.dispose);
        await rig.setPaused(true);
        expect(rig.state.error, AdminQueuePauseError.unavailable);

        await rig.closeScreen();
        rig.openScreen();
        expect(rig.state.error, isNull);
      });

      test('la respuesta que llega con la pantalla cerrada se descarta', () async {
        final Completer<ResponseBody> reply = Completer<ResponseBody>();
        final _Rig rig = _Rig((_) => reply.future);
        addTearDown(rig.container.dispose);

        final Future<void> done = rig.setPaused(true);
        await rig.closeScreen();
        reply.complete(queueJson(_pausedByAccount()));
        await done;

        rig.openScreen();
        expect(rig.state.confirmed, isNull);
        expect(rig.state.isInFlight, isFalse);
      });
    });
  });
}

Future<_Rig> _confirmedThenClosed() async {
  final _Rig rig = _Rig((_) => queueJson(_pausedByAccount()));
  addTearDown(rig.container.dispose);
  await rig.setPaused(true);
  expect(rig.state.confirmed, isNotNull);
  await rig.closeScreen();
  return rig;
}
