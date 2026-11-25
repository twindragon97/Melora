// M25 P8 C2: bloque de lectura de copias en Storage. Los cuerpos tienen la
// forma exacta que emite `GET /admin/status/backup` y pasan por `fromJson`.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/backup_start_repository.dart';
import 'package:melora_client/data/api/backup_status_repository.dart';
import 'package:melora_client/data/api/lastfm_cache_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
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

class _AdminRunSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
      Permission.serverMaintenanceRun,
    },
  );
}

class _FakeStart implements BackupStartRepository {
  _FakeStart(this.result);

  BackupStartResult result;
  Completer<BackupStartResult>? gate;
  int calls = 0;

  @override
  Future<BackupStartResult> start({required String baseUrl}) {
    calls++;
    return gate?.future ?? Future<BackupStartResult>.value(result);
  }
}

class _FakeBackup implements BackupStatusRepository {
  _FakeBackup(this.next);

  BackupStatusResult next;
  int calls = 0;

  @override
  Future<BackupStatusResult> fetchStatus({required String baseUrl}) async {
    calls++;
    return next;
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

Map<String, dynamic> _body({
  String state = 'ok',
  Object? lastBackupAt,
  int retained = 3,
  int? retentionLimit,
  List<Map<String, dynamic>> notCounted = const <Map<String, dynamic>>[],
  int? notCountedTotal,
  Object? purge = false,
  bool withNightly = true,
  bool nightlyEnabled = true,
}) {
  final String recent = DateTime.now()
      .subtract(const Duration(hours: 2))
      .toUtc()
      .toIso8601String();
  return <String, dynamic>{
    'state': state,
    'last_backup_at': lastBackupAt ?? recent,
    'attempt_started_at': null,
    'retained_count': retained,
    'retention_limit': ?retentionLimit,
    'not_counted': notCounted,
    'not_counted_total': notCountedTotal ?? notCounted.length,
    'lastfm_purge_pending': purge,
    if (withNightly) ...<String, dynamic>{
      'nightly_enabled': nightlyEnabled,
      'nightly_run_hour': 3,
      'nightly_timezone': 'UTC',
    },
  };
}

BackupStatusResult _applied(Map<String, dynamic> body) =>
    BackupStatusApplied(BackupStatus.fromJson(body)!);

Future<void> _pump(
  WidgetTester tester,
  _FakeBackup backup, {
  required MeloraShell shell,
  _FakeStart? start,
  bool canRun = false,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 3000)
      : const Size(1500, 2400);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(
      canRun ? _AdminRunSession.new : _AdminSession.new,
    ),
    backupStartRepositoryProvider.overrideWithValue(
      start ?? _FakeStart(const BackupStartAccepted()),
    ),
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
}

void main() {
  setUp(() {
    FakeSignedInSession.userId = 'user-a';
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Bloque de copias (${shell.name})', () {
      testWidgets('ok: última copia, conservadas y nocturna de solo lectura', (
        tester,
      ) async {
        await _pump(tester, _FakeBackup(_applied(_body())), shell: shell);

        expect(find.text('BACKUPS'), findsOne);
        expect(find.text('Last backup 2 h ago'), findsOne);
        expect(find.text('3 backups kept'), findsOne);
        expect(find.text(AppStrings.backupNightlyLabel), findsOne);
        expect(find.text('On · 03:00 UTC'), findsOne);
        expect(find.text(AppStrings.backupNightlyHint), findsOne);
        // Una fila de estado: ni interruptor ni «Try again».
        expect(find.byType(Switch), findsNothing);
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
        expect(find.text(AppStrings.backupFailedTitle), findsNothing);
      });

      testWidgets('con tope del servidor dice «3 of 7»', (tester) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(retentionLimit: 7))),
          shell: shell,
        );

        expect(find.text('3 of 7 backups kept'), findsOne);
        expect(find.text('3 backups kept'), findsNothing);
      });

      testWidgets('failed: es el único estado que alarma', (tester) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(state: 'failed'))),
          shell: shell,
        );

        expect(find.text(AppStrings.backupFailedTitle), findsOne);
        expect(find.byIcon(Icons.error_outline_rounded), findsOne);
      });

      testWidgets('in_progress: ni fallo ni pausa, con su indicador', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(state: 'in_progress'))),
          shell: shell,
        );

        expect(find.text(AppStrings.backupInProgressTitle), findsOne);
        expect(find.byType(CircularProgressIndicator), findsOne);
        expect(find.text(AppStrings.backupFailedTitle), findsNothing);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
      });

      testWidgets('mark_unreadable: «no se sabe», no un fallo', (tester) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(state: 'mark_unreadable'))),
          shell: shell,
        );

        expect(find.text(AppStrings.backupUnreadableTitle), findsOne);
        expect(find.text(AppStrings.backupFailedTitle), findsNothing);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
      });

      testWidgets('state desconocido: rama por defecto con el texto crudo', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(state: 'paused_for_maintenance'))),
          shell: shell,
        );

        expect(find.text('Backup status: paused_for_maintenance'), findsOne);
        expect(find.text(AppStrings.backupUnknownDetail), findsOne);
        expect(find.byIcon(Icons.error_outline_rounded), findsNothing);
      });

      testWidgets('lastfm_purge_pending: los tres valores se distinguen', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(purge: true))),
          shell: shell,
        );
        expect(find.text(AppStrings.backupPurgePendingTitle), findsOne);
        expect(
          find.text(AppStrings.backupPurgeUnverifiableTitle),
          findsNothing,
        );

        await _pump(
          tester,
          _FakeBackup(_applied(_body(purge: null))),
          shell: shell,
        );
        expect(find.text(AppStrings.backupPurgeUnverifiableTitle), findsOne);
        expect(find.text(AppStrings.backupPurgePendingTitle), findsNothing);

        await _pump(
          tester,
          _FakeBackup(_applied(_body(purge: false))),
          shell: shell,
        );
        expect(
          find.text(AppStrings.backupPurgeUnverifiableTitle),
          findsNothing,
        );
        expect(find.text(AppStrings.backupPurgePendingTitle), findsNothing);
      });

      testWidgets('not_counted: usa notCountedTotal, no el largo de la lista', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(
            _applied(
              _body(
                notCounted: <Map<String, dynamic>>[
                  <String, dynamic>{
                    'name': '20261101T030000Z',
                    'reason': 'dump_missing_or_wrong_size',
                  },
                  <String, dynamic>{
                    'name': '20261102T030000Z',
                    'reason': 'etiqueta_del_futuro',
                  },
                ],
                notCountedTotal: 40,
              ),
            ),
          ),
          shell: shell,
        );

        expect(find.text("40 folders don't count as backups"), findsOne);
        expect(find.text('and 38 more'), findsOne);
        expect(find.text('20261101T030000Z'), findsOne);
        expect(
          find.text('its database dump is missing or the wrong size'),
          findsOne,
        );
        // Etiqueta desconocida: texto visible, no hueco.
        expect(find.text('unrecognised reason: etiqueta_del_futuro'), findsOne);
      });

      testWidgets(
        'un name de 80 caracteres con escapes literales no desborda',
        (tester) async {
          await _pump(
            tester,
            _FakeBackup(
              _applied(
                _body(
                  notCounted: <Map<String, dynamic>>[
                    <String, dynamic>{
                      // Como lo emite el servidor (`display_name`): escapes
                      // literales, 80 caracteres y elipsis.
                      'name': r'copia\nrota\x07' * 5 + '...',
                      'reason': 'unreadable',
                    },
                  ],
                ),
              ),
            ),
            shell: shell,
          );

          expect(find.text(r'copia\nrota\x07' * 5 + '...'), findsOne);
          expect(tester.takeException(), isNull);
        },
      );

      testWidgets('sin campos de la nocturna (servidor anterior): sin fila', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(withNightly: false))),
          shell: shell,
        );

        expect(find.text(AppStrings.backupNightlyLabel), findsNothing);
        expect(find.text('Last backup 2 h ago'), findsOne);
      });

      testWidgets('nocturna apagada: «Off», sin hora inventada', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body(nightlyEnabled: false))),
          shell: shell,
        );

        expect(find.text(AppStrings.backupNightlyOff), findsOne);
        expect(find.textContaining('03:00'), findsNothing);
      });

      testWidgets('fallo: marca persistente y «Try again» pide solo copias', (
        tester,
      ) async {
        final _FakeBackup backup = _FakeBackup(
          const BackupStatusFailure(statusCode: 503),
        );
        await _pump(tester, backup, shell: shell);

        expect(find.text(AppStrings.backupLoadUnavailable), findsOne);
        expect(find.text(AppStrings.storageTryAgain), findsOne);
        // Los otros bloques se pintan.
        expect(find.text('820 GB free'), findsOne);

        backup.next = _applied(_body());
        final int before = backup.calls;
        await tester.tap(find.text(AppStrings.storageTryAgain));
        await tester.pump();
        await tester.pump();

        expect(backup.calls, before + 1);
        expect(find.text('Last backup 2 h ago'), findsOne);
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
      });

      testWidgets('sin serverMaintenanceRun el bloque va, el botón no', (
        tester,
      ) async {
        await _pump(tester, _FakeBackup(_applied(_body())), shell: shell);

        expect(find.text('Last backup 2 h ago'), findsOne);
        expect(find.text(AppStrings.backupNowLabel), findsNothing);
      });

      testWidgets('202: responde al pulsar, sin esperar, y relee el estado', (
        tester,
      ) async {
        final _FakeBackup backup = _FakeBackup(_applied(_body()));
        final _FakeStart start = _FakeStart(const BackupStartAccepted())
          ..gate = Completer<BackupStartResult>();
        await _pump(tester, backup, shell: shell, start: start, canRun: true);
        final int before = backup.calls;

        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();

        // El 202 aún no llegó: el control ya está apagado y dice que trabaja.
        expect(find.text(AppStrings.backupNowStarting), findsOne);
        expect(
          tester.widget<OutlinedButton>(find.byType(OutlinedButton)).onPressed,
          isNull,
        );

        backup.next = _applied(_body(state: 'in_progress'));
        start.gate!.complete(const BackupStartAccepted());
        await tester.pump();
        await tester.pump();

        expect(start.calls, 1);
        expect(backup.calls, before + 1);
        expect(find.text(AppStrings.backupInProgressTitle), findsOne);
        expect(find.text(AppStrings.backupNowStarting), findsNothing);
        await tester.pumpWidget(const SizedBox.shrink());
      });

      for (final BackupRefusal refusal in BackupRefusal.values) {
        testWidgets('${refusal.code}: texto en el bloque y «Try again» solo si '
            'canRetry (${refusal.canRetry})', (tester) async {
          await _pump(
            tester,
            _FakeBackup(_applied(_body())),
            shell: shell,
            start: _FakeStart(BackupStartRefused(refusal: refusal)),
            canRun: true,
          );

          await tester.tap(find.text(AppStrings.backupNowLabel));
          await tester.pump();
          await tester.pump();

          expect(find.byIcon(Icons.error_outline_rounded), findsOne);
          expect(
            find.text(AppStrings.storageTryAgain),
            refusal.canRetry ? findsOne : findsNothing,
          );
          // Sin «Try again» solo conservan el botón los tres 503 de volumen:
          // ahí pulsar sirve tras la acción del operador.
          final bool keepsButton = <BackupRefusal>{
            BackupRefusal.restoreUnverifiable,
            BackupRefusal.intervalUnverifiable,
            BackupRefusal.attemptMarkUnwritable,
          }.contains(refusal);
          expect(
            find.text(AppStrings.backupNowLabel),
            keepsButton ? findsOne : findsNothing,
          );
        });
      }

      testWidgets('not_configured: dice que es del owner, sin «Try again»', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body())),
          shell: shell,
          start: _FakeStart(
            const BackupStartRefused(refusal: BackupRefusal.notConfigured),
          ),
          canRun: true,
        );

        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();
        await tester.pump();

        expect(
          find.text(AppStrings.backupRefusedNotConfiguredDetail),
          findsOne,
        );
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
      });

      testWidgets('too_recent usa next_allowed_at, no retry_after_s', (
        tester,
      ) async {
        final DateTime allowed = DateTime.utc(2026, 11, 25, 14, 5);
        final String hh = allowed.toLocal().hour.toString().padLeft(2, '0');
        final String mm = allowed.toLocal().minute.toString().padLeft(2, '0');
        await _pump(
          tester,
          _FakeBackup(_applied(_body())),
          shell: shell,
          start: _FakeStart(
            BackupStartRefused(
              refusal: BackupRefusal.tooRecent,
              nextAllowedAt: allowed,
              retryAfterSeconds: 600,
            ),
          ),
          canRun: true,
        );
        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();
        await tester.pump();
        expect(find.textContaining('at $hh:$mm.'), findsOne);
      });

      testWidgets('too_recent sin next_allowed_at cae a retry_after_s', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body())),
          shell: shell,
          start: _FakeStart(
            const BackupStartRefused(
              refusal: BackupRefusal.tooRecent,
              retryAfterSeconds: 601,
            ),
          ),
          canRun: true,
        );
        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();
        await tester.pump();
        expect(find.textContaining('in 11 min.'), findsOne);
      });

      testWidgets('rawCode desconocido: texto visible con el código', (
        tester,
      ) async {
        await _pump(
          tester,
          _FakeBackup(_applied(_body())),
          shell: shell,
          start: _FakeStart(
            const BackupStartFailure(
              statusCode: 409,
              rawCode: 'backup.from_the_future',
            ),
          ),
          canRun: true,
        );

        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();
        await tester.pump();

        expect(find.text(AppStrings.backupStartUnknownTitle), findsOne);
        expect(find.textContaining('backup.from_the_future'), findsOne);
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
      });

      testWidgets('sin red: marca persistente y «Try again» que reintenta', (
        tester,
      ) async {
        final _FakeStart start = _FakeStart(const BackupStartFailure());
        await _pump(
          tester,
          _FakeBackup(_applied(_body())),
          shell: shell,
          start: start,
          canRun: true,
        );

        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();
        await tester.pump();
        expect(find.text(AppStrings.backupStartNoConnectionTitle), findsOne);

        // Persiste aunque pase el tiempo.
        await tester.pump(const Duration(seconds: 30));
        expect(find.text(AppStrings.backupStartNoConnectionTitle), findsOne);

        start.result = const BackupStartAccepted();
        await tester.tap(find.text(AppStrings.storageTryAgain));
        await tester.pump();
        await tester.pump();
        expect(start.calls, 2);
        expect(
          find.text(AppStrings.backupStartNoConnectionTitle),
          findsNothing,
        );
      });

      testWidgets('sondeo: arranca con in_progress sin pulsar y para en ok', (
        tester,
      ) async {
        final _FakeBackup backup = _FakeBackup(
          _applied(_body(state: 'in_progress')),
        );
        await _pump(tester, backup, shell: shell);
        final int before = backup.calls;

        await tester.pump(const Duration(seconds: 5));
        await tester.pump();
        expect(backup.calls, before + 1);
        // El sondeo no parpadea a «Measuring…».
        expect(find.text(AppStrings.backupInProgressTitle), findsOne);

        backup.next = _applied(_body());
        await tester.pump(const Duration(seconds: 5));
        await tester.pump();
        await tester.pump();
        expect(find.text('Last backup 2 h ago'), findsOne);
        final int afterDone = backup.calls;

        await tester.pump(const Duration(seconds: 30));
        expect(backup.calls, afterDone);
      });

      testWidgets('sondeo: no queda ningún temporizador al destruir', (
        tester,
      ) async {
        final _FakeBackup backup = _FakeBackup(
          _applied(_body(state: 'in_progress')),
        );
        await _pump(tester, backup, shell: shell);

        await tester.pumpWidget(const SizedBox.shrink());
        final int calls = backup.calls;
        await tester.pump(const Duration(seconds: 30));

        expect(backup.calls, calls);
        expect(tester.binding.transientCallbackCount, 0);
      });

      testWidgets('una negativa vieja no reaparece tras una copia en curso', (
        tester,
      ) async {
        final _FakeBackup backup = _FakeBackup(_applied(_body()));
        await _pump(
          tester,
          backup,
          shell: shell,
          start: _FakeStart(
            const BackupStartRefused(refusal: BackupRefusal.busy),
          ),
          canRun: true,
        );
        await tester.tap(find.text(AppStrings.backupNowLabel));
        await tester.pump();
        await tester.pump();
        expect(find.text(AppStrings.backupRefusedBusyTitle), findsOne);

        backup.next = _applied(_body(state: 'in_progress'));
        await tester.tap(find.text(AppStrings.storageTryAgain));
        await tester.pump();
        await tester.pump();
        expect(find.text(AppStrings.backupInProgressTitle), findsOne);

        backup.next = _applied(_body());
        await tester.pump(const Duration(seconds: 5));
        await tester.pump();
        await tester.pump();

        expect(find.text('Last backup 2 h ago'), findsOne);
        expect(find.text(AppStrings.backupRefusedBusyTitle), findsNothing);
        expect(find.text(AppStrings.storageTryAgain), findsNothing);
        expect(find.text(AppStrings.backupNowLabel), findsOne);
      });

      for (final String flag in <String>['disableAnimations', 'reduceMotion']) {
        testWidgets('$flag: ni la copia en curso ni el botón animan', (
          tester,
        ) async {
          tester.platformDispatcher.accessibilityFeaturesTestValue =
              FakeAccessibilityFeatures(
                disableAnimations: flag == 'disableAnimations',
                reduceMotion: flag == 'reduceMotion',
              );
          addTearDown(
            tester.platformDispatcher.clearAccessibilityFeaturesTestValue,
          );
          final _FakeStart start = _FakeStart(const BackupStartAccepted())
            ..gate = Completer<BackupStartResult>();
          final _FakeBackup backup = _FakeBackup(_applied(_body()));
          await _pump(tester, backup, shell: shell, start: start, canRun: true);

          await tester.tap(find.text(AppStrings.backupNowLabel));
          await tester.pump();
          expect(find.text(AppStrings.backupNowStarting), findsOne);
          expect(find.byType(CircularProgressIndicator), findsNothing);
          expect(find.byIcon(Icons.sync_rounded), findsOne);

          backup.next = _applied(_body(state: 'in_progress'));
          start.gate!.complete(const BackupStartAccepted());
          await tester.pump();
          await tester.pump();
          expect(find.text(AppStrings.backupInProgressTitle), findsOne);
          expect(find.byType(CircularProgressIndicator), findsNothing);
          expect(find.byIcon(Icons.sync_rounded), findsOne);
          await tester.pumpWidget(const SizedBox.shrink());
        });
      }

      testWidgets('sin in_progress no se sondea', (tester) async {
        final _FakeBackup backup = _FakeBackup(_applied(_body()));
        await _pump(tester, backup, shell: shell);
        final int before = backup.calls;

        await tester.pump(const Duration(seconds: 30));

        expect(backup.calls, before);
      });
    });
  }
}
