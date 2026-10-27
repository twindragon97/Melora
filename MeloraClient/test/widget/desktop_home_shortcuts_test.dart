/// C14 (D-190): los accesos de la Home de escritorio son datos reales. El
/// acceso «Liked songs» pinta el contador del resumen (un guion mientras no
/// llega) y abre Liked; los álbumes guardados son los del servidor y abren la
/// página real del álbum; sin guardados no hay tarjetas de álbum.
library;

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
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/catalog/catalog_album_screen.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/state/library_saves_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/artwork_image.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_saved_albums_view_store.dart';

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
      server: const ServerInfo(
        serverName: 'Melora',
        url: 'http://melora.test',
        productId: 'melora',
        apiVersion: 'v1',
        minimumClientVersion: '1.0.0',
        authenticationRequired: true,
        serverVersion: '1.4.0',
        serverFeatures: <String>[],
      ),
    );
  }
}

/// Estado del controlador de guardados ya resuelto: el real sólo pide el
/// resumen al autenticarse, y aquí no hay sesión.
class _SavesWithState extends LibrarySavesController {
  _SavesWithState(this.initial);

  final LibrarySavesState initial;

  @override
  LibrarySavesState build() => initial;

  int summaryReloads = 0;

  @override
  Future<void> reloadSummary() async => summaryReloads++;
}

SavedAlbumEntry _entry(
  String id,
  String title,
  String artist, {
  String? browseId,
}) => SavedAlbumEntry(
      savedAt: DateTime.utc(2026, 10, 1),
      album: SavedAlbum(
        id: id,
        browseId: browseId,
        title: title,
        releaseDate: null,
        releaseType: 'album',
        totalTracks: 10,
        artwork: null,
        primaryArtist: LibraryArtistRef(id: 'ar-$id', name: artist),
      ),
    );

const String _artworkId = '11111111-2222-3333-4444-555555555555';

SavedAlbumEntry _withArtwork(SavedAlbumEntry entry) => SavedAlbumEntry(
  savedAt: entry.savedAt,
  album: SavedAlbum(
    id: entry.album.id,
    title: entry.album.title,
    releaseDate: null,
    releaseType: 'album',
    totalTracks: 10,
    artwork: const ServerArtwork(
      artworkId: _artworkId,
      state: ServerArtworkState.pending,
      blurhash: 'LEHV6nWB2yk8pyo0adR*.7kCMdnj',
      urlTemplate: '/api/v1/media/artwork/x/{profile}?ticket=t',
    ),
    primaryArtist: entry.album.primaryArtist,
  ),
);

Future<void> _pump(
  WidgetTester tester, {
  LibrarySavesState saves = const LibrarySavesState(),
  _SavesWithState? controller,
  List<SavedAlbumEntry> albums = const <SavedAlbumEntry>[],
}) async {
  tester.view.physicalSize = const Size(1400, 3000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => const Scaffold(body: DesktopHomeScreen()),
      ),
      GoRoute(
        path: Routes.libraryLiked,
        builder: (_, _) =>
            const DesktopLibraryScreen(tab: DesktopLibraryTab.liked),
      ),
      GoRoute(
        path: Routes.catalogAlbumPattern,
        builder: (_, GoRouterState s) =>
            CatalogAlbumScreen(albumId: s.pathParameters['id']!),
      ),
      GoRoute(
        path: Routes.externalAlbumPattern,
        builder: (_, GoRouterState s) =>
            Text('external:${s.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  final List<Override> overrides = <Override>[
    platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
    playbackSchedulerProvider.overrideWithValue((_, _) {}),
    sessionControllerProvider.overrideWith(_SessionWithServer.new),
    librarySavesControllerProvider.overrideWith(
      () => controller ?? _SavesWithState(saves),
    ),
    librarySavesRepositoryProvider.overrideWithValue(
      FakeLibrarySavesRepository(albumEntries: albums),
    ),
    likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
    savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
    followedArtistsViewStoreProvider.overrideWithValue(
      FakeFollowedArtistsViewStore(),
    ),
    catalogRepositoryProvider.overrideWithValue(
      FakeCatalogRepository(
        getAlbumHandler:
            ({required String baseUrl, required String albumId}) async =>
                AlbumDetailSuccess(
                  buildAlbumDetailResponse(id: albumId, title: 'Real page'),
                ),
      ),
    ),
  ];
  await tester.pumpWidget(
    ProviderScope(
      overrides: overrides,
      child: MaterialApp.router(
        theme: MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 200));
}

const LibrarySummary _summary = LibrarySummary(
  likedTracks: 42,
  playlists: 0,
  savedAlbums: 2,
  followedArtists: 0,
);

void main() {
  testWidgets('Liked songs muestra el contador del resumen y abre Liked', (
    WidgetTester tester,
  ) async {
    await _pump(tester, saves: const LibrarySavesState(summary: _summary));

    expect(find.text(AppStrings.playlistTrackCountLabel(42)), findsOneWidget);

    await tester.tap(find.text(AppStrings.libraryLikedSongs));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.byType(DesktopLibraryScreen), findsOneWidget);
  });

  testWidgets('al abrir Home pide el resumen (D-195)', (
    WidgetTester tester,
  ) async {
    final _SavesWithState controller = _SavesWithState(
      const LibrarySavesState(),
    );
    await _pump(tester, controller: controller);

    expect(controller.summaryReloads, 1);
  });

  testWidgets('sin resumen el contador es un guion, no un 0', (
    WidgetTester tester,
  ) async {
    await _pump(tester);

    expect(find.text(AppStrings.libraryCountPending), findsOneWidget);
    expect(find.text(AppStrings.playlistTrackCountLabel(0)), findsNothing);
  });

  testWidgets('sin álbumes guardados no hay tarjetas de álbum', (
    WidgetTester tester,
  ) async {
    await _pump(tester, saves: const LibrarySavesState(summary: _summary));

    // Sólo queda el acceso Liked: ni playlists ni álbumes de atrezo.
    expect(find.text(AppStrings.libraryLikedSongs), findsOneWidget);
    expect(find.text('Back in Black'), findsNothing);
    expect(find.text('Master of Puppets'), findsNothing);
  });

  testWidgets('los álbumes guardados reales salen y abren su página', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      albums: <SavedAlbumEntry>[
        _entry('al-1', 'Midnight Atlas', 'Nova Reyes'),
        _entry('al-2', 'Quiet Rooms', 'Ines Vale'),
      ],
    );

    expect(find.text('Midnight Atlas'), findsOneWidget);
    expect(find.text('Nova Reyes'), findsOneWidget);
    expect(find.text('Quiet Rooms'), findsOneWidget);

    await tester.tap(find.text('Midnight Atlas'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.byType(CatalogAlbumScreen), findsOneWidget);
  });

  testWidgets('un guardado con browse_id abre la página externa (D-S1)', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      albums: <SavedAlbumEntry>[
        _entry('al-1', 'Copia YTM', 'Nova Reyes', browseId: 'MPREb_x'),
      ],
    );

    await tester.tap(find.text('Copia YTM'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.text('external:MPREb_x'), findsOneWidget);
    expect(find.byType(CatalogAlbumScreen), findsNothing);
  });

  testWidgets('un álbum quitado desde su página sale de los accesos', (
    WidgetTester tester,
  ) async {
    // El override sale de una escritura real: uno sin lectura ni escritura
    // detrás lo retiraría la primera lectura del servidor (D-195).
    await _pump(
      tester,
      albums: <SavedAlbumEntry>[
        _entry('al-1', 'Midnight Atlas', 'Nova Reyes'),
        _entry('al-2', 'Quiet Rooms', 'Ines Vale'),
      ],
    );
    expect(find.text('Midnight Atlas'), findsOneWidget);

    await ProviderScope.containerOf(tester.element(find.byType(MaterialApp)))
        .read(librarySavesControllerProvider.notifier)
        .unsaveAlbum('al-1');
    await tester.pump();

    expect(find.text('Midnight Atlas'), findsNothing);
    expect(find.text('Quiet Rooms'), findsOneWidget);
  });

  testWidgets('un album guardado con artwork pinta ArtworkImage.server en el '
      'acceso de Home; sin artwork pinta iniciales sin Artwork de maqueta', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      saves: const LibrarySavesState(summary: _summary),
      albums: <SavedAlbumEntry>[
        _withArtwork(_entry('al1', 'Con Portada', 'Abe')),
        _entry('al2', 'Sin Portada', 'Abe'),
      ],
    );

    final Finder server = find.byWidgetPredicate(
      (Widget w) =>
          w is ArtworkImage && w.artwork == null && w.artworkId == _artworkId,
    );
    expect(server, findsOneWidget);
    final Finder withoutArtwork = find.byWidgetPredicate(
      (Widget w) =>
          w is ArtworkImage &&
          w.artwork == null &&
          w.artworkId == null &&
          w.fallbackText == 'Sin Portada',
    );
    expect(withoutArtwork, findsOneWidget);
  });
}
