// M24c-4 C5b: ficha móvil de una cuenta en la cola de admin (marco 05). Los
// cuerpos tienen la forma que emite el servidor (m24c-downloads.md §4.2) y
// pasan por `fromJson` real.
library;

import 'dart:async';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/features/admin/admin_account_queue_screen.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart'
    show RoundBackButton;
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

const String _accountPath = '/api/v1/admin/downloads/queue/accounts/u-marta';

Map<String, Object?> _job(
  String id,
  String title, {
  String state = 'downloading',
  int done = 62,
  int? total = 100,
}) => <String, Object?>{
  'job_id': id,
  'track_id': 't-$id',
  'title': title,
  'artist': 'Artist of $title',
  'artwork': null,
  'state': state,
  'progress': <String, Object?>{'bytes_done': done, 'bytes_total': total},
  'prioritised': false,
};

Map<String, Object?> _body(List<Map<String, Object?>> jobs) =>
    <String, Object?>{
      'account': <String, Object?>{
        'user_id': 'u-marta',
        'display_name': 'Marta',
        'username': 'marta',
      },
      'jobs': jobs,
      'generated_at': '2026-11-11T10:00:00.123456+00:00',
    };

final List<Map<String, Object?>> _twoJobs = <Map<String, Object?>>[
  _job('j1', 'Thunderstruck'),
  _job('j2', 'Welcome to the Jungle', state: 'queued', done: 0, total: null),
];

class _Harness {
  _Harness(this.tester, this.adapter, this.container, this.router);

  final WidgetTester tester;
  final QueueAdapter adapter;
  final ProviderContainer container;
  final GoRouter router;

  /// La ruta de arriba de la pila (el `uri` del router no sigue a `push`).
  String get location =>
      router.routerDelegate.currentConfiguration.last.matchedLocation;

  int get accountRequests => adapter.requests
      .where((RequestOptions r) => r.uri.path == _accountPath)
      .length;
}

Future<void> _settle(WidgetTester tester) async {
  // Sin `pumpAndSettle`: una barra indeterminada no termina nunca de animar.
  // 400 ms: más que una transición de ruta (300 ms).
  for (int i = 0; i < 8; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

/// Abre la lista (marcador) y empuja encima la ficha de Marta, como la fila.
Future<_Harness> _open(
  WidgetTester tester,
  QueueHandler handler, {
  bool useRealList = false,
}) async {
  tester.view.physicalSize = const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter(handler);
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
  final GoRouter router = GoRouter(
    initialLocation: Routes.adminSection('queue'),
    routes: <RouteBase>[
      GoRoute(
        path: Routes.adminSection('queue'),
        builder: (_, _) => useRealList
            ? const AdminScreen(section: 'queue')
            : const Scaffold(body: Text('LISTA')),
      ),
      GoRoute(
        path: Routes.adminAccountQueuePattern,
        builder: (_, GoRouterState state) => AdminAccountQueueScreen(
          accountId: state.pathParameters['userId']!,
          initialName: state.extra as String?,
        ),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    UncontrolledProviderScope(
      container: container,
      child: MaterialApp.router(
        theme: MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  await _settle(tester);
  if (!useRealList) {
    unawaited(router.push(Routes.adminAccountQueue('u-marta'), extra: 'Marta'));
    await _settle(tester);
  }
  return _Harness(tester, adapter, container, router);
}

QueueHandler _accountReturns(Map<String, Object?> body, [int status = 200]) =>
    (RequestOptions o) => queueJson(body, status);

void main() {
  testWidgets('pinta cabecera, grupos, barra con porcentaje y cola', (
    WidgetTester tester,
  ) async {
    await _open(tester, _accountReturns(_body(_twoJobs)));

    expect(find.text('Marta'), findsOneWidget);
    expect(find.text(AppStrings.adminAccountQueueLead), findsOneWidget);
    expect(find.text('DOWNLOADING'), findsOneWidget);
    expect(find.text('QUEUED'), findsOneWidget);
    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(find.text('Artist of Thunderstruck'), findsOneWidget);
    expect(find.text('62%'), findsOneWidget);
    expect(
      find.byKey(const ValueKey<String>('account-job-bar')),
      findsOneWidget,
    );
    expect(find.text('Welcome to the Jungle'), findsOneWidget);
    // En cola: ni barra ni porcentaje; «Download next» sale (desactivado, sin
    // `download_next_available`) y ninguna fila lleva «Next».
    expect(find.text(AppStrings.adminAccountDownloadNext), findsOneWidget);
    expect(find.text(AppStrings.adminAccountNextTag), findsNothing);
  });

  testWidgets('sin tamaño conocido la barra es indeterminada, no un 0 %', (
    WidgetTester tester,
  ) async {
    await _open(
      tester,
      _accountReturns(
        _body(<Map<String, Object?>>[
          _job('j1', 'Thunderstruck', done: 0, total: null),
        ]),
      ),
    );

    expect(
      find.byKey(const ValueKey<String>('account-job-bar-indeterminate')),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey<String>('account-job-bar')), findsNothing);
    expect(find.text('0%'), findsNothing);
  });

  testWidgets('mientras carga hay espera propia, no error ni lista', (
    WidgetTester tester,
  ) async {
    await _open(tester, (_) async {
      await Future<void>.delayed(const Duration(seconds: 5));
      return queueJson(_body(_twoJobs));
    });

    expect(find.text(AppStrings.adminAccountQueueLoading), findsOneWidget);
    expect(
      find.byKey(const ValueKey<String>('account-queue-error')),
      findsNothing,
    );
    // El título ya es el de la fila, sin esperar a la lectura.
    expect(find.text('Marta'), findsOneWidget);
    await tester.pump(const Duration(seconds: 6));
  });

  testWidgets('un error deja marca persistente con reintento y NO vuelve a la '
      'lista', (WidgetTester tester) async {
    final _Harness h = await _open(
      tester,
      _accountReturns(<String, Object?>{'code': 'unavailable'}, 503),
    );

    expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);
    expect(find.text(AppStrings.adminUsersRetry), findsOneWidget);
    expect(h.location, Routes.adminAccountQueue('u-marta'));
    expect(find.text('Marta'), findsOneWidget);
  });

  testWidgets('un fallo de red tampoco vuelve a la lista', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _open(tester, (_) => throw StateError('sin red'));

    expect(find.text(AppStrings.adminAccountQueueLoadFailed), findsOneWidget);
    expect(h.location, Routes.adminAccountQueue('u-marta'));
  });

  testWidgets('reintentar tras un error carga la ficha', (
    WidgetTester tester,
  ) async {
    bool fails = true;
    await _open(
      tester,
      (_) => fails
          ? queueJson(<String, Object?>{'code': 'unavailable'}, 503)
          : queueJson(_body(_twoJobs)),
    );
    fails = false;

    await tester.tap(find.text(AppStrings.adminUsersRetry));
    await _settle(tester);

    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(find.text(AppStrings.adminQueueUnavailable), findsNothing);
  });

  testWidgets(
    'una relectura que falla mantiene las filas con el aviso encima',
    (WidgetTester tester) async {
      bool fails = false;
      final _Harness h = await _open(
        tester,
        (_) => fails
            ? queueJson(<String, Object?>{'code': 'unavailable'}, 503)
            : queueJson(_body(_twoJobs)),
      );
      fails = true;

      await tester.pump(const Duration(seconds: 30));
      await _settle(tester);

      expect(h.accountRequests, 2);
      expect(find.text(AppStrings.adminQueueUnavailable), findsOneWidget);
      expect(find.text('Thunderstruck'), findsOneWidget);
      expect(h.location, Routes.adminAccountQueue('u-marta'));
    },
  );

  testWidgets('404 dice que la cuenta no existe y ofrece volver', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _open(
      tester,
      _accountReturns(<String, Object?>{'code': 'users.not_found'}, 404),
    );

    expect(find.text(AppStrings.adminAccountQueueNotFound), findsOneWidget);
    expect(h.location, Routes.adminAccountQueue('u-marta'));

    await tester.tap(find.text(AppStrings.adminAccountQueueBack));
    await _settle(tester);
    expect(h.location, Routes.adminSection('queue'));
  });

  testWidgets('403 dice que ya no hay acceso y no ofrece reintentar', (
    WidgetTester tester,
  ) async {
    await _open(
      tester,
      _accountReturns(<String, Object?>{'code': 'auth.permission_denied'}, 403),
    );

    expect(find.text(AppStrings.adminQueueForbidden), findsOneWidget);
    expect(find.text(AppStrings.adminUsersRetry), findsNothing);
  });

  testWidgets('una ficha cargada y vacía vuelve a la lista con aviso', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _open(
      tester,
      _accountReturns(_body(<Map<String, Object?>>[])),
    );

    expect(h.location, Routes.adminSection('queue'));
    expect(find.byType(AdminAccountQueueScreen), findsNothing);
    expect(
      h.container.read(toastControllerProvider).message,
      AppStrings.adminAccountQueueEmptied('Marta'),
    );
  });

  testWidgets('relee cada 30 s mientras está abierta', (
    WidgetTester tester,
  ) async {
    final _Harness h = await _open(tester, _accountReturns(_body(_twoJobs)));
    expect(h.accountRequests, 1);

    await tester.pump(const Duration(seconds: 29));
    expect(h.accountRequests, 1);
    await tester.pump(const Duration(seconds: 1));
    await _settle(tester);
    expect(h.accountRequests, 2);
    expect(
      h.adapter.requests.last.uri.queryParameters['register'],
      anyOf(isNull, 'true'),
    );

    // Al cerrarla el sondeo para.
    await tester.tap(find.byType(RoundBackButton));
    await tester.pumpAndSettle();
    expect(find.byType(AdminAccountQueueScreen), findsNothing);
    await tester.pump(const Duration(seconds: 60));
    expect(h.accountRequests, 2);
  });

  testWidgets('tocar la fila de una cuenta en la lista abre su ficha', (
    WidgetTester tester,
  ) async {
    await _open(tester, (RequestOptions o) {
      if (o.uri.path == _accountPath) {
        return queueJson(_body(_twoJobs));
      }
      return queueJson(queueBody());
    }, useRealList: true);
    expect(find.text('Marta'), findsOneWidget);

    await tester.tap(find.text('Marta'));
    await _settle(tester);

    expect(find.text(AppStrings.adminAccountQueueLead), findsOneWidget);
    expect(find.text('Thunderstruck'), findsOneWidget);
  });
}
