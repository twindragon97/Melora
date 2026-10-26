// M27 CW2a (m27-artwork §3.1, R-H3): carátulas reales en la biblioteca.
// Álbumes guardados y artistas seguidos (catálogo y externos) llegan al
// ArtworkStore y se pintan con ArtworkImage.server; sin `artwork` quedan las
// iniciales de siempre. Las filas de una playlist funden las carátulas de su
// pista. Los dobles devuelven objetos `artwork`: el servidor aún no los manda
// en la biblioteca externa (S9b).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/artwork_store.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/track_row.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_rows.dart';

const String _albumArt = '11111111-2222-3333-4444-555555555551';
const String _artistArt = '11111111-2222-3333-4444-555555555552';
const String _externalArt = '11111111-2222-3333-4444-555555555553';
const String _trackArt = '11111111-2222-3333-4444-555555555554';

ServerArtwork _artwork(String id) => ServerArtwork(
  artworkId: id,
  state: ServerArtworkState.pending,
  blurhash: 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
  urlTemplate: '/api/v1/media/artwork/$id/{profile}?ticket=t',
);

Finder _serverCover(String id) => find.byWidgetPredicate(
  (Widget w) => w is ArtworkImage && w.artwork == null && w.artworkId == id,
);

SavedAlbumEntry _album(String id, String title, {ServerArtwork? artwork}) =>
    SavedAlbumEntry(
      savedAt: DateTime.utc(2026, 10, 18),
      album: SavedAlbum(
        id: id,
        title: title,
        releaseDate: null,
        releaseType: 'album',
        totalTracks: null,
        artwork: artwork,
        primaryArtist: const LibraryArtistRef(id: 'ar', name: 'Some artist'),
      ),
    );

FollowedArtistEntry _artist(String id, String name, {ServerArtwork? artwork}) =>
    FollowedArtistEntry(
      followedAt: DateTime.utc(2026, 10, 18),
      artist: FollowedArtist(id: id, name: name, artwork: artwork),
      albumCount: 3,
    );

class _NoPlaylists extends PlaylistsController {
  @override
  PlaylistsState build() => const PlaylistsState(hasLoaded: true);

  @override
  Future<void> reload() async {}
}

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLibrarySavesRepository server,
  Widget home,
) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[GoRoute(path: '/', builder: (_, _) => home)],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(server),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        savedAlbumsViewStoreProvider.overrideWithValue(
          FakeSavedAlbumsViewStore(),
        ),
        followedArtistsViewStoreProvider.overrideWithValue(
          FakeFollowedArtistsViewStore(),
        ),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        playlistsControllerProvider.overrideWith(_NoPlaylists.new),
      ],
      child: MaterialApp.router(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return ProviderScope.containerOf(tester.element(find.byType(MaterialApp)));
}

class _PlaylistWithArtwork extends FakePlaylistsRepository {
  _PlaylistWithArtwork() : super(seed: [FakePlaylistsRepository.summary('p1')]);

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    final PlaylistEntry plain = buildPlaylistEntry('i1', 't1');
    final TrackResponse track = plain.row.track;
    final PlaylistEntry entry = PlaylistEntry(
      itemId: plain.itemId,
      addedAt: plain.addedAt,
      row: TrackListItemResponse(
        itemId: plain.row.itemId,
        position: plain.row.position,
        track: TrackResponse(
          id: track.id,
          title: track.title,
          artists: track.artists,
          album: null,
          durationMs: track.durationMs,
          isrc: null,
          variant: track.variant,
          variantKey: track.variantKey,
          availability: track.availability,
          artwork: _artwork(_trackArt),
        ),
        userState: plain.row.userState,
        availability: plain.row.availability,
        playbackState: plain.row.playbackState,
        downloadProgress: null,
        pickRef: null,
        failure: null,
        availableActions: plain.row.availableActions,
        assetId: null,
        measuredDurationMs: null,
      ),
    );
    return PlaylistsSuccess<PlaylistDetail>(
      PlaylistDetail(
        summary: FakePlaylistsRepository.summary('p1'),
        totalDurationMs: 180000,
        items: <PlaylistEntry>[entry],
      ),
      revision: 1,
    );
  }
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    final Widget albums = shell == MeloraShell.desktop
        ? const DesktopLibraryScreen(tab: DesktopLibraryTab.albums)
        : const LibraryAlbumsScreen();
    final Widget artists = shell == MeloraShell.desktop
        ? const DesktopLibraryScreen(tab: DesktopLibraryTab.artists)
        : const LibraryArtistsScreen();

    group(shell.name, () {
      testWidgets('un album guardado con artwork llega al almacen y pinta '
          '.server; sin artwork, iniciales', (WidgetTester tester) async {
        final ProviderContainer container = await _pump(
          tester,
          shell,
          FakeLibrarySavesRepository(
            albumEntries: <SavedAlbumEntry>[
              _album('a1', 'Con Portada', artwork: _artwork(_albumArt)),
              _album('a2', 'Sin Portada'),
            ],
          ),
          albums,
        );

        final Map<String, ServerArtwork> store = container.read(
          artworkStoreProvider,
        );
        expect(store.containsKey(_albumArt), isTrue);
        expect(store.length, 1);
        expect(_serverCover(_albumArt), findsOneWidget);
        expect(find.text('SP'), findsWidgets);
      });

      testWidgets('artistas seguidos: catalogo y externo con artwork llegan '
          'al almacen y pintan .server; sin artwork, iniciales', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server =
            FakeLibrarySavesRepository(
                artistEntries: <FollowedArtistEntry>[
                  _artist('c1', 'Zed', artwork: _artwork(_artistArt)),
                  _artist('c2', 'Plain'),
                ],
              )
              ..externalArtistEntries = <ExternalFollowedArtistEntry>[
                ExternalFollowedArtistEntry(
                  followedAt: DateTime.utc(2026, 10, 17),
                  artist: ExternalFollowedArtist(
                    provider: 'youtube_music',
                    browseId: 'UC1',
                    name: 'Ext Band',
                    catalogArtistId: null,
                    artwork: _artwork(_externalArt),
                  ),
                ),
              ];
        final ProviderContainer container = await _pump(
          tester,
          shell,
          server,
          artists,
        );

        final Map<String, ServerArtwork> store = container.read(
          artworkStoreProvider,
        );
        expect(store.containsKey(_artistArt), isTrue);
        expect(store.containsKey(_externalArt), isTrue);
        expect(_serverCover(_artistArt), findsOneWidget);
        expect(_serverCover(_externalArt), findsOneWidget);
        expect(find.text('PL'), findsWidgets);
      });
    });
  }

  testWidgets('una fila de playlist con artwork en su pista llega al almacen '
      'y se pinta con .server', (WidgetTester tester) async {
    FakeSignedInSession.userId = 'user-a';
    final ProviderContainer container = ProviderContainer(
      overrides: [
        sessionControllerProvider.overrideWith(FakeSignedInSession.new),
        playlistsRepositoryProvider.overrideWithValue(_PlaylistWithArtwork()),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
      ],
    );
    addTearDown(container.dispose);

    await container.read(playlistsControllerProvider.notifier).openDetail('p1');

    expect(container.read(artworkStoreProvider).containsKey(_trackArt), isTrue);

    final PlaylistEntry entry = container
        .read(playlistsControllerProvider)
        .details['p1']!
        .detail!
        .items
        .single;
    await tester.pumpWidget(
      UncontrolledProviderScope(
        container: container,
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: Scaffold(
            body: TrackRow(
              item: trackListItemFromResponse(entry.row),
              isNowPlaying: false,
            ),
          ),
        ),
      ),
    );
    await tester.pump();

    expect(_serverCover(_trackArt), findsOneWidget);
  });
}
