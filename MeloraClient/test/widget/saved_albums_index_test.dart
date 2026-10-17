// M10 C10: índice Albums real en las dos shells. Todas las páginas, vistas
// locales (recientes / A-Z / por artista) recordadas por usuario, quitar
// «Saved» saca el álbum, vacío, y tocar abre la página real del catálogo.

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
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/external_library_controller.dart';
import 'package:melora_client/state/saved_albums_controller.dart';
import 'package:melora_client/state/saved_albums_view.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

SavedAlbumEntry _entry(String id, String title, String artist) =>
    SavedAlbumEntry(
      savedAt: DateTime.utc(2026, 10, 18),
      album: SavedAlbum(
        id: id,
        title: title,
        releaseDate: null,
        releaseType: 'album',
        totalTracks: null,
        artwork: null,
        primaryArtist: LibraryArtistRef(id: 'artist-$artist', name: artist),
      ),
    );

/// Tres álbumes en el orden del servidor (lo último guardado, primero) con
/// mayúsculas mezcladas a propósito.
List<SavedAlbumEntry> _threeAlbums() => <SavedAlbumEntry>[
  _entry('a1', 'Beta', 'zed'),
  _entry('a2', 'gamma', 'Abe'),
  _entry('a3', 'Alpha', 'abe'),
];

List<String> _titlesInReadingOrder(WidgetTester tester, List<String> titles) {
  final List<(String, Offset)> found = <(String, Offset)>[
    for (final String title in titles)
      if (find.text(title).evaluate().isNotEmpty)
        (title, tester.getTopLeft(find.text(title).first)),
  ];
  found.sort(((String, Offset) a, (String, Offset) b) {
    final int byRow = a.$2.dy.compareTo(b.$2.dy);
    return byRow != 0 ? byRow : a.$2.dx.compareTo(b.$2.dx);
  });
  return <String>[for (final (String, Offset) pair in found) pair.$1];
}

List<Override> _overrides(
  MeloraShell shell,
  FakeLibrarySavesRepository server,
  FakeSavedAlbumsViewStore store,
) => [
  platformOverrideProvider.overrideWithValue(shell),
  sessionControllerProvider.overrideWith(FakeSignedInSession.new),
  playbackSchedulerProvider.overrideWithValue((_, _) {}),
  librarySavesRepositoryProvider.overrideWithValue(server),
  likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
  savedAlbumsViewStoreProvider.overrideWithValue(store),
  listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
  albumPollSchedulerProvider.overrideWithValue(ManualPollScheduler().call),
  catalogRepositoryProvider.overrideWithValue(
    FakeCatalogRepository(
      getAlbumHandler:
          ({required String baseUrl, required String albumId}) async =>
              AlbumDetailSuccess(buildAlbumDetailResponse(id: albumId)),
    ),
  ),
];

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLibrarySavesRepository server, {
  FakeSavedAlbumsViewStore? store,
}) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final Widget index = shell == MeloraShell.desktop
      ? const DesktopLibraryScreen(tab: DesktopLibraryTab.albums)
      : const LibraryAlbumsScreen();
  // Con router: tocar un álbum navega de verdad y se comprueba la pantalla de
  // destino, no la cadena de la ruta.
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => index),
      GoRoute(
        path: Routes.catalogAlbumPattern,
        builder: (_, GoRouterState state) =>
            CatalogAlbumScreen(albumId: state.pathParameters['id']!),
      ),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: _overrides(shell, server, store ?? FakeSavedAlbumsViewStore()),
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

void main() {
  group('sortedLibraryAlbums', () {
    List<String> ids(SavedAlbumsView view) => <String>[
      for (final LibraryAlbumItem item in sortedLibraryAlbums(
        <LibraryAlbumItem>[
          for (final SavedAlbumEntry entry in _threeAlbums())
            CatalogLibraryAlbum(entry),
        ],
        view,
      ))
        (item as CatalogLibraryAlbum).entry.album.id,
    ];

    test('recientes conserva el orden del servidor', () {
      expect(ids(SavedAlbumsView.recents), <String>['a1', 'a2', 'a3']);
    });

    test('A-Z ordena por título sin distinguir mayúsculas', () {
      expect(ids(SavedAlbumsView.title), <String>['a3', 'a1', 'a2']);
    });

    test('por artista ordena por artista y luego por título', () {
      // abe/Abe (Alpha, gamma) antes que zed (Beta); "Alpha" antes que "gamma".
      expect(ids(SavedAlbumsView.artist), <String>['a3', 'a2', 'a1']);
    });
  });

  test('la vista se recuerda al reiniciar el controlador', () async {
    FakeSignedInSession.userId = 'user-a';
    final FakeSavedAlbumsViewStore store = FakeSavedAlbumsViewStore();
    ProviderContainer open() {
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          savedAlbumsViewStoreProvider.overrideWithValue(store),
        ],
      );
      addTearDown(container.dispose);
      return container;
    }

    final ProviderContainer first = open();
    first.read(savedAlbumsViewProvider);
    await Future<void>.delayed(Duration.zero);
    first.read(savedAlbumsViewProvider.notifier).select(SavedAlbumsView.artist);
    await Future<void>.delayed(Duration.zero);

    final ProviderContainer second = open();
    second.read(savedAlbumsViewProvider);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);

    expect(second.read(savedAlbumsViewProvider), SavedAlbumsView.artist);
    expect(store.records.keys, <String>[
      'user-a',
    ], reason: 'una entrada por usuario');
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('carga todas las páginas', (WidgetTester tester) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          albumEntries: <SavedAlbumEntry>[
            for (int i = 0; i < 60; i++) _entry('a$i', 'Title $i', 'Artist'),
          ],
        );
        final ProviderContainer container = await _pump(tester, shell, server);

        expect(
          container.read(savedAlbumsControllerProvider).entries,
          hasLength(60),
        );
        expect(
          server.calls.where((String call) => call == 'savedAlbums'),
          hasLength(2),
        );
      });

      testWidgets('«por artista» ordena por artista y luego por título', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          albumEntries: _threeAlbums(),
        );
        await _pump(tester, shell, server);
        const List<String> titles = <String>['Beta', 'gamma', 'Alpha'];

        expect(
          _titlesInReadingOrder(tester, titles),
          <String>['Beta', 'gamma', 'Alpha'],
          reason: 'recientes: el orden del servidor',
        );

        await tester.tap(find.text(AppStrings.sortByArtist));
        await tester.pump();

        expect(_titlesInReadingOrder(tester, titles), <String>[
          'Alpha',
          'gamma',
          'Beta',
        ]);
      });

      testWidgets('tocar un álbum abre su página real del catálogo', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          albumEntries: <SavedAlbumEntry>[_entry('a1', 'Beta', 'zed')],
        );
        await _pump(tester, shell, server);

        await tester.tap(find.text('Beta'));
        for (int i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }

        final Finder screen = find.byType(CatalogAlbumScreen);
        expect(screen, findsOneWidget);
        expect(tester.widget<CatalogAlbumScreen>(screen).albumId, 'a1');
        expect(find.text('Test Track'), findsOneWidget);
      });

      testWidgets('quitar «Saved» saca el álbum de la lista', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          savedAlbumIds: <String>{'a1', 'a2'},
          albumEntries: <SavedAlbumEntry>[
            _entry('a1', 'Beta', 'zed'),
            _entry('a2', 'gamma', 'Abe'),
          ],
        );
        final ProviderContainer container = await _pump(tester, shell, server);
        expect(find.text('Beta'), findsOneWidget);

        await container
            .read(librarySavesControllerProvider.notifier)
            .unsaveAlbum('a1');
        await tester.pump();

        expect(find.text('Beta'), findsNothing);
        expect(find.text('gamma'), findsOneWidget);
      });

      testWidgets('sin álbumes guardados sale el vacío', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, FakeLibrarySavesRepository());

        expect(find.text(AppStrings.albumsEmpty), findsOneWidget);
      });
    });
  }
}
