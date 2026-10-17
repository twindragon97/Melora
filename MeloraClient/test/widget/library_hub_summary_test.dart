// M10 C12: contadores del hub móvil y cifra de «liked» del perfil salen del
// resumen del servidor; «Recently added» mezcla álbumes guardados, artistas
// seguidos y playlists creadas por fecha entre tipos, sin canciones sueltas.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';
import 'package:melora_client/features/profile/profile_screen.dart';
import 'package:melora_client/features/settings/desktop_settings_screen.dart';
import 'package:melora_client/state/external_library_controller.dart';
import 'package:melora_client/state/library_recently_added.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/album_card.dart';
import 'package:melora_client/ui/artist_card.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/playlist_card.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_playlists_repository.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

SavedAlbumEntry _album(String id, String title, int day) => SavedAlbumEntry(
  savedAt: DateTime.utc(2026, 10, day),
  album: SavedAlbum(
    id: id,
    title: title,
    releaseDate: null,
    releaseType: 'album',
    totalTracks: null,
    artwork: null,
    primaryArtist: const LibraryArtistRef(id: 'ar', name: 'Some artist'),
  ),
);

FollowedArtistEntry _artist(String id, String name, int day) =>
    FollowedArtistEntry(
      followedAt: DateTime.utc(2026, 10, day),
      artist: FollowedArtist(id: id, name: name, artwork: null),
      albumCount: 2,
    );

PlaylistSummary _playlist(String id, String name, int day) => PlaylistSummary(
  id: id,
  name: name,
  description: null,
  trackCount: 5,
  createdAt: DateTime.utc(2026, 10, day),
  updatedAt: DateTime.utc(2026, 10, 30),
  revision: 1,
);

class _SeededPlaylists extends PlaylistsController {
  _SeededPlaylists(this._playlists);

  final List<PlaylistSummary> _playlists;

  @override
  PlaylistsState build() =>
      PlaylistsState(playlists: _playlists, hasLoaded: true);

  @override
  Future<void> reload() async {}
}

/// Como el doble habitual, pero el borrado sale bien.
class _DeletingPlaylistsRepository extends FakePlaylistsRepository {
  @override
  Future<PlaylistsResult<void>> delete({
    required String baseUrl,
    required String playlistId,
  }) async => const PlaylistsSuccess<void>(null);
}

List<Override> _overrides(
  MeloraShell shell,
  FakeLibrarySavesRepository server,
  List<PlaylistSummary> playlists, {
  PlaylistsRepository? playlistsRepository,
}) => [
  platformOverrideProvider.overrideWithValue(shell),
  sessionControllerProvider.overrideWith(FakeSignedInSession.new),
  playbackSchedulerProvider.overrideWithValue((_, _) {}),
  toastSchedulerProvider.overrideWithValue((_, _) {}),
  librarySavesRepositoryProvider.overrideWithValue(server),
  likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
  savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
  followedArtistsViewStoreProvider.overrideWithValue(
    FakeFollowedArtistsViewStore(),
  ),
  listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
  albumPollSchedulerProvider.overrideWithValue(ManualPollScheduler().call),
  playlistsControllerProvider.overrideWith(() => _SeededPlaylists(playlists)),
  playlistsRepositoryProvider.overrideWithValue(
    playlistsRepository ?? FakePlaylistsRepository(),
  ),
  catalogRepositoryProvider.overrideWithValue(
    FakeCatalogRepository(
      getAlbumHandler:
          ({required String baseUrl, required String albumId}) async =>
              AlbumDetailSuccess(buildAlbumDetailResponse(id: albumId)),
      getArtistHandler:
          ({required String baseUrl, required String artistId}) async =>
              ArtistDetailSuccess(
                ArtistDetailResponse(
                  id: artistId,
                  name: 'Opened artist page',
                  albums: const <AlbumSummaryResponse>[],
                ),
              ),
    ),
  ),
];

Future<void> _pumpHub(
  WidgetTester tester,
  FakeLibrarySavesRepository server, {
  List<PlaylistSummary> playlists = const <PlaylistSummary>[],
  PlaylistsRepository? playlistsRepository,
}) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => const LibraryHubScreen()),
      GoRoute(
        path: Routes.catalogAlbumPattern,
        builder: (_, GoRouterState state) =>
            CatalogAlbumScreen(albumId: state.pathParameters['id']!),
      ),
      GoRoute(
        path: Routes.catalogArtistPattern,
        builder: (_, GoRouterState state) =>
            CatalogArtistScreen(artistId: state.pathParameters['id']!),
      ),
      GoRoute(
        path: '/playlist/:id',
        builder: (_, GoRouterState state) =>
            Text('playlist page ${state.pathParameters['id']}'),
      ),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: _overrides(
        MeloraShell.mobile,
        server,
        playlists,
        playlistsRepository: playlistsRepository,
      ),
      child: MaterialApp.router(
        theme: MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

// La esquina de la tarjeta, no la del texto: el texto cae a distinta altura según
// el tipo de tarjeta.
Finder _cardOf(String name) => find.ancestor(
  of: find.text(name),
  matching: find.byWidgetPredicate(
    (Widget w) => w is AlbumCard || w is ArtistCard || w is PlaylistCard,
  ),
);

List<String> _readingOrder(WidgetTester tester, List<String> names) {
  final List<(String, Offset)> found = <(String, Offset)>[
    for (final String name in names)
      if (find.text(name).evaluate().isNotEmpty)
        (name, tester.getTopLeft(_cardOf(name).first)),
  ];
  found.sort(((String, Offset) a, (String, Offset) b) {
    final int byRow = a.$2.dy.compareTo(b.$2.dy);
    return byRow != 0 ? byRow : a.$2.dx.compareTo(b.$2.dx);
  });
  return <String>[for (final (String, Offset) pair in found) pair.$1];
}

LibraryArtistItem _artistItem(FollowedArtistEntry entry) => LibraryArtistItem(
  name: entry.artist.name,
  followedAt: entry.followedAt,
  catalogArtistId: entry.artist.id,
  catalogEntry: entry,
);

void main() {
  group('mixRecentlyAdded', () {
    test('ordena por fecha entre tipos, la más nueva primero', () {
      final List<RecentlyAdded> mix = mixRecentlyAdded(
        albums: <LibraryAlbumItem>[
          CatalogLibraryAlbum(_album('a', 'A', 10)),
          CatalogLibraryAlbum(_album('b', 'B', 4)),
        ],
        artists: <LibraryArtistItem>[_artistItem(_artist('r', 'R', 12))],
        playlists: <PlaylistSummary>[_playlist('p', 'P', 7)],
      );

      expect(mix.map((RecentlyAdded e) => e.addedAt.day), <int>[12, 10, 7, 4]);
      expect(mix[0], isA<RecentlyAddedArtist>());
      expect(mix[1], isA<RecentlyAddedAlbum>());
      expect(mix[2], isA<RecentlyAddedPlaylist>());
    });

    test('respeta el tope', () {
      final List<RecentlyAdded> mix = mixRecentlyAdded(
        albums: <LibraryAlbumItem>[
          for (int day = 1; day <= 9; day++)
            CatalogLibraryAlbum(_album('a$day', 'A$day', day)),
        ],
        artists: const <LibraryArtistItem>[],
        playlists: const <PlaylistSummary>[],
      );

      expect(recentlyAddedLimit, 4);
      expect(mix, hasLength(4));
      expect(mix.first.addedAt.day, 9);
    });
  });

  group('hub móvil', () {
    testWidgets('los contadores salen del resumen, no de las listas', (
      WidgetTester tester,
    ) async {
      await _pumpHub(
        tester,
        FakeLibrarySavesRepository(
          likedTrackIds: <String>{'t1', 't2', 't3'},
          savedAlbumIds: <String>{'a1', 'a2'},
          followedArtistIds: <String>{'r1'},
          playlistCount: 4,
        ),
      );

      expect(find.text(AppStrings.playlistTrackCountLabel(3)), findsOneWidget);
      expect(find.text(AppStrings.libraryPlaylistCount(4)), findsOneWidget);
      expect(find.text(AppStrings.artistAlbumCount(2)), findsOneWidget);
      expect(find.text(AppStrings.libraryArtistCount(1)), findsOneWidget);
    });

    testWidgets('«Recently added» mezcla por fecha entre tipos y sin pistas', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        albumEntries: <SavedAlbumEntry>[
          _album('a1', 'Album ten', 10),
          _album('a2', 'Album four', 4),
        ],
        artistEntries: <FollowedArtistEntry>[
          _artist('r1', 'Artist twelve', 12),
        ],
      );
      await _pumpHub(
        tester,
        server,
        playlists: <PlaylistSummary>[_playlist('p1', 'Playlist seven', 7)],
      );

      expect(
        _readingOrder(tester, const <String>[
          'Artist twelve',
          'Album ten',
          'Playlist seven',
          'Album four',
        ]),
        <String>['Artist twelve', 'Album ten', 'Playlist seven', 'Album four'],
      );
      expect(
        server.calls.where((String call) => call == 'likedTracks'),
        isEmpty,
        reason: 'las canciones sueltas no se piden para esta rejilla',
      );
    });

    testWidgets('tocar cada tarjeta abre su página real', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        albumEntries: <SavedAlbumEntry>[_album('a1', 'Album ten', 10)],
        artistEntries: <FollowedArtistEntry>[
          _artist('r1', 'Artist twelve', 12),
        ],
      );

      Future<void> openAndGoBack(String label) async {
        await tester.tap(find.text(label));
        for (int i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }
      }

      await _pumpHub(
        tester,
        server,
        playlists: <PlaylistSummary>[_playlist('p1', 'Playlist seven', 7)],
      );
      await openAndGoBack('Album ten');
      expect(
        tester
            .widget<CatalogAlbumScreen>(find.byType(CatalogAlbumScreen))
            .albumId,
        'a1',
      );

      await _pumpHub(
        tester,
        server,
        playlists: <PlaylistSummary>[_playlist('p1', 'Playlist seven', 7)],
      );
      await openAndGoBack('Artist twelve');
      expect(
        tester
            .widget<CatalogArtistScreen>(find.byType(CatalogArtistScreen))
            .artistId,
        'r1',
      );

      await _pumpHub(
        tester,
        server,
        playlists: <PlaylistSummary>[_playlist('p1', 'Playlist seven', 7)],
      );
      await openAndGoBack('Playlist seven');
      expect(find.text('playlist page p1'), findsOneWidget);
    });

    testWidgets('al abrir pide el resumen otra vez (D-195)', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository();
      await _pumpHub(tester, server);

      // Una la del controlador al autenticarse y otra la del hub al abrirse.
      expect(
        server.calls.where((String call) => call == 'summary'),
        hasLength(2),
      );
    });

    testWidgets('crear una playlist actualiza el contador del hub', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        playlistCount: 4,
      );
      await _pumpHub(tester, server);
      expect(find.text(AppStrings.libraryPlaylistCount(4)), findsOneWidget);

      server.playlistCount = 5;
      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(LibraryHubScreen)),
      );
      await container
          .read(playlistsControllerProvider.notifier)
          .create(name: 'Fresh');
      for (int i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(find.text(AppStrings.libraryPlaylistCount(5)), findsOneWidget);
    });

    testWidgets('borrar una playlist actualiza el contador del hub', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        playlistCount: 4,
      );
      await _pumpHub(
        tester,
        server,
        playlists: <PlaylistSummary>[_playlist('p1', 'Doomed', 7)],
        playlistsRepository: _DeletingPlaylistsRepository(),
      );
      expect(find.text(AppStrings.libraryPlaylistCount(4)), findsOneWidget);

      server.playlistCount = 3;
      final ProviderContainer container = ProviderScope.containerOf(
        tester.element(find.byType(LibraryHubScreen)),
      );
      await container.read(playlistsControllerProvider.notifier).delete('p1');
      for (int i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(find.text(AppStrings.libraryPlaylistCount(3)), findsOneWidget);
    });

    testWidgets('si fallan las cargas no pinta el vacío sino el error', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository()
        ..failWith = LibrarySavesErrorCode.network;
      await _pumpHub(tester, server);

      expect(find.text(AppStrings.libraryEmptyTitle), findsNothing);
      expect(find.byType(ErrorState), findsOneWidget);
    });

    testWidgets('sin nada guardado sale el vacío del diseño', (
      WidgetTester tester,
    ) async {
      await _pumpHub(tester, FakeLibrarySavesRepository());

      expect(find.text(AppStrings.libraryEmptyTitle), findsOneWidget);
    });
  });

  group('cifra de liked del perfil', () {
    testWidgets('móvil: muestra la del resumen', (WidgetTester tester) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        likedTrackIds: <String>{'t1', 't2', 't3', 't4', 't5', 't6', 't7'},
      );
      FakeSignedInSession.userId = 'user-a';
      tester.view.physicalSize = const Size(412, 4000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: _overrides(
            MeloraShell.mobile,
            server,
            const <PlaylistSummary>[],
          ),
          child: MaterialApp(
            theme: MeloraTheme.mobile(),
            home: const ProfileScreen(),
          ),
        ),
      );
      for (int i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(find.text(AppStrings.profileMeta(2026, 7)), findsOneWidget);
      expect(
        server.calls.where((String call) => call == 'summary'),
        hasLength(2),
        reason: 'al abrir se vuelve a pedir el resumen (D-195)',
      );
    });

    testWidgets('escritorio: muestra la del resumen', (
      WidgetTester tester,
    ) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        likedTrackIds: <String>{'t1', 't2', 't3', 't4', 't5', 't6', 't7'},
      );
      FakeSignedInSession.userId = 'user-a';
      tester.view.physicalSize = const Size(1440, 4000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: _overrides(
            MeloraShell.desktop,
            server,
            const <PlaylistSummary>[],
          ),
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: const DesktopSettingsScreen(),
          ),
        ),
      );
      for (int i = 0; i < 5; i++) {
        await tester.pump(const Duration(milliseconds: 100));
      }

      expect(find.text(AppStrings.profileMeta(2026, 7)), findsOneWidget);
      expect(
        server.calls.where((String call) => call == 'summary'),
        hasLength(2),
        reason: 'al abrir se vuelve a pedir el resumen (D-195)',
      );
    });
  });
}
