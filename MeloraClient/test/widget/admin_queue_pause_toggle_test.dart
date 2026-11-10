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
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

typedef _PauseHandler = FutureOr<ResponseBody> Function(RequestOptions options);

Future<QueueAdapter> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required bool initiallyPaused,
  required _PauseHandler onPause,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  // Como el servidor real: tras un `PUT`/`DELETE` aplicado, la cola que lee la
  // pantalla (la confirmación relanza la lectura) ya trae la pausa nueva.
  bool serverPaused = initiallyPaused;
  final QueueAdapter adapter = QueueAdapter((RequestOptions options) async {
    if (!options.uri.path.endsWith('/pause')) {
      return queueJson(queueBody(paused: serverPaused));
    }
    final ResponseBody reply = await onPause(options);
    if (reply.statusCode == 200) {
      serverPaused = options.method == 'PUT';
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
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => _pauseApplied(paused: true),
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();
        expect(_toggleValue(tester), isTrue);

        QueueChannelController.controller.add(
          AdminDownloadsQueueChangedEvent(
            AdminDownloadsQueue.fromJson(
              queueBody(paused: false)
                ..['generated_at'] = '2026-11-09T13:25:00.000000+00:00',
            ),
          ),
        );
        await tester.pumpAndSettle();

        expect(_toggleValue(tester), isFalse);
      });
    });
  }
}
