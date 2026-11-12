// M24c-7 C7c: controlador de «Download next» / «Remove priority» y su cableado
// en la ficha de una cuenta. Los cuerpos tienen la forma que emite el servidor
// y pasan por `AdminAccountQueue.fromJson`.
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
import 'package:melora_client/data/api/admin_downloads_queue_repository.dart';
import 'package:melora_client/data/api/auth_repository.dart'
    show sessionDioProvider;
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_account_queue_screen.dart';
import 'package:melora_client/state/admin_downloads_queue.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/admin_queue_fixtures.dart';

Map<String, Object?> _jobJson(
  String id, {
  String state = 'queued',
  bool prioritised = false,
}) => <String, Object?>{
  'job_id': id,
  'track_id': 't-$id',
  'title': 'Title $id',
  'artist': 'Artist $id',
  'artwork': null,
  'state': state,
  'progress': <String, Object?>{'bytes_done': 10, 'bytes_total': 100},
  'prioritised': prioritised,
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
      'download_next_available': true,
    };

/// Repositorio de mentira: cada llamada espera a su `Completer`.
class _FakeRepository extends AdminDownloadsQueueRepository {
  _FakeRepository() : super(Dio());

  final List<String> calls = <String>[];
  Completer<AdminJobPriorityResult> reply = Completer<AdminJobPriorityResult>();

  @override
  Future<AdminJobPriorityResult> setJobPriority({
    required String baseUrl,
    required String jobId,
  }) {
    calls.add('set $jobId');
    return reply.future;
  }

  @override
  Future<AdminJobPriorityResult> clearJobPriority({
    required String baseUrl,
    required String jobId,
  }) {
    calls.add('clear $jobId');
    return reply.future;
  }
}

class _Unit {
  _Unit(this.container, this.repository, this.accountReads);

  final ProviderContainer container;
  final _FakeRepository repository;
  final List<String> accountReads;

  AdminJobPriorityController get controller =>
      container.read(adminJobPriorityControllerProvider.notifier);
  AdminJobPriorityState get state =>
      container.read(adminJobPriorityControllerProvider);
  QueueSession get session =>
      container.read(sessionControllerProvider.notifier) as QueueSession;
}

_Unit _unit() {
  final _FakeRepository repository = _FakeRepository();
  final List<String> accountReads = <String>[];
  final ProviderContainer container = ProviderContainer(
    overrides: [
      sessionControllerProvider.overrideWith(QueueSession.new),
      adminDownloadsQueueRepositoryProvider.overrideWithValue(repository),
      adminAccountQueueProvider.overrideWith((Ref ref, String accountId) {
        accountReads.add(accountId);
        return const AdminAccountReading(
          serverUrl: 'http://melora.test',
          userId: 'u-joel',
          result: AdminAccountQueueFailure(),
        );
      }),
    ],
  );
  addTearDown(container.dispose);
  // Mantiene vivos los autoDispose y cuenta la primera lectura de la ficha.
  container
    ..listen(adminJobPriorityControllerProvider, (_, _) {})
    ..listen(adminAccountQueueProvider('u-marta'), (_, _) {});
  return _Unit(container, repository, accountReads);
}

void main() {
  group('AdminJobPriorityController', () {
    test('is busy at once and a second tap sends no second request', () async {
      final _Unit unit = _unit();
      final Future<void> first = unit.controller.setPriority('j1');
      expect(unit.state.busyJobIds, <String>{'j1'});
      await unit.controller.setPriority('j1');
      await unit.controller.clearPriority('j1');
      expect(unit.repository.calls, <String>['set j1']);
      unit.repository.reply.complete(
        const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
      );
      await first;
      expect(unit.state.busyJobIds, isEmpty);
    });

    test('another job is not blocked by a busy one', () async {
      final _Unit unit = _unit();
      unawaited(unit.controller.setPriority('j1'));
      unawaited(unit.controller.clearPriority('j2'));
      expect(unit.repository.calls, <String>['set j1', 'clear j2']);
      expect(unit.state.busyJobIds, <String>{'j1', 'j2'});
      unit.repository.reply.complete(
        const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
      );
      await Future<void>.delayed(Duration.zero);
    });

    test(
      'Applied clears busy, sets no error and rereads the account',
      () async {
        final _Unit unit = _unit();
        final int before = unit.accountReads.length;
        final Future<void> done = unit.controller.setPriority('j1');
        unit.repository.reply.complete(
          const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
        );
        await done;
        expect(unit.state.busyJobIds, isEmpty);
        expect(unit.state.errors, isEmpty);
        await Future<void>.delayed(Duration.zero);
        expect(unit.accountReads.length, before + 1);
      },
    );

    test('Applied keeps the confirmed priority until the shown queue has it', () async {
      final _Unit unit = _unit();
      final Future<void> done = unit.controller.setPriority('j1');
      unit.repository.reply.complete(
        const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
      );
      await done;
      expect(unit.state.confirmed, <String, bool>{'j1': true});
      // Una cola antigua (sin prioridad) no la suelta.
      unit.controller.settle(<String, bool>{'j1': false});
      expect(unit.state.confirmed, <String, bool>{'j1': true});
      // La cola mostrada ya la lleva: se suelta.
      unit.controller.settle(<String, bool>{'j1': true});
      expect(unit.state.confirmed, isEmpty);
    });

    test('a confirmed priority is dropped when the job disappears', () async {
      final _Unit unit = _unit();
      final Future<void> done = unit.controller.setPriority('j1');
      unit.repository.reply.complete(
        const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
      );
      await done;
      unit.controller.settle(<String, bool>{'j2': false});
      expect(unit.state.confirmed, isEmpty);
    });

    test('a new attempt drops the previous confirmation', () async {
      final _Unit unit = _unit();
      final Future<void> first = unit.controller.setPriority('j1');
      unit.repository.reply.complete(
        const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
      );
      await first;
      unit.repository.reply = Completer<AdminJobPriorityResult>();
      final Future<void> second = unit.controller.clearPriority('j1');
      expect(unit.state.confirmed, isEmpty);
      unit.repository.reply.complete(const AdminJobPriorityFailure());
      await second;
      expect(unit.state.confirmed, isEmpty);
    });

    final Map<String, (AdminJobPriorityResult, AdminJobPriorityError, bool)>
    failures = <String, (AdminJobPriorityResult, AdminJobPriorityError, bool)>{
      'NotQueued': (
        const AdminJobPriorityNotQueued(),
        AdminJobPriorityError.alreadyStarted,
        true,
      ),
      'NotFound': (
        const AdminJobPriorityNotFound(),
        AdminJobPriorityError.gone,
        true,
      ),
      'Forbidden': (
        const AdminJobPriorityForbidden(),
        AdminJobPriorityError.forbidden,
        true,
      ),
      'Unavailable': (
        const AdminJobPriorityUnavailable(),
        AdminJobPriorityError.failed,
        false,
      ),
      'Failure': (
        const AdminJobPriorityFailure(),
        AdminJobPriorityError.failed,
        false,
      ),
    };
    for (final MapEntry<
          String,
          (AdminJobPriorityResult, AdminJobPriorityError, bool)
        >
        entry
        in failures.entries) {
      test('${entry.key} leaves a persistent error on that row', () async {
        final _Unit unit = _unit();
        final int before = unit.accountReads.length;
        final Future<void> done = unit.controller.clearPriority('j1');
        unit.repository.reply.complete(entry.value.$1);
        await done;
        expect(unit.state.busyJobIds, isEmpty);
        expect(unit.state.errors, <String, AdminJobPriorityError>{
          'j1': entry.value.$2,
        });
        await Future<void>.delayed(Duration.zero);
        expect(unit.accountReads.length, entry.value.$3 ? before + 1 : before);
      });
    }

    test('a new attempt clears that row error at once', () async {
      final _Unit unit = _unit();
      final Future<void> first = unit.controller.setPriority('j1');
      unit.repository.reply.complete(const AdminJobPriorityFailure());
      await first;
      expect(unit.state.errors, isNotEmpty);
      unit.repository.reply = Completer<AdminJobPriorityResult>();
      final Future<void> retry = unit.controller.setPriority('j1');
      expect(unit.state.errors, isEmpty);
      expect(unit.state.busyJobIds, <String>{'j1'});
      unit.repository.reply.complete(
        const AdminJobPriorityApplied(jobId: 'j1', prioritised: true),
      );
      await retry;
      expect(unit.state.errors, isEmpty);
    });

    test('a result for another session is dropped', () async {
      final _Unit unit = _unit();
      final int before = unit.accountReads.length;
      final Future<void> done = unit.controller.setPriority('j1');
      final SessionState current = unit.session.state;
      unit.session.replaceState(
        current.copyWith(
          user: User(
            id: 'u-other',
            username: 'other',
            displayName: 'Other',
            email: 'o@melora.test',
            role: Role.owner,
            permissions: current.permissions,
            avatarArtworkId: null,
            memberSince: DateTime.utc(2026),
            trackCount: 0,
          ),
        ),
      );
      unit.repository.reply.complete(const AdminJobPriorityFailure());
      await done;
      expect(unit.state.errors, isEmpty);
      expect(unit.state.busyJobIds, isEmpty);
      expect(unit.accountReads.length, before);
    });
  });

  group('account screen wiring', () {
    testWidgets('Download next shows Next after the reread', (
      WidgetTester tester,
    ) async {
      tester.view.physicalSize = const Size(412, 2000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      bool prioritised = false;
      final Completer<void> release = Completer<void>();
      final QueueAdapter adapter = QueueAdapter((RequestOptions o) async {
        if (o.method == 'PUT') {
          await release.future;
          prioritised = true;
          return queueJson(<String, Object?>{
            'job_id': 'j2',
            'prioritised': true,
          });
        }
        return queueJson(
          _body(<Map<String, Object?>>[
            _jobJson('j1', state: 'downloading'),
            _jobJson('j2', prioritised: prioritised),
          ]),
        );
      });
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
      final GoRouter router = GoRouter(
        initialLocation: Routes.adminAccountQueue('u-marta'),
        routes: <RouteBase>[
          GoRoute(
            path: Routes.adminAccountQueuePattern,
            builder: (_, GoRouterState state) => AdminAccountQueueScreen(
              accountId: state.pathParameters['userId']!,
              initialName: 'Marta',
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
      Future<void> settle() async {
        for (int i = 0; i < 8; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
      }

      await settle();
      expect(find.text('Title j2'), findsOneWidget);
      expect(find.text(AppStrings.adminAccountRemovePriority), findsNothing);

      await tester.tap(find.text(AppStrings.adminAccountDownloadNext));
      await tester.pump();
      expect(
        container.read(adminJobPriorityControllerProvider).busyJobIds,
        <String>{'j2'},
      );
      release.complete();
      await settle();
      expect(
        container.read(adminJobPriorityControllerProvider).busyJobIds,
        isEmpty,
      );
      expect(find.text(AppStrings.adminAccountNextTag), findsOneWidget);
      expect(find.text(AppStrings.adminAccountRemovePriority), findsOneWidget);
      expect(
        adapter.requests.where((RequestOptions r) => r.method == 'PUT'),
        hasLength(1),
      );
    });

    testWidgets('the row shows Next before the reread lands and never masks '
        'a later server change', (WidgetTester tester) async {
      tester.view.physicalSize = const Size(412, 2000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      bool prioritised = false;
      Completer<void>? readGate;
      final QueueAdapter adapter = QueueAdapter((RequestOptions o) async {
        if (o.method == 'PUT') {
          prioritised = true;
          readGate = Completer<void>();
          return queueJson(<String, Object?>{
            'job_id': 'j2',
            'prioritised': true,
          });
        }
        final Completer<void>? gate = readGate;
        if (gate != null) {
          await gate.future;
        }
        return queueJson(
          _body(<Map<String, Object?>>[
            _jobJson('j1', state: 'downloading'),
            _jobJson('j2', prioritised: prioritised),
          ]),
        );
      });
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
      final GoRouter router = GoRouter(
        initialLocation: Routes.adminAccountQueue('u-marta'),
        routes: <RouteBase>[
          GoRoute(
            path: Routes.adminAccountQueuePattern,
            builder: (_, GoRouterState state) => AdminAccountQueueScreen(
              accountId: state.pathParameters['userId']!,
              initialName: 'Marta',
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
      Future<void> settle() async {
        for (int i = 0; i < 8; i++) {
          await tester.pump(const Duration(milliseconds: 50));
        }
      }

      await settle();
      await tester.tap(find.text(AppStrings.adminAccountDownloadNext));
      await settle();
      // La relectura sigue pendiente: la fila ya enseña lo confirmado.
      expect(readGate!.isCompleted, isFalse);
      expect(
        container.read(adminJobPriorityControllerProvider).busyJobIds,
        isEmpty,
      );
      expect(find.text(AppStrings.adminAccountNextTag), findsOneWidget);
      expect(find.text(AppStrings.adminAccountRemovePriority), findsOneWidget);
      expect(find.text(AppStrings.adminAccountDownloadNext), findsNothing);

      // Llega la relectura: se suelta lo confirmado y sigue «Next».
      readGate!.complete();
      await settle();
      expect(
        container.read(adminJobPriorityControllerProvider).confirmed,
        isEmpty,
      );
      expect(find.text(AppStrings.adminAccountNextTag), findsOneWidget);

      // Otro admin la quita: el cambio posterior del servidor se ve.
      prioritised = false;
      container.invalidate(adminAccountQueueProvider('u-marta'));
      await settle();
      expect(find.text(AppStrings.adminAccountNextTag), findsNothing);
      expect(find.text(AppStrings.adminAccountDownloadNext), findsOneWidget);
    });

    testWidgets('409 shows the persistent row error', (
      WidgetTester tester,
    ) async {
      tester.view.physicalSize = const Size(412, 2000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final QueueAdapter adapter = QueueAdapter((RequestOptions o) {
        if (o.method == 'PUT') {
          return queueJson(<String, Object?>{
            'code': 'downloads.job_not_queued',
          }, 409);
        }
        return queueJson(_body(<Map<String, Object?>>[_jobJson('j2')]));
      });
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
      final GoRouter router = GoRouter(
        initialLocation: Routes.adminAccountQueue('u-marta'),
        routes: <RouteBase>[
          GoRoute(
            path: Routes.adminAccountQueuePattern,
            builder: (_, GoRouterState state) => AdminAccountQueueScreen(
              accountId: state.pathParameters['userId']!,
              initialName: 'Marta',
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
      for (int i = 0; i < 8; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      await tester.tap(find.text(AppStrings.adminAccountDownloadNext));
      for (int i = 0; i < 8; i++) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      expect(
        find.text(AppStrings.adminAccountPriorityAlreadyStarted),
        findsOneWidget,
      );
    });
  });
}
