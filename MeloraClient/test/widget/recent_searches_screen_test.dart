// Busquedas recientes en pantalla (M7 C9, D-148), en las dos shells: pintan las
// del controlador, tocar una busca, la x y «Clear» borran, y la consulta se
// graba al actuar sobre un resultado o con Intro, nunca al teclear.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/recent_searches_repository.dart';
import 'package:melora_client/data/api/search_repository.dart'
    show SearchSuccess;
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/recent_searches_controller.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/search_entity_rows.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_search_repository.dart' show emptySearchResult;
import '../support/search_screen_fixtures.dart';
import '../support/stub_recent_searches_controller.dart';

const List<RecentSearch> _seed = <RecentSearch>[
  RecentSearch(id: 'r1', query: 'thunderstruck'),
  RecentSearch(id: 'r2', query: 'metallica'),
];

class _Harness {
  _Harness(this.search, this.recent);

  final StubSearchController search;
  final StubRecentSearchesController recent;
}

Future<_Harness> _pump(
  WidgetTester tester, {
  required bool desktop,
  List<RecentSearch> recent = _seed,
  SearchState initial = const SearchState.initial(),
}) async {
  tester.view.physicalSize = desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final _Harness harness = _Harness(
    StubSearchController(initial),
    StubRecentSearchesController(recent),
  );
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => desktop
            ? const Scaffold(body: DesktopSearchScreen())
            : const SearchScreen(),
      ),
      GoRoute(
        path: '/:rest(.*)',
        builder: (_, _) => const Scaffold(body: Text('destino')),
      ),
    ],
  );
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        searchControllerProvider.overrideWith(() => harness.search),
        recentSearchesControllerProvider.overrideWith(() => harness.recent),
      ],
      child: MaterialApp.router(
        theme: desktop ? MeloraTheme.desktop() : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
  // Lo que la pantalla reenvio al montarse no es lo que prueba cada caso.
  harness.search.queries.clear();
  return harness;
}

/// Escribe [text] como lo haria el usuario: en el campo del movil, o en el
/// controlador de la caja de la barra de titulo en escritorio.
Future<void> _type(WidgetTester tester, String text, {required bool desktop}) {
  if (desktop) {
    ProviderScope.containerOf(
      tester.element(find.byType(DesktopSearchScreen)),
    ).read(searchQueryControllerProvider.notifier).set(text);
    return tester.pump();
  }
  return tester
      .enterText(find.byType(TextField), text)
      .then((_) => tester.pump());
}

void main() {
  for (final bool desktop in <bool>[false, true]) {
    final String shell = desktop ? 'escritorio' : 'movil';

    group(shell, () {
      testWidgets('pinta las busquedas del controlador', (tester) async {
        await _pump(tester, desktop: desktop);
        expect(find.text(AppStrings.searchRecent), findsOneWidget);
        expect(find.text('thunderstruck'), findsOneWidget);
        expect(find.text('metallica'), findsOneWidget);
        expect(find.text(AppStrings.searchRecentClear), findsOneWidget);
      });

      testWidgets('vacia: sin seccion ni titulo suelto', (tester) async {
        await _pump(tester, desktop: desktop, recent: const <RecentSearch>[]);
        expect(find.text(AppStrings.searchRecent), findsNothing);
        expect(find.text(AppStrings.searchRecentClear), findsNothing);
        expect(find.text(AppStrings.searchBrowse), findsOneWidget);
      });

      testWidgets('tocar una fila busca ese texto', (tester) async {
        final _Harness harness = await _pump(tester, desktop: desktop);
        await tester.tap(find.text('metallica'));
        await tester.pump();
        expect(harness.search.queries.last, 'metallica');
      });

      testWidgets('la x llama a remove con el id de su fila', (tester) async {
        final _Harness harness = await _pump(tester, desktop: desktop);
        await tester.tap(
          find.bySemanticsLabel(AppStrings.searchRecentRemove('metallica')),
        );
        await tester.pump();
        expect(harness.recent.removed, <String>['r2']);
        expect(harness.search.queries, isEmpty);
      });

      testWidgets('Clear llama a clear', (tester) async {
        final _Harness harness = await _pump(tester, desktop: desktop);
        await tester.tap(find.text(AppStrings.searchRecentClear));
        await tester.pump();
        expect(harness.recent.clearCalls, 1);
      });

      testWidgets('abrir un album de los resultados graba la consulta', (
        tester,
      ) async {
        final _Harness harness = await _pump(
          tester,
          desktop: desktop,
          initial: loadedSearchState(searchResponseFixture()),
        );
        await _type(tester, 'acdc', desktop: desktop);
        await tester.tap(find.byType(SearchAlbumRow).first);
        await tester.pumpAndSettle();
        expect(harness.recent.recorded, <String>['acdc']);
      });

      testWidgets('teclear no graba', (tester) async {
        final _Harness harness = await _pump(
          tester,
          desktop: desktop,
          initial: loadedSearchState(searchResponseFixture()),
        );
        await _type(tester, 'ac', desktop: desktop);
        await _type(tester, 'acdc', desktop: desktop);
        expect(harness.recent.recorded, isEmpty);
      });
    });
  }

  testWidgets('movil: Intro con resultados graba', (tester) async {
    final _Harness harness = await _pump(
      tester,
      desktop: false,
      initial: loadedSearchState(searchResponseFixture()),
    );
    await _type(tester, 'acdc', desktop: false);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump();
    expect(harness.recent.recorded, <String>['acdc']);
  });

  testWidgets('movil: Intro sin resultados no graba', (tester) async {
    final _Harness harness = await _pump(tester, desktop: false);
    await _type(tester, 'zzz', desktop: false);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump();
    expect(harness.recent.recorded, isEmpty);
  });

  testWidgets('movil: Intro con busqueda cargada pero sin filas no graba', (
    tester,
  ) async {
    final SearchResponse empty =
        (emptySearchResult('zzz') as SearchSuccess).response;
    final _Harness harness = await _pump(
      tester,
      desktop: false,
      initial: SearchState(
        query: 'zzz',
        type: SearchType.all,
        status: SearchStatus.loaded,
        response: empty,
      ),
    );
    await _type(tester, 'zzz', desktop: false);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pump();
    expect(harness.recent.recorded, isEmpty);
  });
}
