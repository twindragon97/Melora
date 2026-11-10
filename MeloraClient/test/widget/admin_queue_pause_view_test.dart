// M24c-2 R6b: la vista de la pausa global. Sin `downloads.queue.manage` la fila
// se oculta; con la petición en vuelo el interruptor no responde (y no pierde
// el toque en silencio); los anuncios salen de una sola fuente y no al abrir
// la pantalla; un 403 relee la cola. Los JSON tienen la forma del servidor.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart';
import 'package:flutter/services.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';
import 'package:melora_client/data/api/realtime_events.dart';

import '../support/admin_queue_fixtures.dart';

typedef _PauseHandler = FutureOr<ResponseBody> Function(RequestOptions options);

class _Harness {
  _Harness(this.adapter, this.announcements);

  final QueueAdapter adapter;
  final List<String> announcements;

  int get queueReads => adapter.requests
      .where((RequestOptions r) => !r.uri.path.endsWith('/pause'))
      .length;
}

Future<_Harness> _pump(
  WidgetTester tester,
  MeloraShell shell, {
  required bool initiallyPaused,
  _PauseHandler? onPause,
  SessionController Function() session = QueueSession.new,
}) async {
  final bool isDesktop = shell == MeloraShell.desktop;
  tester.view.physicalSize = isDesktop
      ? const Size(1400, 2000)
      : const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);

  final List<String> announcements = <String>[];
  tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<dynamic>(
    SystemChannels.accessibility,
    (dynamic message) async {
      final Map<Object?, Object?> map = message as Map<Object?, Object?>;
      if (map['type'] == 'announce') {
        final Map<Object?, Object?> data = map['data']! as Map<Object?, Object?>;
        announcements.add(data['message']! as String);
      }
      return null;
    },
  );
  addTearDown(
    () => tester.binding.defaultBinaryMessenger
        .setMockDecodedMessageHandler<dynamic>(SystemChannels.accessibility, null),
  );

  bool serverPaused = initiallyPaused;
  final QueueAdapter adapter = QueueAdapter((RequestOptions options) async {
    if (!options.uri.path.endsWith('/pause')) {
      return queueJson(queueBody(paused: serverPaused));
    }
    final ResponseBody reply = await onPause!(options);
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
      sessionControllerProvider.overrideWith(session),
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
  return _Harness(adapter, announcements);
}

ResponseBody _applied({required bool paused}) => queueJson(<String, Object?>{
  'paused': paused,
  'paused_at': paused ? '2026-11-09T13:21:00+00:00' : null,
  'paused_by': null,
});

final Finder _confirmButton = find.byKey(
  const ValueKey<String>('pause-queue-confirm'),
);

void main() {
  for (final MeloraShell shell in <MeloraShell>[
    MeloraShell.mobile,
    MeloraShell.desktop,
  ]) {
    group('vista de la pausa en ${shell.name}', () {
      testWidgets('sin downloads.queue.manage no hay fila de pausa', (
        tester,
      ) async {
        await _pump(
          tester,
          shell,
          initiallyPaused: false,
          session: QueueReadOnlySession.new,
        );

        expect(find.byType(MeloraToggle), findsNothing);
        expect(find.text(AppStrings.adminPauseQueue), findsNothing);
        // El resto de «Queue settings» sigue.
        expect(find.text(AppStrings.adminMaxParallelJobs), findsOneWidget);
      });

      testWidgets('con manage la fila de pausa está', (tester) async {
        await _pump(tester, shell, initiallyPaused: false);

        expect(find.byType(MeloraToggle), findsOneWidget);
      });

      testWidgets('con un DELETE en vuelo, tocar no abre nada y el control '
          'está deshabilitado', (tester) async {
        final Completer<ResponseBody> response = Completer<ResponseBody>();
        await _pump(
          tester,
          shell,
          initiallyPaused: true,
          onPause: (_) => response.future,
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pump();
        expect(
          tester.widget<MeloraToggle>(find.byType(MeloraToggle)).onChanged,
          isNull,
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.adminPauseConfirmTitle), findsNothing);

        response.complete(_applied(paused: false));
        await tester.pumpAndSettle();
        expect(
          tester.widget<MeloraToggle>(find.byType(MeloraToggle)).onChanged,
          isNotNull,
        );
      });

      testWidgets('anuncios: pausar, reanudar y fallar dicen una cosa cada '
          'uno', (tester) async {
        int calls = 0;
        final _Harness harness = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (RequestOptions options) {
            calls++;
            return calls == 3
                ? queueJson(<String, Object>{'code': 'boom'}, 500)
                : _applied(paused: options.method == 'PUT');
          },
        );

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();
        expect(harness.announcements, <String>[
          AppStrings.adminPausedAnnouncement,
        ]);

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        expect(harness.announcements.last, AppStrings.adminResumedAnnouncement);
        expect(harness.announcements, hasLength(2));

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();
        expect(harness.announcements, hasLength(3));
        expect(harness.announcements.last, AppStrings.adminPauseFailed);
      });

      testWidgets('abrir la pantalla con la cola ya en pausa no anuncia nada', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          initiallyPaused: true,
        );

        expect(
          find.byKey(const ValueKey<String>('paused-note')),
          findsOneWidget,
        );
        expect(harness.announcements, isEmpty);
      });

      testWidgets('la nota de pausa no es región en vivo', (tester) async {
        final SemanticsHandle semantics = tester.ensureSemantics();
        await _pump(tester, shell, initiallyPaused: true);

        final SemanticsNode node = tester.getSemantics(
          find.byKey(const ValueKey<String>('paused-note')),
        );
        // El nodo de la nota puede fusionarse con un ancestro: se revisa la
        // cadena entera, porque una región en vivo se anuncia desde cualquiera.
        SemanticsNode? current = node;
        while (current != null) {
          expect(
            // ignore: deprecated_member_use
            current.getSemanticsData().hasFlag(SemanticsFlag.isLiveRegion),
            isFalse,
          );
          current = current.parent;
        }
        semantics.dispose();
      });

      testWidgets('un 403 al pausar relee la cola', (tester) async {
        final _Harness harness = await _pump(
          tester,
          shell,
          initiallyPaused: false,
          onPause: (_) => queueJson(<String, Object>{'code': 'forbidden'}, 403),
        );
        final int readsBefore = harness.queueReads;

        await tester.tap(find.byType(MeloraToggle));
        await tester.pumpAndSettle();
        await tester.tap(_confirmButton);
        await tester.pumpAndSettle();

        expect(harness.queueReads, greaterThan(readsBefore));
      });
    });
  }
}
