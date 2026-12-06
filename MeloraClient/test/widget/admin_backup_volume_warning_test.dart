// Aviso de carpeta de copias sin escritura en la pantalla de Administración:
// aparece con el mensaje del servidor y el texto de reinicio, y no aparece sin
// él, en móvil y en escritorio. El cuerpo pasa por `fromJson`.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/backup_status_repository.dart';
import 'package:melora_client/data/api/lastfm_cache_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/data/api/server_storage_repository.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/admin/admin_screen.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_signed_in_session.dart';

const String _serverMessage =
    'No se puede escribir en /backups (Permission denied). La carpeta: '
    'propietario 1234:5678, modo 0755. Usuario efectivo del proceso: 1000:1000. '
    'Opción 1, en el compose: PUID=1234 PGID=5678. Opción 2, en el anfitrión: '
    'chown 1000:1000 <carpeta del anfitrión montada en /backups>';

class _AdminSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{
      Permission.usersRead,
      Permission.serverStatusRead,
    },
  );
}

class _FakeBackup implements BackupStatusRepository {
  _FakeBackup(this.volumeWarning);

  final Object? volumeWarning;

  @override
  Future<BackupStatusResult> fetchStatus({required String baseUrl}) async {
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
        'volume_warning': volumeWarning,
      })!,
    );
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

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required Object? volumeWarning,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 3000)
      : const Size(1500, 2400);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(_AdminSession.new),
    serverStorageRepositoryProvider.overrideWithValue(_FakeStorage()),
    lastfmCacheRepositoryProvider.overrideWithValue(_FakeCache()),
    serverStatsRepositoryProvider.overrideWithValue(_FakeStats()),
    backupStatusRepositoryProvider.overrideWithValue(
      _FakeBackup(volumeWarning),
    ),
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
    group('Aviso de carpeta de copias (${shell.name})', () {
      testWidgets('con aviso: título, mensaje del servidor, reinicio e icono', (
        tester,
      ) async {
        await _pump(tester, shell: shell, volumeWarning: _serverMessage);

        expect(find.text(AppStrings.backupVolumeWarningTitle), findsOne);
        expect(find.textContaining('chown 1000:1000'), findsOne);
        expect(find.byType(SelectableText), findsOne);
        expect(find.text(AppStrings.backupVolumeWarningRestart), findsOne);
        expect(find.byIcon(Icons.warning_amber_rounded), findsOneWidget);
      });

      testWidgets('sin aviso (null): nada de eso aparece', (tester) async {
        await _pump(tester, shell: shell, volumeWarning: null);

        expect(find.text(AppStrings.backupVolumeWarningTitle), findsNothing);
        expect(find.textContaining('chown 1000:1000'), findsNothing);
        expect(find.text(AppStrings.backupVolumeWarningRestart), findsNothing);
      });
    });
  }
}
