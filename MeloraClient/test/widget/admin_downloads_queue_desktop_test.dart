// M24c-1a C1b: «Server download queue» en escritorio (marcos D01, D02 y D08 de
// `docs/design/m24c-desktop.html`) lee `GET /admin/downloads/queue`. Los JSON
// tienen la forma que emite el servidor.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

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
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

Map<String, Object?> _account(
  String id,
  String displayName,
  int jobs,
  String tag,
) => <String, Object?>{
  'user_id': id,
  'display_name': displayName,
  'username': displayName.toLowerCase(),
  'avatar_version': null,
  'jobs': jobs,
  'tag': tag,
};

Map<String, Object?> _body({
  int downloading = 2,
  int queued = 4,
  int failed = 9,
  int retryable = 7,
  List<Map<String, Object?>>? accounts,
  Map<String, Object?>? brake,
  bool paused = false,
}) => <String, Object?>{
  'stats': <String, Object?>{
    'downloading': downloading,
    'queued': queued,
    'failed': failed,
    'retryable_failed': retryable,
  },
  'accounts':
      accounts ??
      <Map<String, Object?>>[
        _account('u-joel', 'Joel', 3, 'active'),
        _account('u-marta', 'Marta', 2, 'active'),
        _account('u-luis', 'Luis', 1, 'queued'),
      ],
  'pause': <String, Object?>{
    'paused': paused,
    'paused_at': null,
    'paused_by': null,
  },
  'brake':
      brake ??
      <String, Object?>{'state': 'none', 'reason': null, 'until': null},
  'max_parallel_jobs': 2,
  'max_parallel_jobs_limit': 4,
  'generated_at': '2026-11-09T13:20:00+00:00',
};

class _Adapter implements HttpClientAdapter {
  _Adapter(this.body);

  final Map<String, Object?> body;
  final List<RequestOptions> requests = <RequestOptions>[];

  @override
  void close({bool force = false}) {}

  @override
  Future<ResponseBody> fetch(
    RequestOptions options,
    Stream<Uint8List>? requestStream,
    Future<void>? cancelFuture,
  ) async {
    requests.add(options);
    return ResponseBody.fromString(
      jsonEncode(body),
      200,
      headers: <String, List<String>>{
        Headers.contentTypeHeader: <String>['application/json'],
      },
    );
  }
}

class _Session extends SessionController {
  @override
  SessionState build() => SessionState(
    phase: ConnectionPhase.authenticated,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: User(
      id: 'u-joel',
      username: 'joel',
      displayName: 'Joel',
      email: 'joel@melora.test',
      role: Role.owner,
      permissions: const <Permission>{Permission.downloadsQueueRead},
      avatarArtworkId: null,
      memberSince: DateTime.utc(2026),
      trackCount: 0,
    ),
    permissions: const <Permission>{Permission.downloadsQueueRead},
    rememberDevice: false,
    activeSessions: const [],
  );

  @override
  Future<void> refreshActiveSessions() async {}
}

Future<_Adapter> _pump(
  WidgetTester tester,
  Map<String, Object?> body,
  Widget home,
) async {
  tester.view.physicalSize = const Size(1400, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Adapter adapter = _Adapter(body);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(_Session.new),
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
      final _Adapter adapter = await _pump(tester, _body(), queue);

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
      expect(adapter.requests.single.uri.queryParameters['register'], 'false');
      // El chevron de D01 está en cada fila, y tocar la fila no navega.
      expect(find.text('›'), findsNWidgets(3));
      await tester.tap(find.text('Joel'));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.adminQueueTitle), findsOneWidget);
      expect(adapter.requests.length, 1);
    });

    testWidgets('D02: el freno sale como nota ámbar de lectura', (
      WidgetTester tester,
    ) async {
      final DateTime until = DateTime.utc(2026, 11, 9, 14, 32);
      await _pump(
        tester,
        _body(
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
        _body(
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

    testWidgets('los controles de «Queue settings» están deshabilitados', (
      WidgetTester tester,
    ) async {
      final _Adapter adapter = await _pump(tester, _body(paused: true), queue);

      final MeloraToggle toggle = tester.widget<MeloraToggle>(
        find.byType(MeloraToggle),
      );
      expect(toggle.value, isTrue, reason: 'refleja la pausa del servidor');
      expect(toggle.onChanged, isNull);

      await tester.tap(find.byType(MeloraToggle));
      await tester.tap(find.text(AppStrings.adminRetryFailedJobs));
      await tester.tap(find.text(AppStrings.adminMaxParallelJobs));
      await tester.tap(find.text('Marta'));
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
          _body(downloading: 2, queued: 4),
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
