// M8 C8: la biblioteca sin atrezo (D-165, D-166). Contadores en 0 y vacíos del
// diseño porque `LibraryState` ya no tiene semilla; History lleva a su
// pantalla real (C6 móvil, C7 escritorio) y Catalogue se queda.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

/// Lista ya cargada y vacía: sin sesión el controlador real se quedaría cargando.
class _LoadedEmptyPlaylists extends PlaylistsController {
  @override
  PlaylistsState build() => const PlaylistsState(hasLoaded: true);

  @override
  Future<void> reload() async {}
}

void main() {
  testWidgets('hub móvil: contadores en 0, vacío del diseño y Catalogue', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(412, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const LibraryHubScreen(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text(AppStrings.playlistTrackCountLabel(0)), findsOneWidget);
    expect(find.text(AppStrings.libraryPlaylistCount(0)), findsOneWidget);
    expect(find.text(AppStrings.artistAlbumCount(0)), findsOneWidget);
    expect(find.text(AppStrings.libraryArtistCount(0)), findsOneWidget);
    expect(find.text(AppStrings.libraryHistorySub), findsOneWidget);
    expect(find.text(AppStrings.libraryEmptyTitle), findsOneWidget);
    expect(find.text(AppStrings.libraryCatalog), findsOneWidget);
  });

  testWidgets('la fila History del hub lleva a la pantalla de historial', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(412, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final GoRouter router = GoRouter(
      routes: <RouteBase>[
        GoRoute(path: '/', builder: (_, _) => const LibraryHubScreen()),
        GoRoute(
          path: Routes.libraryHistory,
          builder: (_, _) => const HistoryScreen(),
        ),
      ],
    );
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
        ],
        child: MaterialApp.router(
          theme: MeloraTheme.mobile(),
          routerConfig: router,
        ),
      ),
    );
    await tester.pumpAndSettle();

    await tester.tap(find.text(AppStrings.libraryHistory));
    // El esqueleto de carga anima sin parar: pumpAndSettle no terminaría.
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.byType(HistoryScreen), findsOneWidget);
  });

  for (final (DesktopLibraryTab tab, String emptyTitle)
      in <(DesktopLibraryTab, String)>[
        (DesktopLibraryTab.liked, AppStrings.likedSongsEmpty),
        (DesktopLibraryTab.playlists, AppStrings.playlistsEmpty),
        (DesktopLibraryTab.albums, AppStrings.albumsEmpty),
        (DesktopLibraryTab.artists, AppStrings.artistsEmpty),
      ]) {
    testWidgets('escritorio: la pestaña ${tab.name} sale vacía de verdad', (
      WidgetTester tester,
    ) async {
      tester.view.physicalSize = const Size(1440, 2000);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(MeloraShell.desktop),
            playlistsControllerProvider.overrideWith(_LoadedEmptyPlaylists.new),
          ],
          child: MaterialApp(
            theme: MeloraTheme.desktop(),
            home: DesktopLibraryScreen(tab: tab),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text(emptyTitle), findsOneWidget);
    });
  }
}
