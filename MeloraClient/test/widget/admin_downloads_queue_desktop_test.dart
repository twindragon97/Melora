// M24c-1a C1b: «Server download queue» en escritorio (marcos D01, D02 y D08 de
// `docs/design/m24c-desktop.html`) lee `GET /admin/downloads/queue`. Los JSON
// tienen la forma que emite el servidor.
library;

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

Future<QueueAdapter> _pump(
  WidgetTester tester,
  Map<String, Object?> body,
  Widget home,
) async {
  tester.view.physicalSize = const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter(
    (RequestOptions options) => options.uri.path.endsWith('/avatar')
        ? ResponseBody.fromBytes(queueTinyPng, 200)
        : queueJson(body),
  );
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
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
      child: home is MaterialApp
          ? home
          : MaterialApp(theme: MeloraTheme.desktop(), home: home),
    ),
  );
  await tester.pumpAndSettle();
  return adapter;
}

String _clock(DateTime utc) {
  final DateTime local = utc.toLocal();
  return '${local.hour.toString().padLeft(2, '0')}:'
      '${local.minute.toString().padLeft(2, '0')}';
}

void main() {
  const Widget queue = AdminScreen(section: 'queue');

  group('escritorio', () {
    testWidgets('D01: tabla de cuentas, cifras y ajustes lado a lado', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(tester, queueBody(), queue);

      expect(find.text(AppStrings.adminQueueTitle), findsOneWidget);
      expect(find.text(AppStrings.adminQueueLead), findsOneWidget);
      // Cabecera de la tabla.
      for (final String header in <String>[
        AppStrings.adminQueueColumnAccount,
        AppStrings.adminQueueColumnJobs,
        AppStrings.adminQueueColumnState,
      ]) {
        expect(find.text(header.toUpperCase()), findsOneWidget);
      }
      // Cuentas en el orden del servidor, con su número de trabajos y estado.
      expect(find.text('Joel'), findsOneWidget);
      expect(find.text('Marta'), findsOneWidget);
      expect(find.text('Luis'), findsOneWidget);
      expect(find.text(AppStrings.adminJobCount(3)), findsOneWidget);
      expect(find.text(AppStrings.adminJobCount(1)), findsOneWidget);
      expect(find.text(AppStrings.adminJobActive), findsNWidgets(2));
      expect(find.text(AppStrings.adminJobQueued), findsOneWidget);
      // Cifras reales.
      expect(find.text('2'), findsNWidgets(2), reason: 'cifra y paralelos');
      expect(find.text('4'), findsOneWidget);
      expect(find.text('9'), findsOneWidget);
      expect(find.text(AppStrings.adminRetryableCount(7)), findsOneWidget);
      // Tabla a la izquierda, ajustes a la derecha, a la misma altura.
      final Offset accounts = tester.getTopLeft(
        find.text(AppStrings.adminJobsByAccount.toUpperCase()),
      );
      final Offset settings = tester.getTopLeft(
        find.text(AppStrings.adminQueueSettings.toUpperCase()),
      );
      expect(settings.dx, greaterThan(accounts.dx + 300));
      expect(settings.dy, accounts.dy);
      // Sin freno no hay nota.
      expect(find.textContaining('Slowed down'), findsNothing);
      expect(adapter.requests.single.uri.queryParameters['register'], 'true');
      // El chevron de D01 está en cada fila; tocarla no navega: abre el panel
      // D05 (M24c-4) en la misma página, que lee la ficha de la cuenta.
      expect(find.text('›'), findsNWidgets(3));
      await tester.tap(find.text('Joel'));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.adminQueueTitle), findsOneWidget);
      expect(
        find.byKey(const ValueKey<String>('queue-account-panel')),
        findsOneWidget,
      );
      expect(adapter.requests.length, 2);
    });

    testWidgets('con avatar_version la tabla pide la foto y la pinta', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        queueBody(
          accounts: <Map<String, Object?>>[
            queueAccount(
              'u-joel',
              'Joel',
              'joel',
              3,
              'active',
              avatarVersion: 'v1',
            ),
            queueAccount('u-luis', 'Luis', 'luis', 1, 'queued'),
          ],
        ),
        queue,
      );

      expect(
        adapter.requests.map((RequestOptions r) => r.uri.path),
        contains('/api/v1/users/u-joel/avatar'),
      );
      expect(find.byType(Image), findsOneWidget);
    });

    testWidgets('D02: el freno sale como nota ámbar de lectura', (
      WidgetTester tester,
    ) async {
      final DateTime until = DateTime.utc(2026, 11, 9, 14, 32);
      await _pump(
        tester,
        queueBody(
          downloading: 0,
          queued: 6,
          brake: <String, Object?>{
            'state': 'active',
            'reason': 'rate_limited',
            'until': until.toIso8601String(),
          },
        ),
        queue,
      );

      expect(
        find.text('Slowed down until ${_clock(until)} — YouTube rate limit'),
        findsOneWidget,
      );
      expect(find.text(AppStrings.adminQueueSlowedDownSub), findsOneWidget);
      // Es lectura, separada del interruptor de pausa, que no se mueve.
      expect(
        tester.widget<MeloraToggle>(find.byType(MeloraToggle)).value,
        isFalse,
      );
    });

    testWidgets('D08: cola vacía dice que está vacía y no pinta la tabla', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        queueBody(
          downloading: 0,
          queued: 0,
          failed: 0,
          retryable: 0,
          accounts: <Map<String, Object?>>[],
        ),
        queue,
      );

      expect(find.text(AppStrings.adminQueueIdle), findsOneWidget);
      expect(find.text(AppStrings.adminQueueIdleSub), findsOneWidget);
      expect(
        find.text(AppStrings.adminQueueColumnAccount.toUpperCase()),
        findsNothing,
      );
      expect(find.text(AppStrings.adminNoFailedDownloads), findsOneWidget);
    });

    testWidgets('el máximo sigue inerte sin permiso', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        queueBody(paused: true),
        queue,
      );

      final MeloraToggle toggle = tester.widget<MeloraToggle>(
        find.byType(MeloraToggle),
      );
      expect(toggle.value, isTrue, reason: 'refleja la pausa del servidor');
      expect(toggle.onChanged, isNotNull, reason: 'la pausa llegó en M24c-2');

      // El reintento ya no es inerte desde M24c-6: lo cubre
      // `admin_queue_retry_flow_test.dart`.
      await tester.tap(find.text(AppStrings.adminMaxParallelJobs));
      await tester.pumpAndSettle();
      // Solo la lectura inicial: ninguna pulsación pide nada.
      expect(adapter.requests.length, 1);
      expect(
        tester.widget<MeloraToggle>(find.byType(MeloraToggle)).value,
        isTrue,
      );
    });

    testWidgets(
      'la entrada «Server download queue» navega y cuenta de verdad',
      (WidgetTester tester) async {
        final GoRouter router = GoRouter(
          routes: <RouteBase>[
            GoRoute(
              path: '/',
              builder: (_, _) => const DesktopSettingsScreen(),
            ),
            GoRoute(
              path: '/admin/:section',
              builder: (_, GoRouterState state) =>
                  Text('admin:${state.pathParameters['section']}'),
            ),
          ],
        );
        addTearDown(router.dispose);
        await _pump(
          tester,
          queueBody(downloading: 2, queued: 4),
          MaterialApp.router(
            theme: MeloraTheme.desktop(),
            routerConfig: router,
          ),
        );

        // Número real del mismo GET, no el del mock.
        expect(find.text(AppStrings.adminQueueSub(6)), findsOneWidget);

        await tester.ensureVisible(find.text(AppStrings.adminQueueTitle));
        await tester.tap(find.text(AppStrings.adminQueueTitle));
        await tester.pumpAndSettle();
        expect(find.text('admin:queue'), findsOneWidget);
      },
    );
  });
}
