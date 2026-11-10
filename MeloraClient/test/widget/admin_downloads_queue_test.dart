// M24c-1a C1a: «Server download queue» en móvil lee `GET
// /admin/downloads/queue`, no el mock de M0. Los JSON de aquí tienen la forma
// que emite el servidor (`admin_downloads_queue.py`), con `fromJson` real:
// `avatar_version` en cada cuenta y `pause.paused_by` (por defecto `null`; la fixture puede llevar autor).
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
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/features/admin/admin_downloads_queue_view.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart'
    show queueEntrySubtitle;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

const String _queuePath = '/api/v1/admin/downloads/queue';

const RealtimeHello _hello = RealtimeHello(
  sessionId: 's1',
  heartbeatSeconds: 15,
  streamTtlSeconds: 840,
);

AdminDownloadsQueueChangedEvent _queueEvent({
  required String generatedAt,
  int queued = 11,
}) => AdminDownloadsQueueChangedEvent(
  AdminDownloadsQueue.fromJson(
    queueBody(queued: queued)..['generated_at'] = generatedAt,
  ),
);

Future<void> _emit(WidgetTester tester, RealtimeEvent event) async {
  QueueChannelController.controller.add(event);
  await tester.pumpAndSettle();
}

Future<QueueAdapter> _pump(
  WidgetTester tester,
  QueueHandler handler, {
  void Function(ProviderContainer container)? onContainer,
}) async {
  tester.view.physicalSize = const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter(handler);
  QueueChannelController.controller =
      StreamController<RealtimeEvent>.broadcast();
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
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
  onContainer?.call(container);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const AdminScreen(section: 'queue'),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return adapter;
}

Future<QueueAdapter> _pumpHome(
  WidgetTester tester,
  QueueHandler handler, {
  void Function(ProviderContainer container)? onContainer,
}) async {
  final QueueAdapter adapter = QueueAdapter(handler);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
      playbackSchedulerProvider.overrideWithValue((_, _) {}),
      toastSchedulerProvider.overrideWithValue((_, _) {}),
      sessionControllerProvider.overrideWith(QueueSession.new),
      sessionDioProvider.overrideWithValue(Dio()..httpClientAdapter = adapter),
    ],
  );
  addTearDown(container.dispose);
  onContainer?.call(container);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: Scaffold(
          body: Consumer(
            builder: (context, ref, _) => Text(queueEntrySubtitle(ref)),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return adapter;
}

void main() {
  group('AdminDownloadsQueueRepository', () {
    Future<AdminDownloadsQueueResult> fetch(QueueHandler handler) {
      return AdminDownloadsQueueRepository(
        Dio()..httpClientAdapter = QueueAdapter(handler),
      ).fetchQueue(baseUrl: 'http://melora.test/', register: false);
    }

    test(
      'lee la forma del servidor y manda el register que se le pide',
      () async {
        final QueueAdapter adapter = QueueAdapter(
          (_) => queueJson(queueBody()),
        );
        final AdminDownloadsQueueResult result =
            await AdminDownloadsQueueRepository(
              Dio()..httpClientAdapter = adapter,
            ).fetchQueue(baseUrl: 'http://melora.test/', register: false);
        final AdminDownloadsQueue queue =
            (result as AdminDownloadsQueueLoaded).queue;
        expect(queue.stats.downloading, 2);
        expect(queue.stats.retryableFailed, 7);
        expect(
          queue.accounts.map((AdminQueueAccount a) => a.displayName),
          <String>['Joel', 'Marta', 'Luis'],
        );
        expect(queue.accounts[0].isActive, isTrue);
        expect(queue.accounts[2].isActive, isFalse);
        expect(queue.pause.isPaused, isFalse);
        expect(queue.maxParallelJobs, 2);
        expect(adapter.requests.single.uri.path, _queuePath);
        expect(adapter.requests.single.uri.queryParameters, <String, String>{
          'register': 'false',
        });
      },
    );

    test('el freno y la pausa salen del cuerpo', () async {
      final AdminDownloadsQueueResult result = await fetch(
        (_) => queueJson(
          queueBody(
            paused: true,
            brake: <String, Object?>{
              'state': 'active',
              'reason': 'rate_limited',
              'until': '2026-11-09T14:32:00+00:00',
            },
          ),
        ),
      );
      final AdminDownloadsQueue queue =
          (result as AdminDownloadsQueueLoaded).queue;
      expect(queue.pause.isPaused, isTrue);
      expect(queue.brake.state, AdminQueueBrakeState.active);
      expect(queue.brake.reason, 'rate_limited');
      expect(queue.brake.until, DateTime.utc(2026, 11, 9, 14, 32));
    });

    test('403, 503 y cuerpo ilegible son resultados distintos', () async {
      expect(
        await fetch(
          (_) => queueJson(<String, Object>{
            'code': 'auth.permission_denied',
          }, 403),
        ),
        isA<AdminDownloadsQueueForbidden>(),
      );
      expect(
        await fetch(
          (_) => queueJson(<String, Object>{'code': 'unavailable'}, 503),
        ),
        isA<AdminDownloadsQueueUnavailable>(),
      );
      expect(
        await fetch((_) => queueJson(<String, Object>{'nope': 1})),
        isA<AdminDownloadsQueueFailure>(),
      );
      expect(
        await fetch((_) => queueJson(<Object>[])),
        isA<AdminDownloadsQueueFailure>(),
      );
    });
  });

  group('Server download queue (móvil)', () {
    testWidgets('01: en marcha, con cifras, cuentas y ajustes reales', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => queueJson(queueBody()),
      );

      expect(adapter.requests.first.uri.queryParameters['register'], 'true');
      expect(find.text('2'), findsWidgets);
      expect(find.text('4'), findsOneWidget);
      expect(find.text('9'), findsOneWidget);
      expect(
        find.text(AppStrings.adminQueueFailedStat.toUpperCase()),
        findsOne,
      );
      expect(find.text('Joel'), findsOneWidget);
      expect(find.text('3 jobs'), findsOneWidget);
      expect(find.text('1 job'), findsOneWidget);
      expect(find.text(AppStrings.adminJobActive), findsNWidgets(2));
      expect(find.text(AppStrings.adminJobQueued), findsOneWidget);
      expect(find.text(AppStrings.adminRetryableCount(7)), findsOneWidget);
      // Sin freno no hay nota.
      expect(find.textContaining('Slowed down'), findsNothing);
    });

    testWidgets('02: con freno, la nota ámbar dice hasta cuándo y por qué', (
      WidgetTester tester,
    ) async {
      final DateTime until = DateTime.utc(2026, 11, 9, 14, 32);
      await _pump(
        tester,
        (_) => queueJson(
          queueBody(
            downloading: 0,
            queued: 6,
            brake: <String, Object?>{
              'state': 'active',
              'reason': 'rate_limited',
              'until': until.toIso8601String(),
            },
          ),
        ),
      );

      final DateTime local = until.toLocal();
      final String clock =
          '${local.hour.toString().padLeft(2, '0')}:'
          '${local.minute.toString().padLeft(2, '0')}';
      expect(
        find.text('Slowed down until $clock — YouTube rate limit'),
        findsOneWidget,
      );
      expect(find.text(AppStrings.adminQueueSlowedDownSub), findsOneWidget);
    });

    testWidgets('02: recuperándose, dice que va de uno en uno', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        (_) => queueJson(
          queueBody(
            brake: <String, Object?>{
              'state': 'recovering',
              'reason': 'bot_check',
              'until': '2026-11-09T12:00:00+00:00',
            },
          ),
        ),
      );

      expect(
        find.text('Downloading one at a time for a while — YouTube bot check'),
        findsOneWidget,
      );
    });

    testWidgets('08: vacía, con la fila de «The server queue is empty»', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        (_) => queueJson(
          queueBody(
            downloading: 0,
            queued: 0,
            failed: 0,
            retryable: 0,
            accounts: <Map<String, Object?>>[],
          ),
        ),
      );

      expect(find.text(AppStrings.adminQueueIdle), findsOneWidget);
      expect(find.text(AppStrings.adminQueueIdleSub), findsOneWidget);
      expect(find.text(AppStrings.adminNoFailedDownloads), findsOneWidget);
    });

    testWidgets('máximo y reintento de «Queue settings» siguen inertes', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        (_) => queueJson(queueBody(paused: true, maxParallel: 3)),
      );

      final MeloraToggle toggle = tester.widget<MeloraToggle>(
        find.byType(MeloraToggle),
      );
      expect(toggle.value, isTrue, reason: 'refleja la pausa del servidor');
      expect(toggle.onChanged, isNotNull, reason: 'la pausa llegó en M24c-2');
      expect(find.text('3'), findsOneWidget);

      await tester.tap(find.text(AppStrings.adminRetryFailedJobs));
      await tester.tap(find.text(AppStrings.adminMaxParallelJobs));
      await tester.pumpAndSettle();
      // Nada que abrir ni nada que pedir: solo la lectura inicial.
      expect(find.byType(BottomSheet), findsNothing);
    });

    testWidgets('403: mensaje persistente y sin «Try again»', (
      WidgetTester tester,
    ) async {
      await _pump(
        tester,
        (_) =>
            queueJson(<String, Object>{'code': 'auth.permission_denied'}, 403),
      );

      expect(find.text(AppStrings.adminQueueForbidden), findsOneWidget);
      expect(find.text(AppStrings.adminUsersRetry), findsNothing);
    });

    testWidgets('503: error con «Try again», y reintentar relee', (
      WidgetTester tester,
    ) async {
      bool isBusy = true;
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => isBusy
            ? queueJson(<String, Object>{'code': 'unavailable'}, 503)
            : queueJson(queueBody()),
      );

      expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);

      isBusy = false;
      await tester.tap(find.text(AppStrings.adminUsersRetry));
      await tester.pumpAndSettle();

      expect(adapter.requests.length, 2);
      expect(find.text(AppStrings.adminQueueUnavailable), findsNothing);
      expect(find.text('Joel'), findsOneWidget);
    });

    testWidgets('relee cada 30 s mientras está abierta', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => queueJson(queueBody()),
      );
      expect(adapter.requests.length, 1);

      await tester.pump(adminQueuePollInterval);
      await tester.pumpAndSettle();

      expect(adapter.requests.length, 2);
    });

    testWidgets('las filas de cuenta muestran el chevron pero no navegan', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => queueJson(queueBody()),
      );

      expect(find.text('›'), findsNWidgets(3));
      await tester.tap(find.text('Joel'));
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.adminQueueTitle), findsOneWidget);
      expect(adapter.requests.length, 1);
    });

    testWidgets('con avatar_version pide la foto y la pinta', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        (RequestOptions options) => options.uri.path.endsWith('/avatar')
            ? ResponseBody.fromBytes(queueTinyPng, 200)
            : queueJson(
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
                  ],
                ),
              ),
      );

      expect(
        adapter.requests.map((RequestOptions r) => r.uri.path),
        contains('/api/v1/users/u-joel/avatar'),
      );
      expect(find.byType(Image), findsOneWidget);
    });

    testWidgets('si una relectura falla, siguen las cifras con el aviso', (
      WidgetTester tester,
    ) async {
      bool isBusy = false;
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => isBusy
            ? queueJson(<String, Object>{'code': 'unavailable'}, 503)
            : queueJson(queueBody()),
      );
      expect(find.text('9'), findsOneWidget);

      isBusy = true;
      await tester.pump(adminQueuePollInterval);
      await tester.pumpAndSettle();

      expect(adapter.requests.length, 2);
      expect(find.text('9'), findsOneWidget);
      expect(find.text('Joel'), findsOneWidget);
      expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);
      expect(find.text(AppStrings.adminUsersRetry), findsOneWidget);

      isBusy = false;
      await tester.tap(find.text(AppStrings.adminUsersRetry));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.adminQueueUnavailable), findsNothing);
      expect(find.text('Joel'), findsOneWidget);
    });

    testWidgets('el 403 borra el contenido y deja de releer', (
      WidgetTester tester,
    ) async {
      bool isForbidden = false;
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => isForbidden
            ? queueJson(<String, Object>{'code': 'auth.permission_denied'}, 403)
            : queueJson(queueBody()),
      );
      isForbidden = true;
      await tester.pump(adminQueuePollInterval);
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.adminQueueForbidden), findsOneWidget);
      expect(find.text('Joel'), findsNothing);
      expect(find.byType(RefreshIndicator), findsNothing);
      final int before = adapter.requests.length;

      await tester.pump(const Duration(seconds: 60));
      await tester.pumpAndSettle();

      expect(adapter.requests.length, before);
    });

    group('la última cola buena no sobrevive a otra sesión', () {
      Future<void> pumpThen(
        WidgetTester tester,
        SessionState Function(SessionState current) change, {
        required QueueHandler afterChange,
      }) async {
        late ProviderContainer container;
        bool hasChanged = false;
        await _pump(
          tester,
          (RequestOptions options) =>
              hasChanged ? afterChange(options) : queueJson(queueBody()),
          onContainer: (ProviderContainer c) => container = c,
        );
        expect(find.text('Joel'), findsOneWidget);

        hasChanged = true;
        final QueueSession session =
            container.read(sessionControllerProvider.notifier) as QueueSession;
        session.replaceState(change(container.read(sessionControllerProvider)));
        await tester.pumpAndSettle();
      }

      testWidgets('sin servidor: error solo, sin las cifras de antes', (
        WidgetTester tester,
      ) async {
        await pumpThen(
          tester,
          (SessionState s) => SessionState(
            phase: s.phase,
            user: s.user,
            permissions: s.permissions,
            rememberDevice: s.rememberDevice,
            activeSessions: s.activeSessions,
          ),
          afterChange: (_) => queueJson(queueBody()),
        );

        expect(find.text(AppStrings.adminQueueLoadFailed), findsOneWidget);
        expect(find.text('Joel'), findsNothing);
        expect(find.text('9'), findsNothing);
      });

      testWidgets('cambiar solo la cuenta provoca una petición nueva', (
        WidgetTester tester,
      ) async {
        late ProviderContainer container;
        final QueueAdapter adapter = await _pump(
          tester,
          (_) => queueJson(queueBody()),
          onContainer: (ProviderContainer c) => container = c,
        );
        final int before = adapter.requests.length;

        final SessionState current = container.read(sessionControllerProvider);
        (container.read(sessionControllerProvider.notifier) as QueueSession)
            .replaceState(
              current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
            );
        await tester.pumpAndSettle();

        expect(adapter.requests.length, before + 1);
      });

      testWidgets('otro servidor que falla: error solo, sin las de antes', (
        WidgetTester tester,
      ) async {
        await pumpThen(
          tester,
          (SessionState s) => s.copyWith(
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
          afterChange: (_) =>
              queueJson(<String, Object>{'code': 'unavailable'}, 503),
        );

        expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);
        expect(find.text('Joel'), findsNothing);
        expect(find.text('9'), findsNothing);
      });

      // Riverpod conserva el valor anterior mientras recarga: sin cuidado, la
      // cola vieja se sellaba con la sesión nueva y se pintaba (M-1).
      for (final (String name, SessionState Function(SessionState) change)
          in <(String, SessionState Function(SessionState))>[
            (
              'otro servidor',
              (SessionState s) => s.copyWith(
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
            ),
            (
              'otra cuenta',
              (SessionState s) =>
                  s.copyWith(user: s.user!.copyWith(id: 'u-otra')),
            ),
          ]) {
        testWidgets('$name: mientras la petición nueva está en vuelo y si '
            'falla, no aparece la cola vieja', (WidgetTester tester) async {
          final Completer<ResponseBody> pending = Completer<ResponseBody>();
          late ProviderContainer container;
          bool hasChanged = false;
          await _pump(
            tester,
            (RequestOptions options) =>
                hasChanged ? pending.future : queueJson(queueBody()),
            onContainer: (ProviderContainer c) => container = c,
          );
          expect(find.text('Joel'), findsOneWidget);

          hasChanged = true;
          (container.read(sessionControllerProvider.notifier) as QueueSession)
              .replaceState(change(container.read(sessionControllerProvider)));
          await tester.pump();
          expect(find.text('Joel'), findsNothing);
          expect(find.text('9'), findsNothing);

          pending.complete(
            queueJson(<String, Object>{'code': 'unavailable'}, 503),
          );
          await tester.pumpAndSettle();
          expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);
          expect(find.text('Joel'), findsNothing);
          expect(find.text('9'), findsNothing);
        });
      }
    });

    group('la relectura retenida no parpadea', () {
      testWidgets('primera respuesta 503: el aviso sigue, sin texto de carga', (
        WidgetTester tester,
      ) async {
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        bool isFirst = true;
        await _pump(tester, (RequestOptions options) {
          if (isFirst) {
            isFirst = false;
            return queueJson(<String, Object>{'code': 'unavailable'}, 503);
          }
          return pending.future;
        });
        expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);

        await tester.pump(adminQueuePollInterval);
        await tester.pump();

        expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);
        expect(find.text(AppStrings.adminQueueLoading), findsNothing);

        pending.complete(queueJson(queueBody()));
        await tester.pumpAndSettle();
      });

      testWidgets('misma sesión con cola buena: las cifras siguen', (
        WidgetTester tester,
      ) async {
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        bool isFirst = true;
        await _pump(tester, (RequestOptions options) {
          if (isFirst) {
            isFirst = false;
            return queueJson(queueBody());
          }
          return pending.future;
        });
        expect(find.text('Joel'), findsOneWidget);

        await tester.pump(adminQueuePollInterval);
        await tester.pump();

        expect(find.text('9'), findsOneWidget);
        expect(find.text('Joel'), findsOneWidget);
        expect(find.text(AppStrings.adminQueueLoading), findsNothing);

        pending.complete(queueJson(queueBody()));
        await tester.pumpAndSettle();
      });
    });

    testWidgets('al salir de la pantalla no quedan peticiones', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pump(
        tester,
        (_) => queueJson(queueBody()),
      );
      expect(adapter.requests.length, 1);

      await tester.pumpWidget(const MaterialApp(home: SizedBox()));
      await tester.pump(const Duration(seconds: 60));

      expect(adapter.requests.length, 1);
    });

    testWidgets('la entrada del perfil enseña el número real del mismo GET', (
      WidgetTester tester,
    ) async {
      final QueueAdapter adapter = await _pumpHome(
        tester,
        (_) => queueJson(queueBody(downloading: 2, queued: 4)),
      );

      expect(find.text(AppStrings.adminQueueSub(6)), findsOneWidget);
      expect(adapter.requests.single.uri.queryParameters['register'], 'false');
    });

    testWidgets('la entrada del perfil: vacía dice que no hay trabajos', (
      WidgetTester tester,
    ) async {
      await _pumpHome(
        tester,
        (_) => queueJson(queueBody(downloading: 0, queued: 0, accounts: [])),
      );
      expect(find.text(AppStrings.adminQueueIdle), findsOneWidget);
    });

    testWidgets('la entrada del perfil no inventa un número si falla', (
      WidgetTester tester,
    ) async {
      await _pumpHome(
        tester,
        (_) => queueJson(<String, Object>{'code': 'unavailable'}, 503),
      );
      expect(find.text(AppStrings.adminQueueEntryUnknown), findsOneWidget);
    });

    testWidgets('la entrada del perfil ignora la lectura de otra sesión', (
      WidgetTester tester,
    ) async {
      final Completer<ResponseBody> pending = Completer<ResponseBody>();
      late ProviderContainer container;
      bool hasChanged = false;
      await _pumpHome(
        tester,
        (_) => hasChanged
            ? pending.future
            : queueJson(queueBody(downloading: 2, queued: 4)),
        onContainer: (ProviderContainer c) => container = c,
      );
      expect(find.text(AppStrings.adminQueueSub(6)), findsOneWidget);

      hasChanged = true;
      final SessionState current = container.read(sessionControllerProvider);
      (container.read(sessionControllerProvider.notifier) as QueueSession)
          .replaceState(
            current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
          );
      await tester.pump();

      expect(find.text(AppStrings.adminQueueSub(6)), findsNothing);
      expect(find.text(AppStrings.adminQueueEntryUnknown), findsOneWidget);

      pending.complete(queueJson(queueBody()));
      await tester.pumpAndSettle();
    });

    testWidgets('A→B→A: la cola vieja de A no vuelve como última buena', (
      WidgetTester tester,
    ) async {
      final Completer<ResponseBody> pending = Completer<ResponseBody>();
      late ProviderContainer container;
      String mode = 'a';
      await _pump(
        tester,
        (_) => switch (mode) {
          'a' => queueJson(queueBody()),
          'b' => queueJson(<String, Object>{'code': 'unavailable'}, 503),
          _ => pending.future,
        },
        onContainer: (ProviderContainer c) => container = c,
      );
      expect(find.text('Joel'), findsOneWidget);

      final SessionState sessionA = container.read(sessionControllerProvider);
      final QueueSession session =
          container.read(sessionControllerProvider.notifier) as QueueSession;
      mode = 'b';
      session.replaceState(
        sessionA.copyWith(user: sessionA.user!.copyWith(id: 'u-otra')),
      );
      await tester.pumpAndSettle();
      expect(find.text('Joel'), findsNothing);

      mode = 'pending';
      session.replaceState(sessionA);
      await tester.pump();

      expect(find.text('Joel'), findsNothing);
      expect(find.text('9'), findsNothing);
      expect(find.text(AppStrings.adminQueueLoading), findsOneWidget);

      pending.complete(queueJson(queueBody()));
      await tester.pumpAndSettle();
    });

    group('tiempo real (M24c-1b)', () {
      const String newer = '2026-11-09T13:20:05.000000+00:00';
      const String older = '2026-11-09T13:19:00.000000+00:00';

      testWidgets('un evento posterior cambia la cifra en pantalla', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          (_) => queueJson(queueBody()),
        );
        expect(find.text('4'), findsOneWidget);
        expect(find.text('11'), findsNothing);

        await _emit(tester, _queueEvent(generatedAt: newer));

        expect(find.text('11'), findsOneWidget);
        expect(find.text('4'), findsNothing);
        expect(adapter.requests.length, 1, reason: 'sin petición nueva');
      });

      testWidgets('un evento anterior a lo mostrado no la cambia', (
        WidgetTester tester,
      ) async {
        await _pump(tester, (_) => queueJson(queueBody()));

        await _emit(tester, _queueEvent(generatedAt: older));

        expect(find.text('4'), findsOneWidget);
        expect(find.text('11'), findsNothing);
      });

      testWidgets('un evento que llega con otra sesión no se pinta', (
        WidgetTester tester,
      ) async {
        late ProviderContainer container;
        final Completer<ResponseBody> pending = Completer<ResponseBody>();
        bool hasChanged = false;
        await _pump(
          tester,
          (_) => hasChanged ? pending.future : queueJson(queueBody()),
          onContainer: (ProviderContainer c) => container = c,
        );
        hasChanged = true;
        final SessionState current = container.read(sessionControllerProvider);
        (container.read(sessionControllerProvider.notifier) as QueueSession)
            .replaceState(
              current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
            );
        // Sin bombear entre medias: la pantalla aún enseña la cola de antes.
        QueueChannelController.controller.add(_queueEvent(generatedAt: newer));
        await tester.pump();

        expect(find.text('11'), findsNothing);

        pending.complete(queueJson(queueBody()));
        await tester.pumpAndSettle();
        expect(find.text('11'), findsNothing);
      });

      testWidgets('la lectura posterior al evento gana al evento', (
        WidgetTester tester,
      ) async {
        bool isLater = false;
        await _pump(
          tester,
          (_) => isLater
              ? queueJson(
                  queueBody(queued: 20)
                    ..['generated_at'] = '2026-11-09T13:21:00.000000+00:00',
                )
              : queueJson(queueBody()),
        );
        await _emit(tester, _queueEvent(generatedAt: newer));
        expect(find.text('11'), findsOneWidget);

        isLater = true;
        await tester.pump(adminQueuePollInterval);
        await tester.pumpAndSettle();

        expect(find.text('20'), findsOneWidget);
        expect(find.text('11'), findsNothing);
      });

      testWidgets('un evento posterior gana a una relectura más vieja que '
          'responde tarde', (WidgetTester tester) async {
        final Completer<ResponseBody> late = Completer<ResponseBody>();
        int calls = 0;
        await _pump(
          tester,
          (_) => ++calls == 1 ? queueJson(queueBody()) : late.future,
        );

        // La relectura sale (G0 en pantalla), y mientras tarda llega G2.
        await tester.pump(adminQueuePollInterval);
        await _emit(tester, _queueEvent(generatedAt: newer));
        expect(find.text('11'), findsOneWidget);

        // Responde con G1, entre G0 y G2.
        late.complete(
          queueJson(
            queueBody(queued: 7)
              ..['generated_at'] = '2026-11-09T13:20:02.000000+00:00',
          ),
        );
        await tester.pumpAndSettle();

        expect(find.text('11'), findsOneWidget);
        expect(find.text('7'), findsNothing);
      });

      testWidgets('un RealtimeHello con 403 en pantalla no hace peticiones', (
        WidgetTester tester,
      ) async {
        int calls = 0;
        final QueueAdapter adapter = await _pump(
          tester,
          (_) => ++calls == 1
              ? queueJson(queueBody())
              : queueJson(<String, Object>{
                  'code': 'auth.permission_denied',
                }, 403),
        );
        await tester.pump(adminQueuePollInterval);
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.adminQueueForbidden), findsOneWidget);
        final int before = adapter.requests.length;

        await _emit(tester, _hello);

        expect(adapter.requests.length, before);
      });

      testWidgets(
        'al salir de la pantalla, el perfil relee con register=false',
        (WidgetTester tester) async {
          final QueueAdapter adapter = QueueAdapter(
            (_) => queueJson(queueBody()),
          );
          QueueChannelController.controller =
              StreamController<RealtimeEvent>.broadcast();
          final ProviderContainer container = ProviderContainer(
            overrides: [
              platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
              playbackSchedulerProvider.overrideWithValue((_, _) {}),
              toastSchedulerProvider.overrideWithValue((_, _) {}),
              sessionControllerProvider.overrideWith(QueueSession.new),
              realtimeChannelControllerProvider.overrideWith(
                QueueChannelController.new,
              ),
              sessionDioProvider.overrideWithValue(
                Dio()..httpClientAdapter = adapter,
              ),
            ],
          );
          addTearDown(container.dispose);
          await tester.pumpWidget(
            UncontrolledProviderScope(
              container: container,
              child: MaterialApp(
                theme: MeloraTheme.mobile(),
                home: Consumer(
                  builder: (context, ref, _) => Scaffold(
                    body: Column(
                      children: [
                        Text(queueEntrySubtitle(ref)),
                        TextButton(
                          onPressed: () => Navigator.of(context).push(
                            MaterialPageRoute<void>(
                              builder: (_) => const AdminDownloadsQueueView(),
                            ),
                          ),
                          child: const Text('abrir'),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
          expect(adapter.requests.length, 1);

          await tester.tap(find.text('abrir'));
          await tester.pumpAndSettle();
          expect(adapter.requests.length, 2);
          expect(adapter.requests.last.uri.queryParameters['register'], 'true');

          Navigator.of(
            tester.element(find.byType(AdminDownloadsQueueView)),
          ).pop();
          await tester.pumpAndSettle();

          expect(adapter.requests.length, 3);
          expect(
            adapter.requests.last.uri.queryParameters['register'],
            'false',
          );
        },
      );

      testWidgets('un RealtimeHello relee con register=true', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          (_) => queueJson(queueBody()),
        );
        expect(adapter.requests.length, 1);

        await _emit(tester, _hello);

        expect(adapter.requests.length, 2);
        expect(adapter.requests.last.uri.queryParameters['register'], 'true');
      });

      testWidgets('sin la pantalla montada, el evento no hace nada', (
        WidgetTester tester,
      ) async {
        final QueueAdapter adapter = await _pump(
          tester,
          (_) => queueJson(queueBody()),
        );
        await tester.pumpWidget(const MaterialApp(home: SizedBox()));

        QueueChannelController.controller.add(_queueEvent(generatedAt: newer));
        QueueChannelController.controller.add(_hello);
        await tester.pumpAndSettle();

        expect(adapter.requests.length, 1);
      });
    });

    testWidgets('mientras carga hay texto propio, no un fallo', (
      WidgetTester tester,
    ) async {
      final Completer<ResponseBody> pending = Completer<ResponseBody>();
      tester.view.physicalSize = const Size(412, 2000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final ProviderContainer container = ProviderContainer(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          sessionControllerProvider.overrideWith(QueueSession.new),
          realtimeChannelControllerProvider.overrideWith(
            QueueChannelController.new,
          ),
          sessionDioProvider.overrideWithValue(
            Dio()..httpClientAdapter = QueueAdapter((_) => pending.future),
          ),
        ],
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const AdminDownloadsQueueView(),
          ),
        ),
      );
      await tester.pump();

      expect(find.text(AppStrings.adminQueueLoading), findsOneWidget);
      expect(find.text(AppStrings.adminQueueLoadFailed), findsNothing);

      pending.complete(queueJson(queueBody()));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.adminQueueLoading), findsNothing);
    });
  });
}
