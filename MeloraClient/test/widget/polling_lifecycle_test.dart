/// BUG-L2: el sondeo de descargas no se pausa cuando una ventana de escritorio
/// pierde el foco (`inactive`), sólo cuando deja de verse. El servidor midió el
/// patrón: el sondeo se paraba al cambiar de ventana y la fila se quedaba en
/// «Queued» aunque la descarga acabara.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/features/library/liked_songs_view.dart';
import 'package:melora_client/state/liked_songs_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/polling_lifecycle.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

class _AuthenticatedSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{Permission.downloadsRequest},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

void main() {
  group('shouldPausePolling', () {
    test('escritorio: sólo pausa cuando la ventana no se ve', () {
      expect(
        shouldPausePolling(AppLifecycleState.inactive, MeloraShell.desktop),
        isFalse,
      );
      expect(
        shouldPausePolling(AppLifecycleState.resumed, MeloraShell.desktop),
        isFalse,
      );
      for (final AppLifecycleState state in <AppLifecycleState>[
        AppLifecycleState.hidden,
        AppLifecycleState.paused,
        AppLifecycleState.detached,
      ]) {
        expect(shouldPausePolling(state, MeloraShell.desktop), isTrue);
      }
    });

    test('móvil: todo lo que no es `resumed` pausa', () {
      expect(
        shouldPausePolling(AppLifecycleState.inactive, MeloraShell.mobile),
        isTrue,
      );
      expect(
        shouldPausePolling(AppLifecycleState.resumed, MeloraShell.mobile),
        isFalse,
      );
    });
  });

  group('Liked', () {
    late FakeLibrarySavesRepository server;
    late ManualPollScheduler scheduler;
    late ProviderContainer container;

    Future<void> mount(WidgetTester tester, MeloraShell shell) async {
      server = FakeLibrarySavesRepository(
        likedTrackIds: <String>{'t1'},
        likedEntries: <LikedTrackEntry>[
          LikedTrackEntry(
            addedAt: DateTime.utc(2026, 10, 18),
            row: buildPlaylistEntry(
              'liked-t1',
              't1',
              availability: Availability.queued,
            ).row,
          ),
        ],
      );
      scheduler = ManualPollScheduler();
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(1200, 900);
      addTearDown(tester.view.reset);
      container = ProviderContainer(
        overrides: [
          platformOverrideProvider.overrideWithValue(shell),
          sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
          librarySavesRepositoryProvider.overrideWithValue(server),
          likedViewSortStoreProvider.overrideWithValue(
            FakeLikedViewSortStore(),
          ),
          listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          albumPollSchedulerProvider.overrideWithValue(scheduler.call),
        ],
      );
      addTearDown(container.dispose);
      await tester.pumpWidget(
        UncontrolledProviderScope(
          container: container,
          child: MaterialApp(
            theme: shell == MeloraShell.desktop
                ? MeloraTheme.desktop()
                : MeloraTheme.mobile(),
            home: Scaffold(
              body: LikedSongsView(
                shell: shell,
                empty: const SizedBox(),
                rowsBuilder: (_) => const SizedBox(),
              ),
            ),
          ),
        ),
      );
      for (int i = 0; i < 10; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }
      expect(scheduler.scheduled, hasLength(1), reason: 'fila viva: un tick');
      server.likedTracksCursors.clear();
    }

    testWidgets('escritorio: `inactive` sigue sondeando', (tester) async {
      await mount(tester, MeloraShell.desktop);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      scheduler.fireLast();
      await tester.pump();
      await tester.pump();

      expect(server.likedTracksCursors, <String?>[null]);
    });

    testWidgets('escritorio: `hidden` pausa y `resumed` pide al momento', (
      tester,
    ) async {
      await mount(tester, MeloraShell.desktop);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      scheduler.fireLast();
      await tester.pump();
      expect(server.likedTracksCursors, isEmpty);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      await tester.pump();
      expect(server.likedTracksCursors, <String?>[null]);
      expect(
        container
            .read(likedSongsControllerProvider)
            .entries
            .single
            .row
            .availability,
        Availability.queued,
      );
    });

    testWidgets('móvil: `inactive` pausa', (tester) async {
      await mount(tester, MeloraShell.mobile);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      scheduler.fireLast();
      await tester.pump();

      expect(server.likedTracksCursors, isEmpty);
    });
  });

  testWidgets('Playlist en escritorio: `inactive` sigue sondeando', (
    tester,
  ) async {
    final PlaylistWithDuplicateServer server = PlaylistWithDuplicateServer();
    final ManualPollScheduler scheduler = ManualPollScheduler();
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1200, 900);
    addTearDown(tester.view.reset);
    final ProviderContainer container = ProviderContainer(
      overrides: [
        platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        playlistsRepositoryProvider.overrideWithValue(server),
        playlistViewSortStoreProvider.overrideWithValue(
          FakePlaylistViewSortStore(),
        ),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
      ],
    );
    addTearDown(container.dispose);
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const Scaffold(body: PlaylistScreen(playlistId: 'pl-1')),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final PlaylistsController playlists = container.read(
      playlistsControllerProvider.notifier,
    );
    playlists.applyDownloadResult(
      't1',
      queuedDownloadResponse,
      sessionGeneration: playlists.sessionGeneration,
    );
    expect(scheduler.scheduled, hasLength(1));
    server.detailReads = 0;

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    scheduler.fireLast();
    await tester.pump();

    expect(server.detailReads, 1);
  });
}
