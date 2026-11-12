// M24c-4 C5d: tiempo real en la ficha de una cuenta (móvil 05 y panel D05).
// Los eventos pasan por `parseRealtimeEvent` real con la forma que emite el
// servidor (m24c-downloads.md §4.3).
library;

import 'dart:async';
import 'dart:convert';

import 'package:dio/dio.dart';
import 'package:flutter/material.dart';
import 'package:flutter/semantics.dart' show SemanticsNode;
import 'package:flutter/services.dart'
    show BasicMessageChannel, StandardMessageCodec;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/data/api/realtime_events.dart';
import 'package:melora_client/features/admin/admin_account_queue_screen.dart';
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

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

Map<String, Object?> _body(
  List<Map<String, Object?>> jobs, {
  String userId = 'u-marta',
  String generatedAt = '2026-11-11T10:00:00.123456+00:00',
  bool downloadNextAvailable = false,
}) => <String, Object?>{
  'download_next_available': downloadNextAvailable,
  'account': <String, Object?>{
    'user_id': userId,
    'display_name': 'Marta',
    'username': 'marta',
  },
  'jobs': jobs,
  'generated_at': generatedAt,
};

const String _later = '2026-11-11T10:00:05.000000+00:00';

/// Pasa por el parseo real: lo que llega al canal es el sobre JSON.
RealtimeEvent _parsed(String name, Map<String, Object?> data) =>
    parseRealtimeEvent(
      name,
      jsonEncode(<String, Object?>{'v': 1, 'type': name, 'data': data}),
    )!;

RealtimeEvent _changed(
  List<Map<String, Object?>> jobs, {
  String userId = 'u-marta',
  String generatedAt = _later,
}) => _parsed(
  'admin.downloads_account.changed',
  _body(jobs, userId: userId, generatedAt: generatedAt),
);

RealtimeEvent _progress(
  String jobId, {
  int attempt = 1,
  required int seq,
  required int done,
  int? total = 100,
}) => _parsed('admin.download.progress', <String, Object?>{
  'job_id': jobId,
  'attempt': attempt,
  'seq': seq,
  'bytes_done': done,
  'bytes_total': total,
  'phase': 'downloading',
});

Future<void> _emit(WidgetTester tester, RealtimeEvent event) async {
  QueueChannelController.controller.add(event);
  await tester.pump();
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 8; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

/// Abre la lista (marcador) y empuja encima la ficha de Marta.
Future<GoRouter> _open(
  WidgetTester tester,
  List<Map<String, Object?>> jobs, {
  bool downloadNextAvailable = false,
}) async {
  tester.view.physicalSize = const Size(412, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final QueueAdapter adapter = QueueAdapter(
    (RequestOptions o) =>
        queueJson(_body(jobs, downloadNextAvailable: downloadNextAvailable)),
  );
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
        builder: (_, _) => const Scaffold(body: Text('LISTA')),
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
  unawaited(router.push(Routes.adminAccountQueue('u-marta'), extra: 'Marta'));
  await _settle(tester);
  return router;
}

double _barFactor(WidgetTester tester) => tester
    .widget<FractionallySizedBox>(
      find.descendant(
        of: find.byKey(const ValueKey<String>('account-job-bar')),
        matching: find.byType(FractionallySizedBox),
      ),
    )
    .widthFactor!;

bool _isHighlighted(WidgetTester tester, String jobId) {
  final AnimatedContainer row = tester.widget<AnimatedContainer>(
    find.descendant(
      of: find.byKey(ValueKey<String>('account-job-$jobId')),
      matching: find.byType(AnimatedContainer),
    ),
  );
  final BoxDecoration decoration = row.decoration! as BoxDecoration;
  return (decoration.border! as Border).left.width == 3;
}

final List<Map<String, Object?>> _twoJobs = <Map<String, Object?>>[
  _job('j1', 'Thunderstruck'),
  _job('j2', 'Welcome to the Jungle', state: 'queued', done: 0, total: null),
];

void main() {
  testWidgets('un changed de la cuenta mueve y añade jobs, y los resalta', (
    WidgetTester tester,
  ) async {
    await _open(tester, _twoJobs);

    await _emit(
      tester,
      _changed(<Map<String, Object?>>[
        _job('j1', 'Thunderstruck', state: 'queued', done: 0, total: null),
        _job('j2', 'Welcome to the Jungle', done: 5),
        _job('j3', 'Back in Black', state: 'queued', done: 0, total: null),
      ]),
    );
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('5%'), findsOneWidget);
    expect(find.text('62%'), findsNothing);
    expect(find.text('Back in Black'), findsOneWidget);
    // Cambió de grupo (j1, j2) o apareció (j3): resaltados; con filete, no
    // solo color.
    expect(_isHighlighted(tester, 'j1'), isTrue);
    expect(_isHighlighted(tester, 'j2'), isTrue);
    expect(_isHighlighted(tester, 'j3'), isTrue);

    await tester.pump(const Duration(seconds: 2));
    await tester.pump(const Duration(milliseconds: 300));
    expect(_isHighlighted(tester, 'j3'), isFalse);
  });

  testWidgets('un changed de otra cuenta no cambia la ficha', (
    WidgetTester tester,
  ) async {
    await _open(tester, _twoJobs);

    await _emit(
      tester,
      _changed(<Map<String, Object?>>[_job('jx', 'Intruso')], userId: 'u-otra'),
    );
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('Intruso'), findsNothing);
    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(find.text('62%'), findsOneWidget);
  });

  testWidgets('un changed no más reciente que lo mostrado se descarta', (
    WidgetTester tester,
  ) async {
    await _open(tester, _twoJobs);

    await _emit(
      tester,
      _changed(<Map<String, Object?>>[
        _job('jx', 'Viejo'),
      ], generatedAt: '2026-11-11T09:00:00.000000+00:00'),
    );
    await tester.pump(const Duration(milliseconds: 50));

    expect(find.text('Viejo'), findsNothing);
    expect(find.text('Thunderstruck'), findsOneWidget);
  });

  testWidgets('el progreso se aplica por (attempt, seq) y no retrocede', (
    WidgetTester tester,
  ) async {
    await _open(tester, _twoJobs);

    await _emit(tester, _progress('j1', seq: 5, done: 80));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('80%'), findsOneWidget);

    // Mismo seq y seq menor: descartados.
    await _emit(tester, _progress('j1', seq: 5, done: 10));
    await _emit(tester, _progress('j1', seq: 4, done: 10));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('80%'), findsOneWidget);

    // Un attempt menor pierde aunque su seq sea mayor.
    await _emit(tester, _progress('j1', attempt: 0, seq: 99, done: 10));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('80%'), findsOneWidget);

    // Un attempt mayor gana con seq reiniciado.
    await _emit(tester, _progress('j1', attempt: 2, seq: 1, done: 30));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('30%'), findsOneWidget);
  });

  testWidgets('el progreso conserva download_next_available de la ficha', (
    WidgetTester tester,
  ) async {
    await _open(tester, _twoJobs, downloadNextAvailable: true);
    expect(find.text(AppStrings.adminAccountDownloadNext), findsOneWidget);
    expect(
      find.text(AppStrings.adminAccountDownloadNextNeedsMore),
      findsNothing,
    );

    await _emit(tester, _progress('j1', seq: 1, done: 80));
    await tester.pump(const Duration(milliseconds: 400));

    expect(find.text('80%'), findsOneWidget);
    expect(find.text(AppStrings.adminAccountDownloadNext), findsOneWidget);
    expect(
      find.text(AppStrings.adminAccountDownloadNextNeedsMore),
      findsNothing,
    );
  });

  testWidgets('un changed leído antes que el último progreso no hace '
      'retroceder la barra ni borra el total', (WidgetTester tester) async {
    await _open(tester, _twoJobs);

    await _emit(tester, _progress('j1', seq: 1, done: 70));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('70%'), findsOneWidget);

    await _emit(
      tester,
      _changed(<Map<String, Object?>>[
        _job('j1', 'Thunderstruck', done: 58, total: null),
        _job('j2', 'Welcome to the Jungle', state: 'queued', done: 0),
      ]),
    );
    await tester.pump(const Duration(milliseconds: 400));

    expect(find.text('70%'), findsOneWidget);
    expect(find.text('58%'), findsNothing);
    expect(
      find.byKey(const ValueKey<String>('account-job-bar-indeterminate')),
      findsNothing,
    );
  });

  testWidgets('el progreso no abre una región viva ni anuncia; la aparición '
      'de un job sí se anuncia una vez', (WidgetTester tester) async {
    final SemanticsHandle semantics = tester.ensureSemantics();
    final List<Object?> announcements = <Object?>[];
    tester.binding.defaultBinaryMessenger.setMockDecodedMessageHandler<Object?>(
      const BasicMessageChannel<Object?>(
        'flutter/accessibility',
        StandardMessageCodec(),
      ),
      (Object? message) async {
        announcements.add(message);
        return null;
      },
    );
    addTearDown(
      () => tester.binding.defaultBinaryMessenger
          .setMockDecodedMessageHandler<Object?>(
            const BasicMessageChannel<Object?>(
              'flutter/accessibility',
              StandardMessageCodec(),
            ),
            null,
          ),
    );
    await _open(tester, _twoJobs);
    announcements.clear();

    bool hasLiveRegion() {
      bool found = false;
      void visit(SemanticsNode node) {
        if (node.getSemanticsData().flagsCollection.isLiveRegion) {
          found = true;
        }
        node.visitChildren((SemanticsNode child) {
          visit(child);
          return true;
        });
      }

      // `rootPipelineOwner` no lleva el SemanticsOwner en este binding.
      // ignore: deprecated_member_use
      visit(tester.binding.pipelineOwner.semanticsOwner!.rootSemanticsNode!);
      return found;
    }

    await _emit(tester, _progress('j1', seq: 1, done: 80));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('80%'), findsOneWidget);
    expect(announcements, isEmpty);
    expect(hasLiveRegion(), isFalse);

    await _emit(
      tester,
      _changed(<Map<String, Object?>>[
        _job('j1', 'Thunderstruck', done: 80),
        _job('j2', 'Welcome to the Jungle', state: 'queued', done: 0),
        _job('j3', 'Back in Black', state: 'queued', done: 0),
      ]),
    );
    await tester.pump(const Duration(milliseconds: 50));
    expect(announcements, hasLength(1));
    expect(hasLiveRegion(), isFalse);

    // Con el resalte aún puesto, un progreso tampoco anuncia.
    await _emit(tester, _progress('j1', seq: 2, done: 90));
    expect(announcements, hasLength(1));
    expect(hasLiveRegion(), isFalse);

    // Vaciar la ficha no anuncia: de eso ya avisa el mensaje de vaciado. Más
    // reciente que el `changed` anterior, o se descartaría sin llegar al anuncio.
    await _emit(
      tester,
      _changed(
        <Map<String, Object?>>[],
        generatedAt: '2026-11-11T10:00:09.000000+00:00',
      ),
    );
    await tester.pump(const Duration(milliseconds: 50));
    expect(announcements, hasLength(1));
    await tester.pump(const Duration(seconds: 2));
    semantics.dispose();
  });

  testWidgets('el progreso de un job que la ficha no muestra descargando se '
      'ignora', (WidgetTester tester) async {
    await _open(tester, _twoJobs);

    await _emit(tester, _progress('j2', seq: 1, done: 50));
    await _emit(tester, _progress('desconocido', seq: 1, done: 50));
    await tester.pump(const Duration(milliseconds: 400));

    expect(find.text('50%'), findsNothing);
    expect(find.text('62%'), findsOneWidget);
  });

  testWidgets('la barra anima entre valores', (WidgetTester tester) async {
    await _open(tester, _twoJobs);
    expect(_barFactor(tester), closeTo(0.62, 0.001));

    await _emit(tester, _progress('j1', seq: 1, done: 100));
    await tester.pump(const Duration(milliseconds: 100));

    expect(_barFactor(tester), greaterThan(0.62));
    expect(_barFactor(tester), lessThan(1.0));
    await tester.pump(const Duration(milliseconds: 400));
    expect(_barFactor(tester), closeTo(1.0, 0.001));
  });

  testWidgets('con reduceMotion la barra salta sin animar', (
    WidgetTester tester,
  ) async {
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(reduceMotion: true);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await _open(tester, _twoJobs);

    await _emit(tester, _progress('j1', seq: 1, done: 100));
    await tester.pump(const Duration(milliseconds: 1));

    expect(_barFactor(tester), closeTo(1.0, 0.001));
  });

  testWidgets('un changed con jobs vacíos vuelve a la lista', (
    WidgetTester tester,
  ) async {
    final GoRouter router = await _open(tester, _twoJobs);

    await _emit(tester, _changed(<Map<String, Object?>>[]));
    await _settle(tester);

    expect(find.text('LISTA'), findsOneWidget);
    expect(
      router.routerDelegate.currentConfiguration.last.matchedLocation,
      Routes.adminSection('queue'),
    );
  });

  testWidgets('en el panel de escritorio, un changed vacío lo cierra', (
    WidgetTester tester,
  ) async {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        sessionControllerProvider.overrideWith(QueueSession.new),
        realtimeChannelControllerProvider.overrideWith(
          QueueChannelController.new,
        ),
        sessionDioProvider.overrideWithValue(
          Dio()
            ..httpClientAdapter = QueueAdapter(
              (RequestOptions o) => queueJson(_body(_twoJobs)),
            ),
        ),
      ],
    );
    addTearDown(container.dispose);
    int closed = 0;
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: Scaffold(
            body: SingleChildScrollView(
              child: AdminAccountQueueScreen(
                accountId: 'u-marta',
                initialName: 'Marta',
                onClose: () => closed++,
              ),
            ),
          ),
        ),
      ),
    );
    await _settle(tester);
    expect(find.text('62%'), findsOneWidget);

    await _emit(tester, _progress('j1', seq: 1, done: 90));
    await tester.pump(const Duration(milliseconds: 400));
    expect(find.text('90%'), findsOneWidget);

    await _emit(tester, _changed(<Map<String, Object?>>[]));
    await _settle(tester);

    expect(closed, 1);
  });

  group('ficha de escritorio con sesión y salida', () {
    Future<({ProviderContainer container, List<int> closed})> pumpPanel(
      WidgetTester tester,
      FutureOr<ResponseBody> Function(RequestOptions) handler,
    ) async {
      QueueChannelController.controller =
          StreamController<RealtimeEvent>.broadcast();
      final ProviderContainer container = ProviderContainer(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          sessionControllerProvider.overrideWith(QueueSession.new),
          realtimeChannelControllerProvider.overrideWith(
            QueueChannelController.new,
          ),
          sessionDioProvider.overrideWithValue(
            Dio()..httpClientAdapter = QueueAdapter(handler),
          ),
        ],
      );
      addTearDown(container.dispose);
      final List<int> closed = <int>[];
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: Scaffold(
              body: SingleChildScrollView(
                child: AdminAccountQueueScreen(
                  accountId: 'u-marta',
                  initialName: 'Marta',
                  onClose: () => closed.add(1),
                ),
              ),
            ),
          ),
        ),
      );
      await _settle(tester);
      return (container: container, closed: closed);
    }

    testWidgets('tras cambiar de sesión, un changed posterior no se pinta', (
      WidgetTester tester,
    ) async {
      bool failing = false;
      final result = await pumpPanel(
        tester,
        (RequestOptions o) => failing
            ? queueJson(<String, Object?>{}, 500)
            : queueJson(_body(_twoJobs)),
      );
      expect(find.text('Thunderstruck'), findsOneWidget);

      failing = true;
      final SessionState current = result.container.read(
        sessionControllerProvider,
      );
      (result.container.read(sessionControllerProvider.notifier)
              as QueueSession)
          .replaceState(
            current.copyWith(user: current.user!.copyWith(id: 'u-otra')),
          );
      await _settle(tester);
      expect(find.text('Thunderstruck'), findsNothing);

      await _emit(
        tester,
        _changed(<Map<String, Object?>>[_job('j9', 'Nueva')]),
      );
      await _settle(tester);

      expect(find.text('Nueva'), findsNothing);
      expect(find.text('Thunderstruck'), findsNothing);
    });

    testWidgets('un GET vacío y un changed vacío juntos salen una sola vez', (
      WidgetTester tester,
    ) async {
      bool isEmpty = false;
      final result = await pumpPanel(
        tester,
        (RequestOptions o) =>
            queueJson(_body(isEmpty ? <Map<String, Object?>>[] : _twoJobs)),
      );
      int notices = 0;
      result.container.listen(toastControllerProvider, (_, next) {
        if (next.message != null) {
          notices++;
        }
      });

      isEmpty = true;
      result.container.invalidate(adminAccountQueueProvider('u-marta'));
      QueueChannelController.controller.add(_changed(<Map<String, Object?>>[]));
      await _settle(tester);

      expect(result.closed, hasLength(1));
      expect(notices, 1);
    });
  });
}
