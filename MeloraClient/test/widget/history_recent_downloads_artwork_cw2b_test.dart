// M27 CW2b (m27-artwork §3.1, R-H3): carátulas reales en el historial, en
// "Recently played" y en Downloads. Los controladores y el almacén de
// descargas funden los `artwork` de cada respuesta en el ArtworkStore, y las
// filas se pintan con ArtworkImage.server; sin `artwork` quedan las
// iniciales de siempre. Los dobles devuelven objetos `artwork`: el servidor
// los añade en S8b y S9c.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/downloads_repository.dart';
import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/history_repository.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/downloads/desktop_downloads_screen.dart';
import 'package:melora_client/features/downloads/downloads_screen.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/download_sync_store.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/realtime_channel_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/state/server_downloads_controller.dart';
import 'package:melora_client/state/import_sync.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';

import '../support/fake_library_saves_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/inert_import_sync.dart';
import '../support/playlist_download_fakes.dart' show ManualPollScheduler;
import '../support/realtime_fakes.dart' show StoppedRealtimeChannel;
import '../support/search_screen_fixtures.dart';

const String _historyArt = '11111111-2222-3333-4444-666666666661';
const String _albumArt = '11111111-2222-3333-4444-666666666662';
const String _artistArt = '11111111-2222-3333-4444-666666666663';
const String _downloadArt = '11111111-2222-3333-4444-666666666664';

ServerArtwork _artwork(String id, {String ticket = 't'}) => ServerArtwork(
  artworkId: id,
  state: ServerArtworkState.pending,
  blurhash: 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  urlTemplate: '/api/v1/media/artwork/$id/{profile}?ticket=$ticket',
);

Map<String, dynamic> _artworkJson(String id) => <String, dynamic>{
  'artwork_id': id,
  'state': 'pending',
  'blurhash': 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  'url': '/api/v1/media/artwork/$id/{profile}?ticket=t',
  'expires_at': null,
};

Finder _serverCover(String id) => find.byWidgetPredicate(
  (Widget w) => w is ArtworkImage && w.artwork == null && w.artworkId == id,
);

// ---------------------------------------------------------------- historial

HistoryItemResponse _historyItem(String listenId, {String? artworkId}) {
  final Map<String, dynamic> json = localTrackRowFixture();
  json['item_id'] = listenId;
  final Map<String, dynamic> track = json['track'] as Map<String, dynamic>;
  track['id'] = 'track-$listenId';
  track['artwork'] = artworkId == null ? null : _artworkJson(artworkId);
  return HistoryItemResponse(
    listenId: listenId,
    playedAt: DateTime.now().toUtc(),
    row: TrackListItemResponse.fromJson(json),
  );
}

class _FakeHistoryRepository implements HistoryRepository {
  @override
  Future<HistoryResult> fetchPage({
    required String baseUrl,
    String? cursor,
  }) async => HistorySuccess(
    HistoryPageResponse(
      items: <HistoryItemResponse>[
        _historyItem('l-1', artworkId: _historyArt),
        _historyItem('l-2'),
      ],
      nextCursor: null,
    ),
  );
}

// ------------------------------------------------------------ recently played

class _FakeRecentlyPlayedRepository implements RecentlyPlayedRepository {
  @override
  Future<RecentlyPlayedResult> fetch({required String baseUrl}) async =>
      RecentlyPlayedSuccess(<RecentContext>[
        RecentContext(
          kind: RecentContextKind.album,
          id: 'al-1',
          title: 'Midnight Atlas',
          artistName: 'Nova Reyes',
          lastPlayedAt: DateTime.utc(2026, 10, 16),
          artwork: _artwork(_albumArt),
        ),
        RecentContext(
          kind: RecentContextKind.artist,
          id: 'ar-1',
          title: 'Nova Reyes',
          lastPlayedAt: DateTime.utc(2026, 10, 15),
          artwork: _artwork(_artistArt),
        ),
        RecentContext(
          kind: RecentContextKind.album,
          id: 'al-2',
          title: 'Sin Portada',
          lastPlayedAt: DateTime.utc(2026, 10, 14),
        ),
      ]);
}

class _FixedRecentlyPlayed extends RecentlyPlayedController {
  _FixedRecentlyPlayed(this.items);

  final List<RecentContext> items;

  @override
  RecentlyPlayedState build() => RecentlyPlayedState(items: items);

  @override
  Future<void> refresh() async {}
}

Future<void> _pumpHome(
  WidgetTester tester,
  MeloraShell shell,
  List<RecentContext> items,
) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => shell == MeloraShell.mobile
            ? const HomeScreen()
            : const Scaffold(body: DesktopHomeScreen()),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        recentlyPlayedControllerProvider.overrideWith(
          () => _FixedRecentlyPlayed(items),
        ),
      ],
      child: MaterialApp.router(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
}

// ---------------------------------------------------------------- descargas

int _externalCounter = 0;

DownloadListRow _downloadRow(String title, {ServerArtwork? artwork}) =>
    DownloadListRow(
      jobId: null,
      trackId: null,
      variantKey: null,
      state: 'queued',
      rowState: DownloadRowState.queued,
      phase: null,
      bytesDone: null,
      bytesTotal: null,
      percent: null,
      speedBps: null,
      etaS: null,
      failureReason: null,
      failureClass: null,
      resolutionId: null,
      externalVideoId: 'ext-${_externalCounter++}',
      displaySnapshot: DownloadDisplaySnapshot(
        title: title,
        artists: const <String>['Some Artist'],
        durationMs: 215000,
        thumbnail: null,
        artwork: artwork,
      ),
    );

class _FakeDownloads implements DownloadRowsRepository {
  _FakeDownloads(this.rows);

  final List<DownloadListRow> rows;

  @override
  Future<DownloadListResult> listDownloadRows({
    required String baseUrl,
  }) async => DownloadListSuccess(
    DownloadListResponse(
      items: const <DownloadInfoResponse>[],
      rows: rows,
      version: 1,
    ),
  );

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async => const DownloadSummarySuccess(DownloadRowsSummary());
}

void main() {
  setUp(() => FakeSignedInSession.userId = 'user-a');

  testWidgets('historial: la pista con artwork llega al almacen y la fila '
      'pinta .server; la otra no mete nada', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(412, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          importSyncProvider.overrideWith(InertImportSync.new),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          toastSchedulerProvider.overrideWithValue((_, _) {}),
          historyRepositoryProvider.overrideWithValue(_FakeHistoryRepository()),
          librarySavesRepositoryProvider.overrideWithValue(
            FakeLibrarySavesRepository(),
          ),
          listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const HistoryScreen(),
        ),
      ),
    );
    for (int i = 0; i < 10; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }

    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(MaterialApp)),
    );
    final Map<String, ServerArtwork> store = container.read(
      artworkStoreProvider,
    );
    expect(store.keys, <String>[_historyArt]);
    expect(_serverCover(_historyArt), findsOneWidget);
    // CWf: la fila sin artwork no lleva id (ni el de su pista) y pinta
    // iniciales.
    expect(_serverCover('track-l-2'), findsNothing);
  });

  test('recently played: el controlador funde las portadas de album y '
      'artista, y el parser las lee', () async {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        importSyncProvider.overrideWith(InertImportSync.new),
        recentlyPlayedRepositoryProvider.overrideWithValue(
          _FakeRecentlyPlayedRepository(),
        ),
      ],
    );
    addTearDown(container.dispose);

    container.read(recentlyPlayedControllerProvider);
    await container.read(recentlyPlayedControllerProvider.notifier).refresh();
    await Future<void>.delayed(Duration.zero);

    expect(container.read(artworkStoreProvider).keys.toSet(), <String>{
      _albumArt,
      _artistArt,
    });

    final List<RecentContext> parsed = parseRecentlyPlayed(<String, dynamic>{
      'items': <dynamic>[
        <String, dynamic>{
          'kind': 'album',
          'last_played_at': '2026-10-16T12:00:00Z',
          'album': <String, dynamic>{
            'id': 'al-1',
            'title': 'Midnight Atlas',
            'artwork': _artworkJson(_albumArt),
          },
        },
        <String, dynamic>{
          'kind': 'artist',
          'last_played_at': '2026-10-16T12:00:00Z',
          'artist': <String, dynamic>{'id': 'ar-1', 'name': 'Nova Reyes'},
        },
      ],
    });
    expect(parsed[0].artwork?.artworkId, _albumArt);
    expect(parsed[1].artwork, isNull);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    testWidgets('recently played en ${shell.name}: album y artista con '
        'artwork pintan .server; sin artwork, ninguno', (
      WidgetTester tester,
    ) async {
      final List<RecentContext> items =
          (await _FakeRecentlyPlayedRepository().fetch(baseUrl: 'x')
                  as RecentlyPlayedSuccess)
              .items;
      await _pumpHome(tester, shell, items);

      expect(_serverCover(_albumArt), findsOneWidget);
      expect(_serverCover(_artistArt), findsOneWidget);
      expect(
        find.byWidgetPredicate(
          (Widget w) => w is ArtworkImage && w.artworkId != null,
        ),
        findsNWidgets(2),
      );
    });

    testWidgets('Downloads en ${shell.name}: el artwork del snapshot llega '
        'al almacen y la fila pinta .server; sin artwork, iniciales', (
      WidgetTester tester,
    ) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = shell == MeloraShell.desktop
          ? const Size(1500, 3000)
          : const Size(800, 3000);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            sessionControllerProvider.overrideWith(FakeSignedInSession.new),
            importSyncProvider.overrideWith(InertImportSync.new),
            downloadRowsRepositoryProvider.overrideWithValue(
              _FakeDownloads(<DownloadListRow>[
                _downloadRow('Con Portada', artwork: _artwork(_downloadArt)),
                _downloadRow('Sin Portada'),
              ]),
            ),
            serverDownloadsPollSchedulerProvider.overrideWithValue(
              ManualPollScheduler().call,
            ),
            platformOverrideProvider.overrideWithValue(shell),
            toastSchedulerProvider.overrideWithValue((_, _) {}),
            realtimeChannelControllerProvider.overrideWith(
              StoppedRealtimeChannel.new,
            ),
          ],
          child: MaterialApp(
            theme: shell == MeloraShell.desktop
                ? MeloraTheme.desktop()
                : MeloraTheme.mobile(),
            home: Scaffold(
              body: shell == MeloraShell.desktop
                  ? const DesktopDownloadsScreen()
                  : const DownloadsScreen(),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump();

      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(MaterialApp)),
      );
      expect(container.read(artworkStoreProvider).keys, <String>[_downloadArt]);
      expect(_serverCover(_downloadArt), findsOneWidget);
      expect(
        find.byWidgetPredicate(
          (Widget w) =>
              w is ArtworkImage &&
              w.artworkId == null &&
              w.fallbackText == 'Sin Portada',
        ),
        findsOneWidget,
      );
    });
  }

  test('un delta de descargas que solo cambia el ticket de la URL no es un '
      'cambio de contenido (R-M5)', () {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        importSyncProvider.overrideWith(InertImportSync.new),
        realtimeChannelControllerProvider.overrideWith(
          StoppedRealtimeChannel.new,
        ),
      ],
    );
    addTearDown(container.dispose);
    final DownloadSyncStore store = container.read(
      downloadSyncStoreProvider.notifier,
    );
    final DownloadListRow first = _downloadRow(
      'Song',
      artwork: _artwork(_downloadArt, ticket: 'one'),
    );
    store.applySnapshot(
      version: 1,
      rows: <DownloadListRow>[first],
      summary: const DownloadRowsSummary(),
    );
    final int revision = container
        .read(downloadSyncStoreProvider)
        .structuralRevision;

    store.applySnapshot(
      version: 2,
      rows: <DownloadListRow>[
        DownloadListRow(
          jobId: first.jobId,
          trackId: first.trackId,
          variantKey: first.variantKey,
          state: first.state,
          rowState: first.rowState,
          phase: first.phase,
          bytesDone: first.bytesDone,
          bytesTotal: first.bytesTotal,
          percent: first.percent,
          speedBps: first.speedBps,
          etaS: first.etaS,
          failureReason: first.failureReason,
          failureClass: first.failureClass,
          resolutionId: first.resolutionId,
          externalVideoId: first.externalVideoId,
          displaySnapshot: DownloadDisplaySnapshot(
            title: 'Song',
            artists: const <String>['Some Artist'],
            durationMs: 215000,
            thumbnail: null,
            artwork: _artwork(_downloadArt, ticket: 'two'),
          ),
        ),
      ],
      summary: const DownloadRowsSummary(),
    );

    expect(
      container.read(downloadSyncStoreProvider).structuralRevision,
      revision,
    );
  });
}
