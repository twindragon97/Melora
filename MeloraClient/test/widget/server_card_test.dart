// M24b C1: la tarjeta del servidor muestra las cifras reales de
// `GET /server/stats` (estados a-e de las maquetas 01a-01e / D01a-D01e), en
// móvil y en escritorio, para cualquier usuario, y nunca las del mock.

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/server_stats_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/profile/server_figures.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';

/// Cuerpos con la forma exacta que emite el servidor (S1).
Map<String, dynamic> _body({
  int tracks = 184,
  int albums = 12,
  Object? disk = const <String, dynamic>{
    'free_bytes': 1300000000000,
    'total_bytes': 2000000000000,
    'measured_at': '2026-11-12T12:00:00Z',
  },
}) => <String, dynamic>{
  'server_version': '0.24.0',
  'track_count': tracks,
  'album_count': albums,
  'disk': disk,
};

ServerStatsResult _applied(Map<String, dynamic> body) =>
    ServerStatsApplied(ServerStats.fromJson(body)!);

class _FakeStatsRepository implements ServerStatsRepository {
  final List<Completer<ServerStatsResult>> pending =
      <Completer<ServerStatsResult>>[];

  int get calls => pending.length;

  @override
  Future<ServerStatsResult> fetchStats({required String baseUrl}) {
    final Completer<ServerStatsResult> completer =
        Completer<ServerStatsResult>();
    pending.add(completer);
    return completer.future;
  }
}

enum _Shell { mobile, desktop }

Future<_FakeStatsRepository> _pump(WidgetTester tester, _Shell shell) async {
  final _FakeStatsRepository repository = _FakeStatsRepository();
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == _Shell.mobile
      ? const Size(412, 2000)
      : const Size(1440, 2000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(
      shell == _Shell.mobile ? MeloraShell.mobile : MeloraShell.desktop,
    ),
    sessionControllerProvider.overrideWith(FakeSignedInSession.new),
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    toastSchedulerProvider.overrideWithValue((_, _) {}),
    librarySavesRepositoryProvider.overrideWithValue(
      FakeLibrarySavesRepository(),
    ),
    listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
    serverStatsRepositoryProvider.overrideWithValue(repository),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp(
        theme: shell == _Shell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        home: shell == _Shell.mobile
            ? const ProfileScreen()
            : const DesktopSettingsScreen(),
      ),
    ),
  );
  await tester.pump();
  return repository;
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 3; i++) {
    await tester.pump(const Duration(milliseconds: 50));
  }
}

/// Lo que el mock de administración enseñaba y que ya no debe verse.
void _expectNoMockFigures() {
  expect(find.text('12,480'), findsNothing);
  expect(find.text('186'), findsNothing);
  expect(find.text('1.2 TB'), findsNothing);
}

void main() {
  for (final _Shell shell in _Shell.values) {
    group('tarjeta del servidor (${shell.name})', () {
      testWidgets('a: cargando, esqueleto y nunca «0»', (tester) async {
        final _FakeStatsRepository repository = await _pump(tester, shell);

        expect(find.byType(ServerSkeletonBar), findsAtLeastNWidgets(3));
        expect(find.text('0'), findsNothing);
        expect(find.text(AppStrings.serverCardUnknown), findsNothing);
        expect(find.bySemanticsLabel(AppStrings.serverCardLoading), findsOne);
        _expectNoMockFigures();

        // Sin respuesta pendiente al cerrar, el temporizador de autoDispose
        // de Riverpod queda vivo y la prueba falla por eso, no por la tarjeta.
        repository.pending.single.complete(const ServerStatsFailure());
        await tester.pumpWidget(const SizedBox());
        await _settle(tester);
      });

      testWidgets('b: normal, con usado = total - libre', (tester) async {
        final _FakeStatsRepository repository = await _pump(tester, shell);
        repository.pending.single.complete(_applied(_body()));
        await _settle(tester);

        expect(find.text('184'), findsOneWidget);
        expect(find.text('12'), findsOneWidget);
        expect(find.text('700 GB'), findsOneWidget);
        expect(find.text('used of 2 TB'), findsOneWidget);
        expect(find.text('v0.24.0'), findsOneWidget);
        expect(find.byType(ServerSkeletonBar), findsNothing);
        expect(find.text(AppStrings.serverCardRetryMobile), findsNothing);
        _expectNoMockFigures();
      });

      testWidgets('c: disk null, «—» y sin aviso', (tester) async {
        final _FakeStatsRepository repository = await _pump(tester, shell);
        repository.pending.single.complete(_applied(_body(disk: null)));
        await _settle(tester);

        expect(find.text('184'), findsOneWidget);
        expect(find.text(AppStrings.serverCardUnknown), findsOneWidget);
        expect(
          find.text(
            shell == _Shell.mobile
                ? AppStrings.serverCardUsedOf(AppStrings.serverCardUnknown)
                : AppStrings.profileStatOnDisk,
          ),
          findsOneWidget,
        );
        expect(find.text(AppStrings.serverCardFailedMobile), findsNothing);
        expect(find.text(AppStrings.serverCardFailedDesktop), findsNothing);
        _expectNoMockFigures();
      });

      testWidgets('d: instancia vacía, «No music yet»', (tester) async {
        final _FakeStatsRepository repository = await _pump(tester, shell);
        repository.pending.single.complete(
          _applied(_body(tracks: 0, albums: 0)),
        );
        await _settle(tester);

        expect(find.text(AppStrings.serverCardNoMusic), findsOneWidget);
        expect(find.text('700 GB'), findsOneWidget);
        expect(find.text('0'), findsNothing);
        _expectNoMockFigures();
      });

      testWidgets('e: error, «—» y reintento que vuelve al esqueleto', (
        tester,
      ) async {
        final _FakeStatsRepository repository = await _pump(tester, shell);
        repository.pending.single.complete(const ServerStatsFailure());
        await _settle(tester);

        expect(find.text(AppStrings.serverCardUnknown), findsAtLeast(3));
        expect(
          find.textContaining(
            shell == _Shell.mobile
                ? AppStrings.serverCardFailedMobile
                : AppStrings.serverCardFailedDesktop,
          ),
          findsOneWidget,
        );
        _expectNoMockFigures();

        await tester.tap(
          find.textContaining(
            shell == _Shell.mobile
                ? AppStrings.serverCardRetryMobile
                : AppStrings.serverCardRetryDesktop,
          ),
        );
        await tester.pump();

        // Responde en el propio control: el esqueleto sustituye al fallo.
        expect(repository.calls, 2);
        expect(find.byType(ServerSkeletonBar), findsAtLeastNWidgets(3));
        expect(find.text(AppStrings.serverCardUnknown), findsNothing);

        repository.pending.last.complete(_applied(_body()));
        await _settle(tester);
        expect(find.text('184'), findsOneWidget);
      });

      testWidgets('un 5xx o 404 también es error, no cifras', (tester) async {
        final _FakeStatsRepository repository = await _pump(tester, shell);
        repository.pending.single.complete(const ServerStatsUnavailable());
        await _settle(tester);

        expect(find.text(AppStrings.serverCardUnknown), findsAtLeast(3));
        _expectNoMockFigures();
      });
    });
  }

  group('contrato', () {
    test('ServerStats.fromJson lee la forma del servidor', () {
      final ServerStats stats = ServerStats.fromJson(_body())!;

      expect(stats.serverVersion, '0.24.0');
      expect(stats.trackCount, 184);
      expect(stats.albumCount, 12);
      expect(stats.disk!.usedBytes, 700000000000);
    });

    test('disk null o roto se trata como no medido', () {
      expect(ServerStats.fromJson(_body(disk: null))!.disk, isNull);
      expect(
        ServerStats.fromJson(
          _body(disk: <String, dynamic>{'free_bytes': 'x'}),
        )!.disk,
        isNull,
      );
    });

    test('un cuerpo que no es el contrato no da cifras', () {
      expect(ServerStats.fromJson(<String, dynamic>{}), isNull);
      expect(ServerStats.fromJson('nope'), isNull);
    });
  });
}
