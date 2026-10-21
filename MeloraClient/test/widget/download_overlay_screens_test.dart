// M19 C6: el álbum de catálogo, el historial y la playlist superponen el
// estado del almacén de descargas sobre sus filas. Una fila puesta en el
// almacén por `applyChanged` cambia en la lista sin pasar por su controlador,
// y un `removed` con `available` quita la barra.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/history_entry.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/download_sync_store.dart';
import '../support/realtime_fakes.dart' show storeHasAuthority;
import 'package:melora_client/state/external_download_controller.dart';
import 'package:melora_client/state/history_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/download_progress_bar.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_playlist_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
import '../support/quiet_downloads_sync.dart';
import '../support/search_screen_fixtures.dart';

DownloadListRow _storeRow(String trackId, String variantKey, double percent) =>
    DownloadListRow(
      jobId: 'job-1',
      trackId: trackId,
      variantKey: variantKey,
      state: 'downloading',
      rowState: DownloadRowState.downloading,
      phase: null,
      bytesDone: null,
      bytesTotal: null,
      percent: percent,
      speedBps: null,
      etaS: null,
      failureReason: null,
      failureClass: null,
      resolutionId: null,
      externalVideoId: null,
      displaySnapshot: null,
    );

void _putDownloading(
  ProviderContainer container,
  String trackId,
  String variantKey,
) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: 1,
      upserts: <DownloadListRow>[_storeRow(trackId, variantKey, 40)],
      removed: const <RemovedDownloadRow>[],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );

void _putAvailable(
  ProviderContainer container,
  String trackId,
  String variantKey,
) => container
    .read(downloadSyncStoreProvider.notifier)
    .applyChanged(
      version: 2,
      upserts: const <DownloadListRow>[],
      removed: <RemovedDownloadRow>[
        RemovedDownloadRow(
          trackId: trackId,
          variantKey: variantKey,
          externalVideoId: null,
          rowState: 'available',
        ),
      ],
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );

/// Del «sin barra» al 40 % y de vuelta a «sin barra» con `available`.
Future<void> _expectOverlayRoundTrip(
  WidgetTester tester,
  ProviderContainer container,
  String trackId,
  String variantKey,
) async {
  expect(find.byType(DownloadProgressBar), findsNothing);

  _putDownloading(container, trackId, variantKey);
  await tester.pump();
  final DownloadProgressBar bar = tester
      .widgetList<DownloadProgressBar>(find.byType(DownloadProgressBar))
      .first;
  expect(bar.fraction, closeTo(0.4, 1e-9));

  _putAvailable(container, trackId, variantKey);
  await tester.pump();
  expect(find.byType(DownloadProgressBar), findsNothing);
}

void _setView(WidgetTester tester, MeloraShell shell) {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

ThemeData _theme(MeloraShell shell) =>
    shell == MeloraShell.desktop ? MeloraTheme.desktop() : MeloraTheme.mobile();

Future<ProviderContainer> _pumpAlbum(
  WidgetTester tester,
  MeloraShell shell, {
  int cancelledCount = 0,
}) async {
  FakeSignedInSession.userId = 'user-a';
  _setView(tester, shell);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...storeHasAuthority,
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        albumPollSchedulerProvider.overrideWithValue(
          ManualPollScheduler().call,
        ),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(
            getAlbumHandler:
                ({required String baseUrl, required String albumId}) async =>
                    AlbumDetailSuccess(
                      buildAlbumDetailResponse(
                        id: 'album-A',
                        availability: Availability.notAvailable,
                        cancelledCount: cancelledCount,
                      ),
                    ),
          ),
        ),
      ],
      child: MaterialApp(
        theme: _theme(shell),
        home: const CatalogAlbumScreen(albumId: 'album-A'),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(
    tester.element(find.byType(CatalogAlbumScreen)),
  );
}

class _FixedHistory extends HistoryController {
  _FixedHistory(this.initial);

  final HistoryState initial;

  @override
  HistoryState build() => initial;

  @override
  Future<void> reload() async {}
}

Future<ProviderContainer> _pumpHistory(WidgetTester tester) async {
  _setView(tester, MeloraShell.mobile);
  final HistoryEntry entry = HistoryEntry(
    listenId: 'l-1',
    playedAt: DateTime.now().toUtc(),
    item: trackListItemFromResponse(
      TrackListItemResponse.fromJson(localTrackRowFixture()),
    ),
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...storeHasAuthority,
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        historyControllerProvider.overrideWith(
          () => _FixedHistory(
            HistoryState(hasLoaded: true, entries: <HistoryEntry>[entry]),
          ),
        ),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const HistoryScreen(),
      ),
    ),
  );
  await tester.pump();
  return ProviderScope.containerOf(tester.element(find.byType(HistoryScreen)));
}

Future<ProviderContainer> _pumpPlaylist(WidgetTester tester) async {
  FakeSignedInSession.userId = 'user-a';
  _setView(tester, MeloraShell.mobile);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        ...storeHasAuthority,
        ...quietDownloadsSync,
        platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        playlistsRepositoryProvider.overrideWithValue(
          PlaylistWithDuplicateServer(),
        ),
        playlistViewSortStoreProvider.overrideWithValue(
          FakePlaylistViewSortStore(),
        ),
        downloadTickSchedulerProvider.overrideWithValue((_, _) => () {}),
        albumPollSchedulerProvider.overrideWithValue(
          ManualPollScheduler().call,
        ),
      ],
      child: MaterialApp(
        theme: MeloraTheme.mobile(),
        home: const PlaylistScreen(playlistId: 'pl-1'),
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(tester.element(find.byType(PlaylistScreen)));
}

void main() {
  testWidgets('el álbum conserva el resumen del servidor (cancelled)', (
    WidgetTester tester,
  ) async {
    await _pumpAlbum(tester, MeloraShell.mobile, cancelledCount: 2);

    // `HeroHeader` (que pinta «N cancelled») no la usa ninguna pantalla de
    // detalle todavía: lo observable es el resumen que llega al andamio.
    expect(
      tester
          .widget<DetailScaffold>(find.byType(DetailScaffold))
          .list
          .summary
          .cancelled,
      2,
    );
  });

  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('${shell.name}: el álbum de catálogo superpone el almacén', (
      WidgetTester tester,
    ) async {
      final ProviderContainer container = await _pumpAlbum(tester, shell);
      expect(find.text('Test Track'), findsOneWidget);
      await _expectOverlayRoundTrip(
        tester,
        container,
        'track-1',
        'variant-key-1',
      );
    });
  }

  testWidgets('el historial superpone el almacén', (WidgetTester tester) async {
    final ProviderContainer container = await _pumpHistory(tester);
    expect(find.text('Thunderstruck'), findsOneWidget);
    await _expectOverlayRoundTrip(tester, container, 't-1', 'vk-1');
  });

  testWidgets('la playlist superpone el almacén', (WidgetTester tester) async {
    final ProviderContainer container = await _pumpPlaylist(tester);
    expect(find.text('Title t2'), findsOneWidget);
    await _expectOverlayRoundTrip(tester, container, 't2', 'vk-t2');
  });
}
