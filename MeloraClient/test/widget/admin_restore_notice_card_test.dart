// Tarjeta del aviso de frescura no probada en el bloque de copias: texto con y
// sin fecha, botón solo para el Owner, descarte que solo quita la tarjeta con
// el 204 y marca persistente en cada fallo. Los cuerpos pasan por `fromJson`.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/backup_status_repository.dart';
import 'package:melora_client/data/api/lastfm_cache_repository.dart';
import 'package:melora_client/data/api/restore_notice_dismiss_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/backup_status_providers.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

class _AdminSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
    },
  );
}

class _OwnerSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
      Permission.serverRestoreNoticeDismiss,
    },
  );
}

class _FakeBackup implements BackupStatusRepository {
  _FakeBackup(this.notice);

  Object? notice;
  int calls = 0;

  @override
  Future<BackupStatusResult> fetchStatus({required String baseUrl}) async {
    calls++;
    return BackupStatusApplied(
      BackupStatus.fromJson(<String, dynamic>{
        'state': 'ok',
        'last_backup_at': DateTime.now()
            .subtract(const Duration(hours: 2))
            .toUtc()
            .toIso8601String(),
        'attempt_started_at': null,
        'retained_count': 3,
        'retention_limit': 7,
        'not_counted': <Map<String, dynamic>>[],
        'not_counted_total': 0,
        'lastfm_purge_pending': false,
        'restore_notice': ?notice,
      })!,
    );
  }
}

class _FakeDismiss implements RestoreNoticeDismissRepository {
  _FakeDismiss(this.backup);

  final _FakeBackup backup;
  RestoreNoticeDismissResult result = const RestoreNoticeDismissed();
  Completer<RestoreNoticeDismissResult>? gate;

  /// Lo que el servidor anuncia tras un 204; por defecto, nada.
  Map<String, dynamic> noticeAfterDismiss = <String, dynamic>{'state': 'none'};
  int calls = 0;

  @override
  Future<RestoreNoticeDismissResult> dismiss({required String baseUrl}) async {
    calls++;
    final RestoreNoticeDismissResult answer =
        await (gate?.future ??
            Future<RestoreNoticeDismissResult>.value(result));
    if (answer is RestoreNoticeDismissed) {
      backup.notice = noticeAfterDismiss;
    }
    return answer;
  }
}

class _FakeStorage implements ServerStorageRepository {
  @override
  Future<ServerStorageReading?> fetchStorage({required String baseUrl}) async =>
      parseServerStorage(<String, dynamic>{
        'free_bytes': 820000000000,
        'total_bytes': 2000000000000,
      });
}

class _FakeCache implements LastfmCacheRepository {
  @override
  Future<LastfmCacheResult> fetchUsage({required String baseUrl}) async =>
      const LastfmCacheNotConfigured();
}

class _FakeStats implements ServerStatsRepository {
  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async =>
      ServerStatsApplied(
        ServerStats.fromJson(<String, dynamic>{
          'server_version': '0.24.0',
          'track_count': 10,
          'album_count': 2,
          'disk': null,
        })!,
      );
}

final String _backupMarkIso = DateTime(
  2026,
  11,
  4,
  12,
).toUtc().toIso8601String();

Map<String, dynamic> _raised({bool withMark = true}) => <String, dynamic>{
  'state': 'raised',
  'raised_at': DateTime(2026, 11, 20, 9).toUtc().toIso8601String(),
  'backup_mark': withMark ? _backupMarkIso : null,
};

/// Un aviso distinto de `_raised()`: otro instante y sin marca de copia.
Map<String, dynamic> _otherRaised() => <String, dynamic>{
  ..._raised(withMark: false),
  'raised_at': DateTime(2026, 11, 22, 9).toUtc().toIso8601String(),
};

Future<(_FakeBackup, _FakeDismiss)> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required Object? notice,
  bool isOwner = true,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 3000)
      : const Size(1500, 2400);
  addTearDown(tester.view.reset);
  final _FakeBackup backup = _FakeBackup(notice);
  final _FakeDismiss dismiss = _FakeDismiss(backup);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(
      isOwner ? _OwnerSession.new : _AdminSession.new,
    ),
    restoreNoticeDismissRepositoryProvider.overrideWithValue(dismiss),
    serverStorageRepositoryProvider.overrideWithValue(_FakeStorage()),
    lastfmCacheRepositoryProvider.overrideWithValue(_FakeCache()),
    serverStatsRepositoryProvider.overrideWithValue(_FakeStats()),
    backupStatusRepositoryProvider.overrideWithValue(backup),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: const AdminScreen(section: 'storage'),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
  return (backup, dismiss);
}

final String _withDateText = AppStrings.restoreNoticeText(
  DateTime.parse(_backupMarkIso),
);
final String _withoutDateText = AppStrings.restoreNoticeText(null);

void main() {
  setUp(() {
    FakeSignedInSession.userId = 'user-a';
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Aviso de restauración (${shell.name})', () {
      testWidgets(
        'Raised con fecha: texto con la fecha local y aviso con icono',
        (tester) async {
          await _pump(tester, shell: shell, notice: _raised());

          expect(find.text(_withDateText), findsOne);
          expect(_withDateText, contains('Nov 4, 2026'));
          expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
        },
      );

      testWidgets('Raised sin fecha: dice «the restored backup»', (
        tester,
      ) async {
        await _pump(tester, shell: shell, notice: _raised(withMark: false));

        expect(find.text(_withoutDateText), findsOne);
        expect(_withoutDateText, contains('after the restored backup'));
      });

      testWidgets('Admin ve el aviso sin botón', (tester) async {
        await _pump(tester, shell: shell, notice: _raised(), isOwner: false);

        expect(find.text(_withDateText), findsOne);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsNothing);
      });

      testWidgets('Owner ve el botón', (tester) async {
        await _pump(tester, shell: shell, notice: _raised());

        expect(find.text(AppStrings.restoreNoticeDismiss), findsOne);
      });

      testWidgets(
        'descartar: espera visible al instante, la tarjeta solo sale con el 204',
        (tester) async {
          final (_FakeBackup backup, _FakeDismiss dismiss) = await _pump(
            tester,
            shell: shell,
            notice: _raised(),
          );
          dismiss.gate = Completer<RestoreNoticeDismissResult>();
          final int readsBefore = backup.calls;

          await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
          await tester.pump();

          expect(find.text(AppStrings.restoreNoticeDismissing), findsOne);
          expect(find.text(_withDateText), findsOne);
          expect(dismiss.calls, 1);

          dismiss.gate!.complete(const RestoreNoticeDismissed());
          await tester.pumpAndSettle();

          expect(find.text(_withDateText), findsNothing);
          expect(find.text(AppStrings.restoreNoticeDismissing), findsNothing);
          expect(backup.calls, greaterThan(readsBefore));
        },
      );

      testWidgets('403: marca persistente, tarjeta y sin botón', (
        tester,
      ) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(statusCode: 403);

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(_withDateText), findsOne);
        expect(find.text(AppStrings.restoreNoticeForbidden), findsOne);
        expect(find.byIcon(Icons.error_outline_rounded), findsOneWidget);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsNothing);
      });

      testWidgets('no retirable: mensaje propio y sin reintento', (
        tester,
      ) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(
          statusCode: 503,
          code: 'backup.restore_notice_unremovable',
        );

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.restoreNoticeUnremovable), findsOne);
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsNothing);
        expect(find.text(_withDateText), findsOne);
      });

      testWidgets('reintentable: marca, «Try again» y el reintento lo retira', (
        tester,
      ) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure();

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.restoreNoticeRetryable), findsOne);
        expect(find.text(AppStrings.storageTryAgain), findsOne);
        expect(find.text(_withDateText), findsOne);

        dismiss.result = const RestoreNoticeDismissed();
        await tester.tap(find.text(AppStrings.storageTryAgain));
        await tester.pumpAndSettle();

        expect(dismiss.calls, 2);
        expect(find.text(_withDateText), findsNothing);
        expect(find.text(AppStrings.restoreNoticeRetryable), findsNothing);
      });

      testWidgets('otro fallo: mensaje genérico y el botón sigue', (
        tester,
      ) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(statusCode: 500);

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.restoreNoticeFailed), findsOne);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsOne);
        expect(find.text(_withDateText), findsOne);
      });

      testWidgets('unverifiable al descartar: mensaje propio, sin reintento ni '
          'botón', (tester) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(
          statusCode: 503,
          code: 'backup.restore_notice_unverifiable',
        );

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.restoreNoticeServerUnreadable), findsOne);
        expect(find.text(AppStrings.restoreNoticeRetryable), findsNothing);
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsNothing);
        expect(find.text(_withDateText), findsOne);
      });

      testWidgets('unavailable: «right now» con «Try again», no «reach»', (
        tester,
      ) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(
          statusCode: 503,
          code: 'unavailable',
        );

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(AppStrings.restoreNoticeServerUnavailable), findsOne);
        expect(
          AppStrings.restoreNoticeServerUnavailable,
          contains('right now'),
        );
        expect(find.text(AppStrings.restoreNoticeRetryable), findsNothing);
        expect(find.text(AppStrings.storageTryAgain), findsOne);
      });

      testWidgets(
        'un fallo viejo no sobrevive a que el aviso se vaya y vuelva',
        (tester) async {
          final (_FakeBackup backup, _FakeDismiss dismiss) = await _pump(
            tester,
            shell: shell,
            notice: _raised(),
          );
          dismiss.result = const RestoreNoticeDismissFailure(statusCode: 403);
          await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
          await tester.pumpAndSettle();
          expect(find.text(AppStrings.restoreNoticeForbidden), findsOne);

          final ProviderContainer container = ProviderScope.containerOf(
            tester.element(find.byType(AdminScreen)),
          );
          backup.notice = <String, dynamic>{'state': 'none'};
          container.invalidate(backupStatusProvider);
          await tester.pumpAndSettle();
          expect(find.text(_withDateText), findsNothing);

          backup.notice = _raised();
          container.invalidate(backupStatusProvider);
          await tester.pumpAndSettle();

          expect(find.text(_withDateText), findsOne);
          expect(find.text(AppStrings.restoreNoticeForbidden), findsNothing);
          expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
        },
      );

      testWidgets('fallo sobre A y el estado sigue en A: la marca sigue', (
        tester,
      ) async {
        final (_FakeBackup backup, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(statusCode: 403);
        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        ProviderScope.containerOf(
          tester.element(find.byType(AdminScreen)),
        ).invalidate(backupStatusProvider);
        await tester.pumpAndSettle();

        expect(backup.calls, greaterThan(1));
        expect(find.text(AppStrings.restoreNoticeForbidden), findsOne);
        expect(find.text(_withDateText), findsOne);
      });

      testWidgets('fallo 403 sobre A y el estado pasa directo a B: B limpio y '
          'con botón', (tester) async {
        final (_FakeBackup backup, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.result = const RestoreNoticeDismissFailure(statusCode: 403);
        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();
        expect(find.text(AppStrings.restoreNoticeForbidden), findsOne);

        backup.notice = _otherRaised();
        ProviderScope.containerOf(
          tester.element(find.byType(AdminScreen)),
        ).invalidate(backupStatusProvider);
        await tester.pumpAndSettle();

        expect(find.text(_withoutDateText), findsOne);
        expect(find.text(AppStrings.restoreNoticeForbidden), findsNothing);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsOne);
      });

      testWidgets('fallo sobre A cuando el estado ya es None: B llega limpio', (
        tester,
      ) async {
        final (_FakeBackup backup, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.gate = Completer<RestoreNoticeDismissResult>();
        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pump();

        final ProviderContainer container = ProviderScope.containerOf(
          tester.element(find.byType(AdminScreen)),
        );
        backup.notice = <String, dynamic>{'state': 'none'};
        container.invalidate(backupStatusProvider);
        await tester.pumpAndSettle();
        expect(find.text(_withDateText), findsNothing);

        backup.notice = _otherRaised();
        container.invalidate(backupStatusProvider);
        // El descarte sigue en espera: su indicador anima sin fin.
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        dismiss.gate!.complete(
          const RestoreNoticeDismissFailure(statusCode: 403),
        );
        await tester.pumpAndSettle();

        expect(find.text(_withoutDateText), findsOne);
        expect(find.text(AppStrings.restoreNoticeForbidden), findsNothing);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsOne);
      });

      testWidgets('tras el 204, un aviso con otro raised_at vuelve a verse', (
        tester,
      ) async {
        final (_, _FakeDismiss dismiss) = await _pump(
          tester,
          shell: shell,
          notice: _raised(),
        );
        dismiss.noticeAfterDismiss = <String, dynamic>{
          ..._raised(withMark: false),
          'raised_at': DateTime(2026, 11, 21, 9).toUtc().toIso8601String(),
        };

        await tester.tap(find.text(AppStrings.restoreNoticeDismiss));
        await tester.pumpAndSettle();

        expect(find.text(_withoutDateText), findsOne);
        expect(find.text(_withDateText), findsNothing);
      });

      testWidgets('Unverifiable: aviso propio sin botón, ni para el Owner', (
        tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          notice: <String, dynamic>{'state': 'mystery'},
        );

        expect(find.text(AppStrings.restoreNoticeUnverifiable), findsOne);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsNothing);
      });

      testWidgets('None: no hay tarjeta', (tester) async {
        await _pump(
          tester,
          shell: shell,
          notice: <String, dynamic>{'state': 'none'},
        );

        expect(find.text(_withDateText), findsNothing);
        expect(find.text(_withoutDateText), findsNothing);
        expect(find.text(AppStrings.restoreNoticeUnverifiable), findsNothing);
        expect(find.text(AppStrings.restoreNoticeDismiss), findsNothing);
      });
    });
  }
}
