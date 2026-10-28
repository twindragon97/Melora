/// D-189: «Catalogue» se retira del hub móvil y de la cabecera de Your Library
/// en escritorio. El catálogo se explora por la búsqueda y por las páginas de
/// artista y álbum; las rutas de esas dos páginas se prueban en
/// `test/navigation/routes_test.dart`.
library;

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_saved_albums_view_store.dart';

// El texto va literal a propósito: la cadena `AppStrings.libraryCatalog` se
// borra con la entrada, y la prueba debe seguir diciendo qué no se ve.
const String _catalogueLabel = 'Catalogue';

List<Override> _overrides(MeloraShell shell) => <Override>[
  platformOverrideProvider.overrideWithValue(shell),
  librarySavesRepositoryProvider.overrideWithValue(
    FakeLibrarySavesRepository(),
  ),
  likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
  savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
  followedArtistsViewStoreProvider.overrideWithValue(
    FakeFollowedArtistsViewStore(),
  ),
];

void main() {
  testWidgets('hub móvil: no hay fila Catalogue', (WidgetTester tester) async {
    tester.view.physicalSize = const Size(412, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: _overrides(MeloraShell.mobile),
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: const LibraryHubScreen(),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text(_catalogueLabel), findsNothing);
    expect(find.byIcon(Icons.travel_explore_rounded), findsNothing);
  });

  testWidgets('escritorio: Your Library no ofrece Catalogue', (
    WidgetTester tester,
  ) async {
    tester.view.physicalSize = const Size(1440, 2000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: _overrides(MeloraShell.desktop),
        child: MaterialApp(
          theme: MeloraTheme.desktop(),
          home: const DesktopLibraryScreen(tab: DesktopLibraryTab.playlists),
        ),
      ),
    );
    // El esqueleto de carga anima sin parar: pumpAndSettle no terminaría.
    await tester.pump(const Duration(milliseconds: 500));

    expect(find.text(_catalogueLabel), findsNothing);
    expect(find.byIcon(Icons.travel_explore_rounded), findsNothing);
  });

  test('las rutas de las páginas reales de catálogo conservan su forma (el álbum, en la vista única)', () {
    expect(Routes.catalogArtist('abc'), '/catalog/artist/abc');
    expect(Routes.albumPage('ytm:abc'), '/albums/ytm%3Aabc');
  });
}
