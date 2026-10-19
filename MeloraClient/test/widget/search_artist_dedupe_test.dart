// M10 v2 C4 (§8.3): el servidor deduplica dentro de las dos listas de artistas
// y marca la fila externa con `catalog_artist_id`. El cliente lo parsea sin
// romperse, no repite al artista aunque el servidor lo mande en las dos, y
// cada fila abre su destino: externa -> página viva, local -> ruta del
// catálogo (resolutor).

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/search_entity_rows.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/search_screen_fixtures.dart';

Map<String, dynamic> _emptyBucket() => <String, dynamic>{
  'on_your_server': <dynamic>[],
  'not_on_your_server_yet': <dynamic>[],
};

SearchResponse _response() => SearchResponse.fromJson(<String, dynamic>{
  'query': 'acdc',
  'type': 'all',
  'tracks': _emptyBucket(),
  'albums': _emptyBucket(),
  'artists': <String, dynamic>{
    'on_your_server': <dynamic>[
      // Resuelto por UC1: un servidor anterior lo mandaría también aquí.
      <String, dynamic>{'id': 'a-acdc', 'name': 'AC/DC'},
      <String, dynamic>{'id': 'a-queen', 'name': 'Queen'},
    ],
    'not_on_your_server_yet': <dynamic>[
      <String, dynamic>{
        'browse_id': 'UC1',
        'name': 'AC/DC',
        'catalog_artist_id': 'a-acdc',
      },
      // Valor mal tipado: se ignora, la fila sigue siendo válida.
      <String, dynamic>{
        'browse_id': 'UC2',
        'name': 'Avantasia',
        'catalog_artist_id': 123,
      },
    ],
  },
  'external': <String, dynamic>{'status': 'ok'},
});

Future<void> _pump(WidgetTester tester, {required bool desktop}) async {
  tester.view.physicalSize = desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final StubSearchController stub = StubSearchController(
    loadedSearchState(_response()),
  );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => Scaffold(
          body: desktop ? const DesktopSearchScreen() : const SearchScreen(),
        ),
      ),
      GoRoute(
        path: '/catalog/artist/:id',
        builder: (_, GoRouterState state) =>
            Text('catalog:${state.pathParameters['id']}'),
      ),
      GoRoute(
        path: '/external/artist/:id',
        builder: (_, GoRouterState state) =>
            Text('external:${state.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        searchControllerProvider.overrideWith(() => stub),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
      ],
      child: MaterialApp.router(
        theme: desktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  if (desktop) {
    ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    ).read(searchQueryControllerProvider.notifier).set('acdc');
  } else {
    await tester.enterText(find.byType(TextField), 'acdc');
  }
  await tester.pump();
}

Finder _row(String name) =>
    find.widgetWithText(SearchArtistRow, name, skipOffstage: false);

void main() {
  test('catalog_artist_id: se parsea y un valor mal tipado queda en null', () {
    final List<ExternalArtistRow> rows = _response().artists.notOnYourServerYet;

    expect(rows[0].catalogArtistId, 'a-acdc');
    expect(rows[1].catalogArtistId, isNull);
    expect(
      ExternalArtistRow.fromJson(<String, dynamic>{
        'browse_id': 'UC9',
        'name': 'Sin campo',
      }).catalogArtistId,
      isNull,
    );
  });

  for (final bool desktop in <bool>[false, true]) {
    group(desktop ? 'desktop' : 'mobile', () {
      testWidgets('un artista resuelto sale una sola vez', (tester) async {
        await _pump(tester, desktop: desktop);

        expect(_row('AC/DC'), findsOneWidget);
        expect(_row('Queen'), findsOneWidget);
        expect(_row('Avantasia'), findsOneWidget);
      });

      testWidgets('la fila externa abre la página viva', (tester) async {
        await _pump(tester, desktop: desktop);

        await tester.tap(_row('AC/DC'));
        await tester.pumpAndSettle();

        expect(find.text('external:UC1'), findsOneWidget);
      });

      testWidgets('la fila del servidor abre la ruta del catálogo', (
        tester,
      ) async {
        await _pump(tester, desktop: desktop);

        await tester.tap(_row('Queen'));
        await tester.pumpAndSettle();

        expect(find.text('catalog:a-queen'), findsOneWidget);
      });

      // D-211: un artista no "vive" en el servidor; la distinción es de las
      // canciones. Esta respuesta solo trae artistas, así que no debe haber
      // ninguna etiqueta de servidor ni su subtítulo.
      testWidgets('la lista de artistas no lleva etiquetas de servidor', (
        tester,
      ) async {
        await _pump(tester, desktop: desktop);

        expect(find.text('ON YOUR SERVER'), findsNothing);
        expect(find.text('NOT ON YOUR SERVER YET'), findsNothing);
        expect(find.text(AppStrings.searchNotOnServerSub), findsNothing);
        // Primero los del servidor, luego los externos.
        expect(
          tester.getTopLeft(_row('Queen')).dy,
          lessThan(tester.getTopLeft(_row('Avantasia')).dy),
        );
      });
    });
  }
}
