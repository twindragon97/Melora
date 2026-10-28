// M10 C21: Library → Artists / Albums y el hub móvil con las listas externas
// fusionadas (`m10-external-library.md` §7.5, §7.13, D-205), en las dos shells.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';

class _NoPlaylists extends PlaylistsController {
  @override
  PlaylistsState build() => const PlaylistsState(hasLoaded: true);

  @override
  Future<void> reload() async {}
}

FollowedArtistEntry _catalogArtist(String id, String name, int day) =>
    FollowedArtistEntry(
      followedAt: DateTime.utc(2026, 10, day),
      artist: FollowedArtist(id: id, name: name, artwork: null),
      albumCount: 3,
    );

ExternalFollowedArtistEntry _externalArtist(
  String browseId,
  String name,
  int day, {
  String? catalogArtistId,
}) => ExternalFollowedArtistEntry(
  followedAt: DateTime.utc(2026, 10, day),
  artist: ExternalFollowedArtist(
    provider: 'youtube_music',
    browseId: browseId,
    name: name,
    catalogArtistId: catalogArtistId,
  ),
);

SavedAlbumEntry _catalogAlbum(
  String id,
  String title,
  int day, {
  String? browseId,
  String artistName = 'Some artist',
}) => SavedAlbumEntry(
  savedAt: DateTime.utc(2026, 10, day),
  album: SavedAlbum(
    id: id,
    title: title,
    releaseDate: null,
    releaseType: 'album',
    totalTracks: null,
    artwork: null,
    primaryArtist: LibraryArtistRef(id: 'ar', name: artistName),
    browseId: browseId,
  ),
);

/// Catálogo: Zed (c1). Externo sin pareja: Ext Band (UC1). Pareja: Paired (c2)
/// con su externo UC2, que lleva otro nombre para ver que manda el del catálogo.
FakeLibrarySavesRepository _artistsServer() {
  return FakeLibrarySavesRepository(
      artistEntries: <FollowedArtistEntry>[
        _catalogArtist('c1', 'Zed', 10),
        _catalogArtist('c2', 'Paired', 8),
      ],
    )
    ..externalArtistEntries = <ExternalFollowedArtistEntry>[
      _externalArtist('UC1', 'Ext Band', 12),
      _externalArtist('UC2', 'Provider Name', 9, catalogArtistId: 'c2'),
    ];
}

FakeLibrarySavesRepository _albumsServer() {
  return FakeLibrarySavesRepository(
    albumEntries: <SavedAlbumEntry>[
      _catalogAlbum('a1', 'Cat Album', 10),
      // Copias de álbumes de YouTube Music: llevan `browse_id`.
      _catalogAlbum(
        'a2',
        'Ext Album',
        12,
        browseId: 'MP1',
        artistName: 'Ext Artist',
      ),
      _catalogAlbum(
        'a3',
        'Nameless Album',
        11,
        browseId: 'MP2',
        artistName: 'Zzz Artist',
      ),
    ],
  );
}

Future<void> _pump(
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
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => home),
      GoRoute(
        path: Routes.albumPagePattern,
        builder: (_, GoRouterState state) =>
            Text('album ${state.pathParameters['ref']}'),
      ),
      for (final (String, String) page in <(String, String)>[
        (Routes.catalogArtistPattern, 'catalog artist'),
        (Routes.externalArtistPattern, 'external artist'),
      ])
        GoRoute(
          path: page.$1,
          builder: (_, GoRouterState state) =>
              Text('${page.$2} ${state.pathParameters['id']}'),
        ),
    ],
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
}

Widget _artistsIndex(MeloraShell shell) => shell == MeloraShell.desktop
    ? const DesktopLibraryScreen(tab: DesktopLibraryTab.artists)
    : const LibraryArtistsScreen();

Widget _albumsIndex(MeloraShell shell) => shell == MeloraShell.desktop
    ? const DesktopLibraryScreen(tab: DesktopLibraryTab.albums)
    : const LibraryAlbumsScreen();

List<String> _readingOrder(WidgetTester tester, List<String> names) {
  final List<(String, Offset)> found = <(String, Offset)>[
    for (final String name in names)
      if (find.text(name).evaluate().isNotEmpty)
        (name, tester.getTopLeft(find.text(name).first)),
  ];
  found.sort(((String, Offset) a, (String, Offset) b) {
    final int byRow = a.$2.dy.compareTo(b.$2.dy);
    return byRow != 0 ? byRow : a.$2.dx.compareTo(b.$2.dx);
  });
  return <String>[for (final (String, Offset) pair in found) pair.$1];
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('Artists: externo sin pareja dice «Artist» y abre la página '
          'viva; la pareja usa el nombre del catálogo', (tester) async {
        await _pump(tester, shell, _artistsServer(), _artistsIndex(shell));

        expect(find.text('Ext Band'), findsOneWidget);
        expect(find.text(AppStrings.detailKindArtist), findsOneWidget);
        expect(find.text(AppStrings.artistAlbumCount(3)), findsNWidgets(2));
        expect(find.text('Provider Name'), findsNothing);
        expect(find.text('Paired'), findsOneWidget);

        await tester.tap(find.text('Ext Band'));
        await tester.pumpAndSettle();
        expect(find.text('external artist UC1'), findsOneWidget);
      });

      testWidgets('Artists: la pareja abre la página viva y el del catálogo '
          'sin pareja, la del catálogo', (tester) async {
        await _pump(tester, shell, _artistsServer(), _artistsIndex(shell));
        await tester.tap(find.text('Paired'));
        await tester.pumpAndSettle();
        expect(find.text('external artist UC2'), findsOneWidget);

        await _pump(tester, shell, _artistsServer(), _artistsIndex(shell));
        await tester.tap(find.text('Zed'));
        await tester.pumpAndSettle();
        expect(find.text('catalog artist c1'), findsOneWidget);
      });

      testWidgets(
        'Artists: recientes por fecha y A-Z sobre la lista fusionada',
        (tester) async {
          await _pump(tester, shell, _artistsServer(), _artistsIndex(shell));
          const List<String> names = <String>['Zed', 'Paired', 'Ext Band'];

          // Ext Band (12), Zed (10), Paired (9 y 8: gana el externo, más nuevo).
          expect(_readingOrder(tester, names), <String>[
            'Ext Band',
            'Zed',
            'Paired',
          ]);

          await tester.ensureVisible(find.text(AppStrings.sortAlphabetical));
          await tester.tap(find.text(AppStrings.sortAlphabetical));
          await tester.pump();
          await tester.pump();
          expect(_readingOrder(tester, names), <String>[
            'Ext Band',
            'Paired',
            'Zed',
          ]);
        },
      );

      testWidgets('Albums: la copia con browse_id muestra su artista, abre la '
          'página viva y se ordena por fecha y por artista', (tester) async {
        final FakeLibrarySavesRepository server = _albumsServer();
        await _pump(tester, shell, server, _albumsIndex(shell));
        const List<String> titles = <String>[
          'Cat Album',
          'Ext Album',
          'Nameless Album',
        ];

        expect(find.text('Ext Artist'), findsOneWidget);
        expect(_readingOrder(tester, titles), <String>[
          'Ext Album',
          'Nameless Album',
          'Cat Album',
        ]);

        await tester.ensureVisible(find.text(AppStrings.sortByArtist));
        await tester.tap(find.text(AppStrings.sortByArtist));
        await tester.pump();
        await tester.pump();
        // Ext Artist < Some artist < Zzz Artist.
        expect(_readingOrder(tester, titles), <String>[
          'Ext Album',
          'Cat Album',
          'Nameless Album',
        ]);

        await tester.tap(find.text('Ext Album'));
        await tester.pumpAndSettle();
        expect(find.text('album ytm:MP1'), findsOneWidget);
      });

      testWidgets(
        'Albums: con browse_id abre la página externa; sin él, la del '
        'catálogo; y la copia sale una sola vez',
        (tester) async {
          final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
            albumEntries: <SavedAlbumEntry>[
              _catalogAlbum('a1', 'Plain Album', 10),
              _catalogAlbum('a2', 'Copy Album', 11, browseId: 'MPREb_copy'),
            ],
          );
          await _pump(tester, shell, server, _albumsIndex(shell));

          expect(find.text('Copy Album'), findsOneWidget);

          await tester.tap(find.text('Copy Album'));
          await tester.pumpAndSettle();
          expect(find.text('album ytm:MPREb_copy'), findsOneWidget);

          await _pump(tester, shell, server, _albumsIndex(shell));
          await tester.tap(find.text('Plain Album'));
          await tester.pumpAndSettle();
          expect(find.text('album a1'), findsOneWidget);
        },
      );

      testWidgets('abrir Artists pide también la lista externa', (
        tester,
      ) async {
        final FakeLibrarySavesRepository artists = _artistsServer();
        await _pump(tester, shell, artists, _artistsIndex(shell));
        expect(artists.calls, contains('followedArtists'));
        expect(artists.calls, contains('followedExternalArtists'));
      });

      testWidgets('abrir Albums pide una sola lista, la de guardados, y '
          'enseña las copias', (tester) async {
        final FakeLibrarySavesRepository albums = _albumsServer();
        await _pump(tester, shell, albums, _albumsIndex(shell));

        expect(
          albums.calls.where((String call) => call == 'savedAlbums'),
          hasLength(1),
        );
        expect(
          albums.calls.where((String call) => call.startsWith('saved')),
          everyElement('savedAlbums'),
        );
        expect(find.text('Ext Album'), findsOneWidget);
        expect(find.text('Cat Album'), findsOneWidget);
      });
    });
  }

  group('hub móvil', () {
    testWidgets('los contadores del hub cuentan las copias guardadas y los artistas seguidos, del catálogo o externos', (tester) async {
      final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
        savedAlbumIds: <String>{'a1'},
        followedArtistIds: <String>{'c1', 'c2'},
      );
      server.savedExternalBrowseIds.addAll(<String>['MP1', 'MP2']);
      server.followedExternalBrowseIds.add('UC1');
      await _pump(tester, MeloraShell.mobile, server, const LibraryHubScreen());

      expect(find.text(AppStrings.artistAlbumCount(3)), findsOneWidget);
      expect(find.text(AppStrings.libraryArtistCount(3)), findsOneWidget);
    });

    testWidgets('abrir el hub pide sólo la lista de guardados', (tester) async {
      final FakeLibrarySavesRepository server = _albumsServer();
      await _pump(tester, MeloraShell.mobile, server, const LibraryHubScreen());

      expect(
        server.calls.where((String call) => call == 'savedAlbums'),
        hasLength(1),
      );
      expect(
        server.calls.where((String call) => call.startsWith('saved')),
        everyElement('savedAlbums'),
      );
      expect(find.text('Ext Album'), findsOneWidget);
    });

    testWidgets(
      'Recently added mezcla copias y artistas por su fecha y sigue en 4',
      (tester) async {
        final FakeLibrarySavesRepository server = _albumsServer()
          ..artistEntries = <FollowedArtistEntry>[
            _catalogArtist('c1', 'Zed', 1),
            _catalogArtist('c3', 'Old One', 2),
          ]
          ..externalArtistEntries = <ExternalFollowedArtistEntry>[
            _externalArtist('UC1', 'Ext Band', 13),
          ];
        await _pump(
          tester,
          MeloraShell.mobile,
          server,
          const LibraryHubScreen(),
        );

        // Por fecha: Ext Band (13), Ext Album (12), Nameless (11), Cat Album (10).
        expect(find.text('Ext Band'), findsOneWidget);
        expect(find.text('Ext Album'), findsOneWidget);
        expect(find.text('Nameless Album'), findsOneWidget);
        expect(find.text('Cat Album'), findsOneWidget);
        expect(find.text('Zed'), findsNothing);
        expect(find.text('Old One'), findsNothing);

        await tester.tap(find.text('Ext Album'));
        await tester.pumpAndSettle();
        expect(find.text('album ytm:MP1'), findsOneWidget);
      },
    );
  });
}
