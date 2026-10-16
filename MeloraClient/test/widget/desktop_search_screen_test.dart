// Búsqueda de escritorio (M7 C5): las mismas seis comprobaciones que el
// móvil, contra la shell de escritorio. La caja de texto vive en la barra de
// título, así que se escribe en `searchQueryControllerProvider`.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/search_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/filter_chips.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/search_entity_rows.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_search_repository.dart';
import '../support/search_screen_fixtures.dart';

Future<StubSearchController> _pump(
  WidgetTester tester,
  SearchState initial,
) async {
  tester.view.physicalSize = const Size(1440, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final StubSearchController stub = StubSearchController(initial);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        searchControllerProvider.overrideWith(() => stub),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
      ],
      child: MaterialApp(
        theme: MeloraTheme.desktop(),
        home: const Scaffold(body: DesktopSearchScreen()),
      ),
    ),
  );
  if (initial.query.isNotEmpty) {
    ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    ).read(searchQueryControllerProvider.notifier).set(initial.query);
  }
  await tester.pump();
  // Lo que la pantalla reenvió al montarse no es lo que prueba cada caso.
  stub.queries.clear();
  return stub;
}

void main() {
  testWidgets('All: secciones por tipo, cada una con local y externa', (
    tester,
  ) async {
    await _pump(tester, loadedSearchState(searchResponseFixture()));

    // Cada nombre sale dos veces: el chip y el título de la sección.
    expect(find.text('Songs'), findsNWidgets(2));
    expect(find.text('Artists'), findsNWidgets(2));
    expect(find.text('Albums'), findsNWidgets(2));
    expect(find.text('ON YOUR SERVER'), findsNWidgets(3));
    expect(find.text('NOT ON YOUR SERVER YET'), findsNWidgets(3));
    expect(find.text('Thunderstruck'), findsOneWidget);
    // Texto del proveedor tal cual, sin interpretar el marcado.
    expect(find.text('Thunderstruck (Live) <b>x</b>'), findsOneWidget);
    // D-157: el mismo artista sale en las dos secciones, sin deduplicar.
    expect(
      find.descendant(
        of: find.byType(SearchArtistRow),
        matching: find.text('AC/DC'),
      ),
      findsNWidgets(2),
    );
    expect(find.text('Live Album'), findsOneWidget);
  });

  testWidgets('no pinta resultado destacado (D-159)', (tester) async {
    await _pump(tester, loadedSearchState(searchResponseFixture()));

    expect(find.text('Destacado Fantasma'), findsNothing);
  });

  testWidgets('un chip acota y se lo dice al controlador', (tester) async {
    final StubSearchController stub = await _pump(
      tester,
      loadedSearchState(searchResponseFixture()),
    );

    await tester.tap(
      find.descendant(
        of: find.byType(FilterChips),
        matching: find.text(AppStrings.searchFilterSongs),
      ),
    );
    await tester.pump();

    expect(stub.types, <SearchType>[SearchType.songs]);
    expect(find.text('Songs'), findsNWidgets(2));
    expect(find.text('Artists'), findsOneWidget); // solo el chip
    expect(find.text('Albums'), findsOneWidget);
  });

  testWidgets('escribir en la barra de título llama a setQuery', (
    tester,
  ) async {
    final StubSearchController stub = await _pump(
      tester,
      const SearchState.initial(),
    );

    ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    ).read(searchQueryControllerProvider.notifier).set('acdc');
    await tester.pump();

    expect(stub.queries, <String>['acdc']);
  });

  testWidgets('externa no disponible: pinta lo local y avisa', (tester) async {
    await _pump(
      tester,
      loadedSearchState(searchResponseFixture(externalStatus: 'unavailable')),
    );

    expect(find.text('Thunderstruck'), findsOneWidget);
    expect(
      find.descendant(
        of: find.byType(SearchAlbumRow),
        matching: find.text('The Razors Edge'),
      ),
      findsOneWidget,
    );
    expect(find.text(AppStrings.searchExternalUnavailable), findsOneWidget);
    expect(find.text('Thunderstruck (Live) <b>x</b>'), findsNothing);
    expect(find.text('Live Album'), findsNothing);
  });

  testWidgets('cargando sin respuesta previa: estado de carga', (tester) async {
    await _pump(
      tester,
      const SearchState(
        query: 'acdc',
        type: SearchType.all,
        status: SearchStatus.loading,
      ),
    );

    expect(find.byType(LoadingState), findsOneWidget);
  });

  testWidgets('cargando otro tipo con la respuesta vieja: carga, no vacío', (
    tester,
  ) async {
    // La respuesta de `songs` está vacía en `artists`; al cambiar de chip la
    // red viaja y no puede decirse «sin resultados».
    final SearchResponse songsResponse =
        (emptySearchResult('acdc', type: SearchType.songs) as SearchSuccess)
            .response;
    await _pump(
      tester,
      SearchState(
        query: 'acdc',
        type: SearchType.artists,
        status: SearchStatus.loading,
        response: songsResponse,
      ),
    );

    expect(find.byType(LoadingState), findsOneWidget);
    expect(find.text(AppStrings.searchNoResults), findsNothing);
  });

  testWidgets('cargando del mismo tipo conserva la respuesta anterior', (
    tester,
  ) async {
    final SearchResponse songsResponse =
        (emptySearchResult('acdc', type: SearchType.songs) as SearchSuccess)
            .response;
    await _pump(
      tester,
      SearchState(
        query: 'acdc',
        type: SearchType.songs,
        status: SearchStatus.loading,
        response: songsResponse,
      ),
    );

    expect(find.byType(LoadingState), findsNothing);
    expect(find.text(AppStrings.searchNoResults), findsOneWidget);
  });

  testWidgets('tocar una pista local reproduce con el contexto de búsqueda', (
    tester,
  ) async {
    await _pump(tester, loadedSearchState(searchResponseFixture()));

    await tester.tap(find.text('Thunderstruck'));
    await tester.pump();

    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    );
    expect(
      container.read(playbackControllerProvider).playbackContext,
      const PlaybackContext.search(),
    );
  });
}
