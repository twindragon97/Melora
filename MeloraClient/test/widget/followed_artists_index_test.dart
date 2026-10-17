// M10 C11: índice Artists real en las dos shells. Todas las páginas, tarjeta con
// nombre y «N albums» (`album_count` del servidor, D-193), vistas locales
// (recientes / A-Z) recordadas por usuario, dejar de seguir saca al artista,
// vacío, y tocar abre la página real del artista del catálogo.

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
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/external_library_controller.dart';
import 'package:melora_client/state/followed_artists_controller.dart';
import 'package:melora_client/state/followed_artists_view.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';

FollowedArtistEntry _entry(String id, String name, int albumCount) =>
    FollowedArtistEntry(
      followedAt: DateTime.utc(2026, 10, 18),
      artist: FollowedArtist(id: id, name: name, artwork: null),
      albumCount: albumCount,
    );

/// Tres artistas en el orden del servidor (lo último seguido, primero) con
/// mayúsculas mezcladas a propósito.
List<FollowedArtistEntry> _threeArtists() => <FollowedArtistEntry>[
  _entry('r1', 'zed', 3),
  _entry('r2', 'beta', 1),
  _entry('r3', 'Alpha', 12),
];

List<String> _namesInReadingOrder(WidgetTester tester, List<String> names) {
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

List<Override> _overrides(
  MeloraShell shell,
  FakeLibrarySavesRepository server,
  FakeFollowedArtistsViewStore store,
) => [
  platformOverrideProvider.overrideWithValue(shell),
  sessionControllerProvider.overrideWith(FakeSignedInSession.new),
  playbackSchedulerProvider.overrideWithValue((_, _) {}),
  librarySavesRepositoryProvider.overrideWithValue(server),
  likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
  savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
  followedArtistsViewStoreProvider.overrideWithValue(store),
  listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
  albumPollSchedulerProvider.overrideWithValue(ManualPollScheduler().call),
  toastSchedulerProvider.overrideWithValue((_, _) {}),
  catalogRepositoryProvider.overrideWithValue(
    FakeCatalogRepository(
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

Future<ProviderContainer> _pump(
  WidgetTester tester,
  MeloraShell shell,
  FakeLibrarySavesRepository server, {
  FakeFollowedArtistsViewStore? store,
}) async {
  FakeSignedInSession.userId = 'user-a';
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 6000)
      : const Size(412, 6000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final Widget index = shell == MeloraShell.desktop
      ? const DesktopLibraryScreen(tab: DesktopLibraryTab.artists)
      : const LibraryArtistsScreen();
  // Con router: tocar un artista navega de verdad y se comprueba la pantalla
  // de destino, no la cadena de la ruta.
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => index),
      GoRoute(
        path: Routes.catalogArtistPattern,
        builder: (_, GoRouterState state) =>
            CatalogArtistScreen(artistId: state.pathParameters['id']!),
      ),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: _overrides(
        shell,
        server,
        store ?? FakeFollowedArtistsViewStore(),
      ),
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
  group('sortedLibraryArtists', () {
    List<String> ids(FollowedArtistsView view) => <String>[
      for (final LibraryArtistItem item in sortedLibraryArtists(
        <LibraryArtistItem>[
          for (final FollowedArtistEntry entry in _threeArtists())
            LibraryArtistItem(
              name: entry.artist.name,
              followedAt: entry.followedAt,
              catalogArtistId: entry.artist.id,
              catalogEntry: entry,
            ),
        ],
        view,
      ))
        item.catalogArtistId!,
    ];

    test('recientes conserva el orden del servidor', () {
      expect(ids(FollowedArtistsView.recents), <String>['r1', 'r2', 'r3']);
    });

    test('A-Z ordena por nombre sin distinguir mayúsculas', () {
      expect(ids(FollowedArtistsView.name), <String>['r3', 'r2', 'r1']);
    });
  });

  test('la vista se recuerda al reiniciar el controlador', () async {
    FakeSignedInSession.userId = 'user-a';
    final FakeFollowedArtistsViewStore store = FakeFollowedArtistsViewStore();
    ProviderContainer open() {
      final ProviderContainer container = ProviderContainer(
        overrides: [
          sessionControllerProvider.overrideWith(FakeSignedInSession.new),
          followedArtistsViewStoreProvider.overrideWithValue(store),
        ],
      );
      addTearDown(container.dispose);
      return container;
    }

    final ProviderContainer first = open();
    first.read(followedArtistsViewProvider);
    await Future<void>.delayed(Duration.zero);
    first
        .read(followedArtistsViewProvider.notifier)
        .select(FollowedArtistsView.name);
    await Future<void>.delayed(Duration.zero);

    final ProviderContainer second = open();
    second.read(followedArtistsViewProvider);
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);

    expect(second.read(followedArtistsViewProvider), FollowedArtistsView.name);
    expect(store.records.keys, <String>[
      'user-a',
    ], reason: 'una entrada por usuario');
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('carga todas las páginas', (WidgetTester tester) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          artistEntries: <FollowedArtistEntry>[
            for (int i = 0; i < 60; i++) _entry('r$i', 'Artist $i', 2),
          ],
        );
        final ProviderContainer container = await _pump(tester, shell, server);

        expect(
          container.read(followedArtistsControllerProvider).entries,
          hasLength(60),
        );
        expect(
          server.calls.where((String call) => call == 'followedArtists'),
          hasLength(2),
        );
      });

      testWidgets('la tarjeta lleva el nombre y «N albums» del servidor', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          artistEntries: _threeArtists(),
        );
        await _pump(tester, shell, server);

        expect(find.text('zed'), findsOneWidget);
        expect(find.text('3 albums'), findsOneWidget);
        expect(find.text('1 album'), findsOneWidget);
        expect(find.text('12 albums'), findsOneWidget);
      });

      testWidgets('A-Z reordena sin cambiar lo recibido', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          artistEntries: _threeArtists(),
        );
        await _pump(tester, shell, server);
        const List<String> names = <String>['zed', 'beta', 'Alpha'];

        expect(
          _namesInReadingOrder(tester, names),
          <String>['zed', 'beta', 'Alpha'],
          reason: 'recientes: el orden del servidor',
        );

        // Con la tipografía de pruebas el chip queda fuera del ancho de 142 px
        // del selector (que se desplaza en horizontal): se acerca antes de pulsar.
        await tester.ensureVisible(find.text(AppStrings.sortAlphabetical));
        await tester.tap(find.text(AppStrings.sortAlphabetical));
        await tester.pump();

        expect(_namesInReadingOrder(tester, names), <String>[
          'Alpha',
          'beta',
          'zed',
        ]);
      });

      testWidgets('tocar un artista abre su página real del catálogo', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          artistEntries: <FollowedArtistEntry>[_entry('r1', 'zed', 3)],
        );
        await _pump(tester, shell, server);

        await tester.tap(find.text('zed'));
        for (int i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }

        final Finder screen = find.byType(CatalogArtistScreen);
        expect(screen, findsOneWidget);
        expect(tester.widget<CatalogArtistScreen>(screen).artistId, 'r1');
        expect(find.text('Opened artist page'), findsWidgets);
      });

      testWidgets('dejar de seguir saca al artista de la lista', (
        WidgetTester tester,
      ) async {
        final FakeLibrarySavesRepository server = FakeLibrarySavesRepository(
          followedArtistIds: <String>{'r1', 'r2'},
          artistEntries: <FollowedArtistEntry>[
            _entry('r1', 'zed', 3),
            _entry('r2', 'beta', 1),
          ],
        );
        final ProviderContainer container = await _pump(tester, shell, server);
        expect(find.text('zed'), findsOneWidget);

        await container
            .read(librarySavesControllerProvider.notifier)
            .unfollowArtist('r1');
        await tester.pump();

        expect(find.text('zed'), findsNothing);
        expect(find.text('beta'), findsOneWidget);
      });

      testWidgets('sin artistas seguidos sale el vacío', (
        WidgetTester tester,
      ) async {
        await _pump(tester, shell, FakeLibrarySavesRepository());

        expect(find.text(AppStrings.artistsEmpty), findsOneWidget);
      });
    });
  }
}
