// M24c-1a C1a: «Server download queue» en móvil lee `GET
// /admin/downloads/queue`, no el mock de M0. Los JSON de aquí tienen la forma
// que emite el servidor (`admin_downloads_queue.py`), con `fromJson` real:
// `avatar_version` en cada cuenta y `pause.paused_by` siempre `null`.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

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
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_downloads_queue_view.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart'
    show queueEntrySubtitle;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/melora_toggle.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

const String _queuePath = '/api/v1/admin/downloads/queue';

Map<String, Object?> _body({
  int downloading = 2,
  int queued = 4,
  int failed = 9,
  int retryable = 7,
  List<Map<String, Object?>>? accounts,
  bool paused = false,
  Map<String, Object?>? brake,
  int maxParallel = 2,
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
        _account('u-joel', 'Joel', 'joel', 3, 'active'),
        _account('u-marta', 'Marta', 'marta', 2, 'active'),
        _account('u-luis', 'Luis', 'luis', 1, 'queued'),
      ],
  'pause': <String, Object?>{
    'paused': paused,
    'paused_at': paused ? '2026-11-09T13:20:00+00:00' : null,
    'paused_by': null,
  },
  'brake':
      brake ??
      <String, Object?>{'state': 'none', 'reason': null, 'until': null},
  'max_parallel_jobs': maxParallel,
  'max_parallel_jobs_limit': 4,
  // Con microsegundos, como los emite Python.
  'generated_at': '2026-11-09T13:20:00.123456+00:00',
};

Map<String, Object?> _account(
  String id,
  String displayName,
  String username,
  int jobs,
  String tag, {
  String? avatarVersion,
}) => <String, Object?>{
  'user_id': id,
  'display_name': displayName,
  'username': username,
  'avatar_version': avatarVersion,
  'jobs': jobs,
  'tag': tag,
};

final Uint8List _tinyPng = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
);

typedef _Handler = FutureOr<ResponseBody> Function(RequestOptions options);

class _Adapter implements HttpClientAdapter {
  _Adapter(this.handler);

  final _Handler handler;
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
    return handler(options);
  }
}

ResponseBody _json(Object body, [int status = 200]) => ResponseBody.fromString(
  jsonEncode(body),
  status,
  headers: <String, List<String>>{
    Headers.contentTypeHeader: <String>['application/json'],
  },
);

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

Future<_Adapter> _pump(WidgetTester tester, _Handler handler) async {
  tester.view.physicalSize = const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Adapter adapter = _Adapter(handler);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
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
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const AdminScreen(section: 'queue'),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return adapter;
}

Future<_Adapter> _pumpHome(WidgetTester tester, _Handler handler) async {
  final _Adapter adapter = _Adapter(handler);
  final ProviderContainer container = ProviderContainer(
    overrides: [
      platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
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
    Future<AdminDownloadsQueueResult> fetch(_Handler handler) {
      return AdminDownloadsQueueRepository(
        Dio()..httpClientAdapter = _Adapter(handler),
      ).fetchQueue(baseUrl: 'http://melora.test/');
    }

    test('lee la forma del servidor y pide siempre register=false', () async {
      final _Adapter adapter = _Adapter((_) => _json(_body()));
      final AdminDownloadsQueueResult result =
          await AdminDownloadsQueueRepository(
            Dio()..httpClientAdapter = adapter,
          ).fetchQueue(baseUrl: 'http://melora.test/');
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
    });

    test('el freno y la pausa salen del cuerpo', () async {
      final AdminDownloadsQueueResult result = await fetch(
        (_) => _json(
          _body(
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
          (_) => _json(<String, Object>{'code': 'auth.permission_denied'}, 403),
        ),
        isA<AdminDownloadsQueueForbidden>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'code': 'unavailable'}, 503)),
        isA<AdminDownloadsQueueUnavailable>(),
      );
      expect(
        await fetch((_) => _json(<String, Object>{'nope': 1})),
        isA<AdminDownloadsQueueFailure>(),
      );
      expect(
        await fetch((_) => _json(<Object>[])),
        isA<AdminDownloadsQueueFailure>(),
      );
    });
  });

  group('Server download queue (móvil)', () {
    testWidgets('01: en marcha, con cifras, cuentas y ajustes reales', (
      WidgetTester tester,
    ) async {
      final _Adapter adapter = await _pump(tester, (_) => _json(_body()));

      expect(adapter.requests.first.uri.queryParameters['register'], 'false');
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
        (_) => _json(
          _body(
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
        (_) => _json(
          _body(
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
        (_) => _json(
          _body(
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

    testWidgets('los controles de «Queue settings» se pintan inertes', (
      WidgetTester tester,
    ) async {
      await _pump(tester, (_) => _json(_body(paused: true, maxParallel: 3)));

      final MeloraToggle toggle = tester.widget<MeloraToggle>(
        find.byType(MeloraToggle),
      );
      expect(toggle.value, isTrue, reason: 'refleja la pausa del servidor');
      expect(toggle.onChanged, isNull);
      expect(find.text('3'), findsOneWidget);

      await tester.tap(find.byType(MeloraToggle));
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
        (_) => _json(<String, Object>{'code': 'auth.permission_denied'}, 403),
      );

      expect(find.text(AppStrings.adminQueueForbidden), findsOneWidget);
      expect(find.text(AppStrings.adminUsersRetry), findsNothing);
    });

    testWidgets('503: error con «Try again», y reintentar relee', (
      WidgetTester tester,
    ) async {
      bool isBusy = true;
      final _Adapter adapter = await _pump(
        tester,
        (_) => isBusy
            ? _json(<String, Object>{'code': 'unavailable'}, 503)
            : _json(_body()),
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
      final _Adapter adapter = await _pump(tester, (_) => _json(_body()));
      expect(adapter.requests.length, 1);

      await tester.pump(adminQueuePollInterval);
      await tester.pumpAndSettle();

      expect(adapter.requests.length, 2);
    });

    testWidgets('las filas de cuenta muestran el chevron pero no navegan', (
      WidgetTester tester,
    ) async {
      final _Adapter adapter = await _pump(tester, (_) => _json(_body()));

      expect(find.text('›'), findsNWidgets(3));
      await tester.tap(find.text('Joel'));
      await tester.pumpAndSettle();

      expect(find.text(AppStrings.adminQueueTitle), findsOneWidget);
      expect(adapter.requests.length, 1);
    });

    testWidgets('con avatar_version pide la foto y la pinta', (
      WidgetTester tester,
    ) async {
      final _Adapter adapter = await _pump(
        tester,
        (RequestOptions options) => options.uri.path.endsWith('/avatar')
            ? ResponseBody.fromBytes(_tinyPng, 200)
            : _json(
                _body(
                  accounts: <Map<String, Object?>>[
                    _account(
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
      final _Adapter adapter = await _pump(
        tester,
        (_) => isBusy
            ? _json(<String, Object>{'code': 'unavailable'}, 503)
            : _json(_body()),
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
      final _Adapter adapter = await _pump(
        tester,
        (_) => isForbidden
            ? _json(<String, Object>{'code': 'auth.permission_denied'}, 403)
            : _json(_body()),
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

    testWidgets('al salir de la pantalla no quedan peticiones', (
      WidgetTester tester,
    ) async {
      final _Adapter adapter = await _pump(tester, (_) => _json(_body()));
      expect(adapter.requests.length, 1);

      await tester.pumpWidget(const MaterialApp(home: SizedBox()));
      await tester.pump(const Duration(seconds: 60));

      expect(adapter.requests.length, 1);
    });

    testWidgets('la entrada del perfil enseña el número real del mismo GET', (
      WidgetTester tester,
    ) async {
      final _Adapter adapter = await _pumpHome(
        tester,
        (_) => _json(_body(downloading: 2, queued: 4)),
      );

      expect(find.text(AppStrings.adminQueueSub(6)), findsOneWidget);
      expect(adapter.requests.single.uri.queryParameters['register'], 'false');
    });

    testWidgets('la entrada del perfil: vacía dice que no hay trabajos', (
      WidgetTester tester,
    ) async {
      await _pumpHome(
        tester,
        (_) => _json(_body(downloading: 0, queued: 0, accounts: [])),
      );
      expect(find.text(AppStrings.adminQueueIdle), findsOneWidget);
    });

    testWidgets('la entrada del perfil no inventa un número si falla', (
      WidgetTester tester,
    ) async {
      await _pumpHome(
        tester,
        (_) => _json(<String, Object>{'code': 'unavailable'}, 503),
      );
      expect(find.text(AppStrings.adminQueueEntryUnknown), findsOneWidget);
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
          sessionControllerProvider.overrideWith(_Session.new),
          sessionDioProvider.overrideWithValue(
            Dio()..httpClientAdapter = _Adapter((_) => pending.future),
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

      pending.complete(_json(_body()));
      await tester.pumpAndSettle();
      expect(find.text(AppStrings.adminQueueLoading), findsNothing);
    });
  });
}
