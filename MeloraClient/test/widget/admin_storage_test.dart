// M24b C2: pantalla «Storage» de administración (marcos 03a-03d / D03) y el
// subtítulo de su fila en el hub. Las filas salen de `fromJson` sobre la forma
// exacta que emiten `/admin/status/storage`, `/admin/status/lastfm-cache` y
// `/server/stats`; nada del mock debe ser alcanzable.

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
import 'package:melora_client/features/profile/profile_screen.dart'
    show storageEntrySubtitle;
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

Map<String, dynamic> _cacheBody({
  bool configured = true,
  Object? measuredAt = '2026-11-12T10:05:00Z',
}) => <String, dynamic>{
  'lastfm_configured': configured,
  'measured_at': measuredAt,
  'total_bytes': 3340,
  'eviction_threshold_bytes': 41943040,
  'quota_bytes': 52428800,
  'shared': <Map<String, dynamic>>[
    <String, dynamic>{
      'category': 'graph',
      'bytes': 1000,
      'quota_bytes': 20971520,
      'frozen': false,
    },
    <String, dynamic>{
      'category': 'charts',
      'bytes': 2000,
      'quota_bytes': 5242880,
      'frozen': true,
    },
  ],
  'private_bytes': 340,
};

Map<String, dynamic> _statsBody() => <String, dynamic>{
  'server_version': '0.24.0',
  'track_count': 12480,
  'album_count': 186,
  'disk': null,
};

class _FakeStorage implements ServerStorageRepository {
  Object? body = <String, dynamic>{
    'free_bytes': 820000000000,
    'total_bytes': 2000000000000,
  };
  int calls = 0;

  @override
  Future<ServerStorageReading?> fetchStorage({required String baseUrl}) async {
    calls++;
    return parseServerStorage(body);
  }
}

class _FakeCache implements LastfmCacheRepository {
  Object? body = _cacheBody();
  int calls = 0;

  @override
  Future<LastfmCacheResult> fetchUsage({required String baseUrl}) async {
    calls++;
    return LastfmCacheResult.fromJson(body) ?? const LastfmCacheFailure();
  }
}

class _FakeStats implements ServerStatsRepository {
  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) async =>
      ServerStatsApplied(ServerStats.fromJson(_statsBody())!);
}

/// El bloque de copias tiene sus propias pruebas (admin_backup_block_test);
/// aquí solo hace falta que no ponga texto que choque con estas.
class _FakeBackup implements BackupStatusRepository {
  @override
  Future<BackupStatusResult> fetchStatus({required String baseUrl}) async =>
      BackupStatusApplied(
        BackupStatus.fromJson(<String, dynamic>{
          'state': 'never_run',
          'last_backup_at': null,
          'attempt_started_at': null,
          'retained_count': 0,
          // `retention_limit` va aunque aquí no se vea: el servidor lo emite
          // SIEMPRE, así que un cuerpo sin él es una forma que no puede llegar.
          'retention_limit': 7,
          'not_counted': <dynamic>[],
          'not_counted_total': 0,
          'lastfm_purge_pending': false,
        })!,
      );
}

late _FakeStorage _storage;
late _FakeCache _cache;

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  Widget? home,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 2400)
      : const Size(1500, 2000);
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(shell),
    sessionControllerProvider.overrideWith(_AdminSession.new),
    serverStorageRepositoryProvider.overrideWithValue(_storage),
    lastfmCacheRepositoryProvider.overrideWithValue(_cache),
    serverStatsRepositoryProvider.overrideWithValue(_FakeStats()),
    backupStatusRepositoryProvider.overrideWithValue(_FakeBackup()),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: home ?? const AdminScreen(section: 'storage'),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void _expectNoMockFigures() {
  expect(find.textContaining('1.2 TB'), findsNothing);
  expect(find.text('Server disk'), findsNothing);
  expect(find.textContaining('Audio'), findsNothing);
  expect(find.textContaining('Artwork'), findsNothing);
  expect(find.textContaining('Loved'), findsNothing);
  expect(find.textContaining('Profile'), findsNothing);
}

void main() {
  setUp(() {
    FakeSignedInSession.userId = 'user-a';
    _storage = _FakeStorage();
    _cache = _FakeCache();
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Storage (${shell.name})', () {
      testWidgets('a: normal, tres bloques con cifras reales', (tester) async {
        await _pump(tester, shell: shell);

        expect(find.text('820 GB free'), findsOne);
        expect(find.text('of 2 TB'), findsOne);
        expect(find.text(AppStrings.storageDiskHint), findsOne);
        expect(find.text('12,480'), findsOne);
        expect(find.text('186'), findsOne);
        expect(find.text('3.3 KB'), findsOne);
        expect(find.text('of 50 MB'), findsOne);
        expect(find.text('Old entries are removed from 40 MB'), findsOne);
        expect(find.text('Similar artists and tracks'), findsOne);
        expect(find.text('Charts'), findsOne);
        expect(find.textContaining('Frozen'), findsOne);
        expect(find.text(AppStrings.storageCachePersonal), findsOne);
        expect(find.text('340 B'), findsOne);
        expect(find.textContaining('Measured'), findsOne);
        _expectNoMockFigures();
      });

      testWidgets('b: falla el disco y los otros bloques se pintan', (
        tester,
      ) async {
        _storage.body = null;
        await _pump(tester, shell: shell);

        expect(find.text(AppStrings.storageDiskFailed), findsOne);
        expect(find.text(AppStrings.storageTryAgain), findsOne);
        expect(find.text('12,480'), findsOne);
        expect(find.text('of 50 MB'), findsOne);

        // Reintentar pide solo el disco.
        _storage.body = <String, dynamic>{
          'free_bytes': 820000000000,
          'total_bytes': 2000000000000,
        };
        final int cacheCalls = _cache.calls;
        await tester.tap(find.text(AppStrings.storageTryAgain));
        await tester.pump();
        await tester.pump();
        expect(find.text('820 GB free'), findsOne);
        expect(_cache.calls, cacheCalls);
      });

      testWidgets('b2: falla la caché y el disco y la biblioteca se pintan', (
        tester,
      ) async {
        _cache.body = 'no es el contrato';
        await _pump(tester, shell: shell);

        expect(find.text(AppStrings.storageCacheFailed), findsOne);
        expect(find.text('820 GB free'), findsOne);
        expect(find.text('12,480'), findsOne);
      });

      testWidgets('c: caché sin medir', (tester) async {
        _cache.body = _cacheBody(measuredAt: null);
        await _pump(tester, shell: shell);

        expect(find.text(AppStrings.storageCacheNotMeasured), findsOne);
        expect(find.text(AppStrings.storageCacheNotMeasuredHint), findsOne);
        expect(find.text('Similar artists and tracks'), findsNothing);
        expect(find.text('820 GB free'), findsOne);
      });

      testWidgets('d: Last.fm sin configurar, sin barra', (tester) async {
        _cache.body = _cacheBody(configured: false);
        await _pump(tester, shell: shell);

        expect(find.text(AppStrings.storageCacheNotConfigured), findsOne);
        expect(find.text(AppStrings.storageCacheNotConfiguredHint), findsOne);
        expect(find.text('of 50 MB'), findsNothing);
      });
    });
  }

  group('hub: subtítulo de la fila Storage', () {
    Future<void> pumpRow(WidgetTester tester) => _pump(
      tester,
      shell: MeloraShell.mobile,
      home: Scaffold(
        body: Consumer(
          builder: (_, WidgetRef ref, _) => Text(storageEntrySubtitle(ref)),
        ),
      ),
    );

    testWidgets('libre y total reales', (tester) async {
      await pumpRow(tester);
      expect(find.text('820 GB free of 2 TB'), findsOne);
    });

    testWidgets('«—» si el disco no se pudo medir', (tester) async {
      _storage.body = null;
      await pumpRow(tester);
      expect(find.text('—'), findsOne);
      expect(find.textContaining('1.2 TB'), findsNothing);
    });
  });
}
