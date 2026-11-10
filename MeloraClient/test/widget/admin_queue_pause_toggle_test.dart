// M24c-2 C3b: el interruptor «Pause the whole queue» (marcos 03 de móvil y D03
// de escritorio de `docs/design/m24c-*.html`). Pausar pide confirmación,
// reanudar no; el toggle responde antes que el servidor y un error deja marca
// persistente. Los JSON tienen la forma que emite el servidor.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/domain/user.dart' show Permission;
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

typedef _PauseHandler = FutureOr<ResponseBody> Function(RequestOptions options);

/// El servidor falso con estado. Por defecto contesta cada `GET` con la pausa
/// vigente; [holdNextGets] retiene los siguientes para que la prueba decida
/// cuándo y con qué valor contestan (en [held], en el orden en que se pidieron).
class _FakeServer {
  bool isPaused = false;

  /// Lo que lleva sellado una lectura nueva. Una lectura posterior a un evento
  /// es también más nueva por `generatedAt`, como en el servidor real.
  String generatedAt = '2026-11-09T13:20:00.123456+00:00';
  int _toHold = 0;
  final List<Completer<ResponseBody>> held = <Completer<ResponseBody>>[];
  late final ProviderContainer container;

  void holdNextGets(int count) => _toHold = count;

  FutureOr<ResponseBody> _answerGet() {
    if (_toHold == 0) {
      return queueJson(
        queueBody(paused: isPaused)..['generated_at'] = generatedAt,
      );
    }
    _toHold--;
    final Completer<ResponseBody> reply = Completer<ResponseBody>();
    held.add(reply);
    return reply.future;
  }
}

Future<QueueAdapter> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required bool initiallyPaused,
  required _PauseHandler onPause,
  _FakeServer? server,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  // Como el servidor real: tras un `PUT`/`DELETE` aplicado, la cola que lee la
  // pantalla (la confirmación relanza la lectura) ya trae la pausa nueva.
  final _FakeServer fake = server ?? _FakeServer();
  fake.isPaused = initiallyPaused;
  final QueueAdapter adapter = QueueAdapter((RequestOptions options) async {
    if (!options.uri.path.endsWith('/pause')) {
      return fake._answerGet();
    }
    final ResponseBody reply = await onPause(options);
    if (reply.statusCode == 200) {
      fake.isPaused = options.method == 'PUT';
    }
    return reply;
  });
  QueueChannelController.controller =
      StreamController<RealtimeEvent>.broadcast();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(shell),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(QueueSession.new),
      realtimeChannelControllerProvider.overrideWith(
        QueueChannelController.new,
      ),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
    ],
  );
  addTearDown(container.dispose);
  fake.container = container;
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: isDesktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        home: const AdminScreen(section: 'queue'),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return adapter;
}

ResponseBody _pauseApplied({required bool paused}) => queueJson(
  <String, Object?>{
    'paused': paused,
    'paused_at': paused ? '2026-11-09T13:21:00+00:00' : null,
    'paused_by': null,
  },
);

bool _toggleValue(WidgetTester tester) =>
    tester.widget<MeloraToggle>(find.byType(MeloraToggle)).value;

List<RequestOptions> _pauseRequests(QueueAdapter adapter) => adapter.requests
    .where((RequestOptions r) => r.uri.path.endsWith('/pause'))
    .toList();

List<RequestOptions> _getRequests(QueueAdapter adapter) => adapter.requests
    .where((RequestOptions r) => !r.uri.path.endsWith('/pause'))
    .toList();

Future<void> _confirmPause(WidgetTester tester) async {
  await tester.tap(find.byType(MeloraToggle));
  await tester.pumpAndSettle();
  await tester.tap(_confirmButton);
  await tester.pumpAndSettle();
}

const String _laterThanEvent = '2026-11-09T13:30:00.000000+00:00';

const RealtimeHello _hello = RealtimeHello(
  sessionId: 's1',
  heartbeatSeconds: 25,
  streamTtlSeconds: 90,
);

AdminDownloadsQueueChangedEvent _queueEvent({
  required bool paused,
  String generatedAt = '2026-11-09T13:25:00.000000+00:00',
}) => AdminDownloadsQueueChangedEvent(
  AdminDownloadsQueue.fromJson(
    queueBody(paused: paused)..['generated_at'] = generatedAt,
  ),
);

final Finder _confirmButton = find.byKey(
  const ValueKey<String>('pause-queue-confirm'),
);
final Finder _cancelButton = find.byKey(
  const ValueKey<String>('pause-queue-cancel'),
);
final Finder _errorMark = find.byKey(const ValueKey<String>('pause-error'));

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('pausa global en ${shell.name}', () {
      testWidgets('encender abre la confirmación y «Cancel» no cambia nada', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.adminPauseConfirmTitle), findsOneWidget);
        expect(find.text(AppStrings.adminPauseConfirmBody), findsOneWidget);

        await tester.tap(_cancelButton);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.adminPauseConfirmTitle), findsNothing);
        expect(_toggleValue(tester), isFalse);
        expect(_pauseRequests(adapter), isEmpty);
      });

      testWidgets('«Pause downloads» pide PUT y el toggle sale antes de la '
          'respuesta', (WidgetTester tester) async {
        final Completer<ResponseBody> response = Completer<ResponseBody>();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => response.future,
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pump();

        expect(response.isCompleted, isFalse);
        expect(_toggleValue(tester), isTrue);

        response.complete(_pauseApplied(paused: true));
        await tester.pumpAndSettle();
        expect(_pauseRequests(adapter).single.method, 'PUT');
        expect(_toggleValue(tester), isTrue);
        expect(_errorMark, findsNothing);
      });

      testWidgets('apagar reanuda con DELETE y sin abrir nada', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          initiallyPaused: true,
          onPause: (_) => _pauseApplied(paused: false),
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pump();

        expect(find.text(AppStrings.adminPauseConfirmTitle), findsNothing);
        expect(_toggleValue(tester), isFalse);
        await tester.pumpAndSettle();
        expect(_pauseRequests(adapter).single.method, 'DELETE');
        expect(_toggleValue(tester), isFalse);
      });

      testWidgets('un 503 devuelve el toggle y deja una marca que persiste', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => queueJson(<String, Object>{'code': 'unavailable'}, 503),
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();

        expect(_toggleValue(tester), isFalse);
        expect(_errorMark, findsOneWidget);
        expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);

        await tester.pump(const Duration(seconds: 10));
        expect(_errorMark, findsOneWidget);
      });

      testWidgets('un fallo de red usa el texto de «failed»', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => queueJson(<String, Object>{'code': 'boom'}, 500),
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.adminPauseFailed), findsOneWidget);
        expect(_toggleValue(tester), isFalse);
      });

      testWidgets('tras confirmar, un evento posterior de otro admin que '
          'reanuda apaga el toggle', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
          server: server,
        );

        await _confirmPause(tester);
        expect(_toggleValue(tester), isTrue);

        // El otro admin reanudó: el evento discrepa, se relee y la lectura,
        // pedida después de confirmar, lo confirma.
        server.isPaused = false;
        server.generatedAt = _laterThanEvent;
        QueueChannelController.controller.add(_queueEvent(paused: false));
        await tester.pumpAndSettle();

        expect(_toggleValue(tester), isFalse);
      });

      testWidgets('un GET pedido antes de confirmar que contesta tarde con '
          'el valor viejo no devuelve el interruptor', (
        WidgetTester tester,
      ) async {
        final _FakeServer server = _FakeServer();
        final Completer<ResponseBody> putReply = Completer<ResponseBody>();
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => putReply.future,
          server: server,
        );
        server.holdNextGets(1);
        QueueChannelController.controller.add(_hello);
        await tester.pumpAndSettle();
        expect(server.held, hasLength(1));
        addTearDown(() {
          if (!putReply.isCompleted) {
            putReply.complete(_pauseApplied(paused: true));
          }
        });

        // El PUT sigue en vuelo cuando la lectura vieja contesta: queda como
        // valor de la pantalla con secuencia 0, anterior a la confirmación.
        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pump();
        server.held[0].complete(queueJson(queueBody(paused: false)));
        await tester.pump();

        server.holdNextGets(1);
        putReply.complete(_pauseApplied(paused: true));
        await tester.pumpAndSettle();
        expect(server.held, hasLength(2));
        addTearDown(() {
          if (!server.held[1].isCompleted) {
            server.held[1].complete(queueJson(queueBody(paused: true)));
          }
        });

        expect(_toggleValue(tester), isTrue);
        expect(_errorMark, findsNothing);
      });

      testWidgets('un GET pedido después de confirmar que contesta distinto '
          '(otro admin reanudó) devuelve el interruptor', (
        WidgetTester tester,
      ) async {
        final _FakeServer server = _FakeServer();
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
          server: server,
        );
        server.holdNextGets(1);
        await _confirmPause(tester);
        expect(server.held, hasLength(1));
        expect(_toggleValue(tester), isTrue);

        server.held.single.complete(queueJson(queueBody(paused: false)));
        await tester.pumpAndSettle();

        expect(_toggleValue(tester), isFalse);
      });

      testWidgets('un evento con el valor viejo tras el 200 no revierte la '
          'confirmación y provoca una lectura nueva', (
        WidgetTester tester,
      ) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
          server: server,
        );
        // La lectura posterior al 200 falla: la confirmación se mantiene y no
        // hay lectura en vuelo, así que el evento atrasado sí pide otra.
        server.holdNextGets(1);
        await _confirmPause(tester);
        server.held[0].complete(
          queueJson(<String, Object>{'code': 'unavailable'}, 503),
        );
        await tester.pumpAndSettle();
        expect(_toggleValue(tester), isTrue);
        final int getsBefore = _getRequests(adapter).length;
        server.generatedAt = _laterThanEvent;

        // El servidor leyó justo antes de nuestro commit; el evento llega tarde.
        QueueChannelController.controller.add(_queueEvent(paused: false));
        await tester.pumpAndSettle();

        expect(_toggleValue(tester), isTrue);
        expect(_getRequests(adapter), hasLength(getsBefore + 1));
        expect(_errorMark, findsNothing);
      });

      testWidgets('varios eventos discrepantes con una lectura en vuelo no '
          'piden más que esa lectura', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
          server: server,
        );
        server.holdNextGets(1);
        await _confirmPause(tester);
        expect(server.held, hasLength(1));
        addTearDown(() {
          if (!server.held[0].isCompleted) {
            server.held[0].complete(queueJson(queueBody(paused: true)));
          }
        });
        final int getsBefore = _getRequests(adapter).length;

        for (int i = 1; i <= 3; i++) {
          QueueChannelController.controller.add(
            _queueEvent(paused: false, generatedAt: '2026-11-09T13:2$i:00Z'),
          );
          await tester.pump();
        }
        await tester.pumpAndSettle();

        expect(_getRequests(adapter), hasLength(getsBefore));
        expect(_toggleValue(tester), isTrue);
      });

      testWidgets('si el admin pierde «manage» con la pantalla abierta, el '
          'interruptor desaparece', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
          server: server,
        );
        expect(find.byType(MeloraToggle), findsOneWidget);

        final SessionController session = server.container.read(
          sessionControllerProvider.notifier,
        );
        (session as QueueSession).replaceState(
          server.container
              .read(sessionControllerProvider)
              .copyWith(
                permissions: const <Permission>{Permission.downloadsQueueRead},
              ),
        );
        await tester.pumpAndSettle();

        expect(find.byType(MeloraToggle), findsNothing);
      });

      testWidgets('si pierde «manage» con la confirmación abierta, «Pause '
          'downloads» no pide nada', (WidgetTester tester) async {
        final _FakeServer server = _FakeServer();
        final QueueAdapter adapter = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
          server: server,
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        (server.container.read(sessionControllerProvider.notifier)
                as QueueSession)
            .replaceState(
              server.container
                  .read(sessionControllerProvider)
                  .copyWith(
                    permissions: const <Permission>{
                      Permission.downloadsQueueRead,
                    },
                  ),
            );
        await tester.pump();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();

        expect(_pauseRequests(adapter), isEmpty);
        expect(_errorMark, findsNothing);
      });
    });
  }
}
