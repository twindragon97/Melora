// M9 C7: el índice móvil de playlists, el contador del hub y «Your playlists»
// de Home sobre `PlaylistsController`. Los órdenes son locales (D-176): cambiar
// de chip no vuelve a pedir nada al servidor.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/library/library_hub_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/state/playlists_controller.dart';
import 'package:melora_client/ui/playlist_cover.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

PlaylistSummary _playlist(
  String name, {
  required int created,
  int? updated,
  List<String> tiles = const <String>[],
}) {
  return PlaylistSummary(
    id: 'id-$name',
    name: name,
    description: null,
    trackCount: 0,
    createdAt: DateTime.utc(2026, 10, created),
    updatedAt: DateTime.utc(2026, 10, updated ?? created),
    revision: 1,
    artworkTiles: <ServerArtwork>[
      for (final String id in tiles)
        ServerArtwork(artworkId: id, state: ServerArtworkState.available),
    ],
  );
}

const List<String> _fourTiles = <String>['t-a', 't-b', 't-c', 't-d'];

/// Una playlist de cuatro teselas entre las sembradas; el resto, sin ellas.
final List<PlaylistSummary> _withMosaic = <PlaylistSummary>[
  _playlist('banana', created: 2, updated: 9, tiles: _fourTiles),
];

void _expectOneMosaic(WidgetTester tester) {
  final Finder covers = find.byType(PlaylistCover);
  expect(covers, findsOneWidget);
  expect(tester.widget<PlaylistCover>(covers).tiles, _fourTiles);
}

/// Orden del servidor (`updated_at DESC`): banana, Apple, cherry. Creadas al
/// revés: cherry la última, Apple la primera.
final List<PlaylistSummary> _seed = <PlaylistSummary>[
  _playlist('banana', created: 2, updated: 9),
  _playlist('Zebra', created: 1, updated: 8),
  _playlist('cherry', created: 3, updated: 7),
];

class _SeededPlaylists extends PlaylistsController {
  _SeededPlaylists(this._playlists);

  final List<PlaylistSummary> _playlists;
  int reloads = 0;

  @override
  PlaylistsState build() =>
      PlaylistsState(playlists: _playlists, hasLoaded: true);

  @override
  Future<void> reload() async => reloads++;
}

void main() {
  Future<_SeededPlaylists> pump(
    WidgetTester tester,
    Widget home,
    List<PlaylistSummary> playlists,
  ) async {
    tester.view.physicalSize = const Size(412, 2400);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final _SeededPlaylists controller = _SeededPlaylists(playlists);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          playlistsControllerProvider.overrideWith(() => controller),
        ],
        child: MaterialApp(theme: MeloraTheme.mobile(), home: home),
      ),
    );
    await tester.pumpAndSettle();
    return controller;
  }

  List<String> shownOrder(WidgetTester tester) {
    final List<String> names = <String>['banana', 'Zebra', 'cherry'];
    names.sort(
      (String a, String b) => tester
          .getTopLeft(find.text(a))
          .dy
          .compareTo(tester.getTopLeft(find.text(b)).dy),
    );
    return names;
  }

  testWidgets('índice: Recents sigue el orden del servidor', (
    WidgetTester tester,
  ) async {
    await pump(tester, const LibraryPlaylistsScreen(), _seed);

    expect(shownOrder(tester), <String>['banana', 'Zebra', 'cherry']);
  });

  testWidgets('índice: alfabético ignora mayúsculas y no llama al servidor', (
    WidgetTester tester,
  ) async {
    final _SeededPlaylists controller = await pump(
      tester,
      const LibraryPlaylistsScreen(),
      _seed,
    );
    final int reloadsAtOpen = controller.reloads;

    await tester.tap(find.text(AppStrings.sortAlphabetical));
    await tester.pumpAndSettle();

    expect(shownOrder(tester), <String>['banana', 'cherry', 'Zebra']);
    expect(controller.reloads, reloadsAtOpen);
  });

  testWidgets('índice: Recently added ordena por creación sin llamar', (
    WidgetTester tester,
  ) async {
    final _SeededPlaylists controller = await pump(
      tester,
      const LibraryPlaylistsScreen(),
      _seed,
    );
    final int reloadsAtOpen = controller.reloads;

    await tester.tap(find.text(AppStrings.sortRecentlyAdded));
    await tester.pumpAndSettle();

    expect(shownOrder(tester), <String>['cherry', 'banana', 'Zebra']);
    expect(controller.reloads, reloadsAtOpen);
  });

  testWidgets('índice: vacío enseña el estado vacío', (
    WidgetTester tester,
  ) async {
    await pump(
      tester,
      const LibraryPlaylistsScreen(),
      const <PlaylistSummary>[],
    );

    expect(find.text(AppStrings.playlistsEmpty), findsOneWidget);
  });

  testWidgets('hub: las playlists salen en «Recently added» y el contador no es la longitud', (
    WidgetTester tester,
  ) async {
    await pump(tester, const LibraryHubScreen(), _seed);

    // El contador viene del resumen (C12), no de la lista cargada.
    expect(find.text(AppStrings.libraryPlaylistCount(3)), findsNothing);
    expect(find.text('cherry'), findsOneWidget);
  });

  testWidgets('Home sin playlists no pinta «Your playlists»', (
    WidgetTester tester,
  ) async {
    await pump(tester, const HomeScreen(), const <PlaylistSummary>[]);

    expect(find.text(AppStrings.homeYourPlaylists), findsNothing);
  });

  testWidgets('índice: la fila de playlist pinta el mosaico de 4 teselas', (
    WidgetTester tester,
  ) async {
    await pump(tester, const LibraryPlaylistsScreen(), _withMosaic);

    _expectOneMosaic(tester);
  });

  testWidgets('hub: «Recently added» pinta el mosaico de la playlist', (
    WidgetTester tester,
  ) async {
    await pump(tester, const LibraryHubScreen(), _withMosaic);

    _expectOneMosaic(tester);
  });

  testWidgets('Home: «Your playlists» pinta el mosaico de la playlist', (
    WidgetTester tester,
  ) async {
    await pump(tester, const HomeScreen(), _withMosaic);

    _expectOneMosaic(tester);
  });

  testWidgets('Home con playlists pinta «Your playlists»', (
    WidgetTester tester,
  ) async {
    await pump(tester, const HomeScreen(), _seed);

    expect(find.text(AppStrings.homeYourPlaylists), findsOneWidget);
    expect(find.text('banana'), findsOneWidget);
  });
}
