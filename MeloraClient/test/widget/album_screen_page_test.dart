// `AlbumScreen` (M7 C10): cabecera y las dos clases de fila, sin seguir, cada
// estado de carga y error, y el tap del álbum en la búsqueda (móvil y
// escritorio) hacia la ruta con su referencia.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';
import '../support/search_screen_fixtures.dart';
import '../support/ytm_album_fixture.dart';

const String _browseId = 'MPREb_abc';
const String _ref = 'ytm:$_browseId';

List<Map<String, dynamic>> _twoKindsOfRow() => <Map<String, dynamic>>[
  localTrackRowFixture(),
  <String, dynamic>{
    'video_id': 'vid-9',
    'title': 'Only On Provider',
    'artists': <dynamic>['AC/DC'],
    'album_title': 'Live Album',
    'duration_ms': 200000,
    'explicit': false,
  },
];

FakeAlbumRepository _album({
  List<Map<String, dynamic>>? items,
  String externalStatus = 'ok',
  List<String> availableActions = const <String>['save_album'],
}) => fakeYtmAlbum(
  browseId: _browseId,
  items: items ?? _twoKindsOfRow(),
  externalStatus: externalStatus,
  availableActions: availableActions,
);

FakeAlbumRepository _failing(ExternalPageError error) =>
    FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
      _ref: ExternalPageFailure<AlbumPage>(error),
    });

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      Future<void> pump(
        WidgetTester tester,
        FakeAlbumRepository albums, {
        bool settle = true,
      }) async {
        await pumpAlbumScreen(
          tester,
          shell: shell,
          albums: albums,
          albumRef: _ref,
          settle: settle,
        );
      }

      testWidgets('pinta cabecera y las dos clases de fila', (tester) async {
        final FakeAlbumRepository albums = _album();
        await pump(tester, albums);

        expect(albums.calls, <String>[_ref]);
        expect(find.text('Live Album'), findsWidgets);
        expect(find.textContaining('AC/DC · 1990'), findsOneWidget);
        expect(find.text('Thunderstruck'), findsOneWidget);
        expect(find.text('Only On Provider'), findsOneWidget);
      });

      testWidgets('no ofrece guardar/seguir sin permiso de la página', (
        tester,
      ) async {
        await pump(tester, _album(availableActions: const <String>[]));

        expect(find.text(AppStrings.albumSave), findsNothing);
        expect(find.text(AppStrings.albumSaveShort), findsNothing);
        expect(find.byTooltip(AppStrings.albumSaveShort), findsNothing);
        expect(find.textContaining('Follow'), findsNothing);
      });

      testWidgets('sin pistas: mensaje de álbum vacío', (tester) async {
        await pump(tester, _album(items: <Map<String, dynamic>>[]));

        expect(find.text(AppStrings.albumEmpty), findsOneWidget);
      });

      testWidgets('cargando', (tester) async {
        await pump(tester, _album(), settle: false);

        expect(find.byType(LoadingState), findsOneWidget);
      });

      testWidgets('unavailable del proveedor', (tester) async {
        await pump(tester, _album(externalStatus: 'unavailable'));

        expect(find.text(AppStrings.externalAlbumUnavailable), findsOneWidget);
        expect(find.byType(ErrorState), findsOneWidget);
      });

      testWidgets('rate_limited del proveedor', (tester) async {
        await pump(tester, _album(externalStatus: 'rate_limited'));

        expect(find.text(AppStrings.externalAlbumRateLimited), findsOneWidget);
      });

      testWidgets('404: no encontrado, sin reintento', (tester) async {
        await pump(tester, _failing(ExternalPageError.notFound));

        expect(find.text(AppStrings.albumNotFound), findsOneWidget);
        expect(find.text(AppStrings.retry), findsNothing);
      });

      testWidgets('referencia mal formada: no encontrado, sin reintento', (
        tester,
      ) async {
        await pump(tester, _failing(ExternalPageError.invalidBrowseId));

        expect(find.text(AppStrings.albumNotFound), findsOneWidget);
        expect(find.text(AppStrings.retry), findsNothing);
      });

      testWidgets('error de red: reintentar vuelve a pedirlo', (tester) async {
        final FakeAlbumRepository albums = _failing(ExternalPageError.network);
        await pump(tester, albums);
        expect(find.text(AppStrings.catalogServerUnavailable), findsOneWidget);

        await tester.tap(find.text(AppStrings.retry));
        await tester.pump();
        await tester.pump();

        expect(albums.calls, <String>[_ref, _ref]);
      });
    });
  }

  group('búsqueda: el álbum abre su página por referencia', () {
    Future<void> pumpSearch(WidgetTester tester, MeloraShell shell) async {
      sizeViewFor(tester, shell);
      final bool isDesktop = shell == MeloraShell.desktop;
      final StubSearchController stub = StubSearchController(
        loadedSearchState(searchResponseFixture()),
      );
      final GoRouter router = GoRouter(
        routes: <RouteBase>[
          GoRoute(
            path: '/',
            builder: (_, _) => isDesktop
                ? const Scaffold(body: DesktopSearchScreen())
                : const SearchScreen(),
          ),
          GoRoute(
            path: Routes.albumPagePattern,
            builder: (_, GoRouterState state) =>
                AlbumScreen(albumRef: state.pathParameters['ref']!),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(shell),
            searchControllerProvider.overrideWith(() => stub),
          ],
          child: MaterialApp.router(
            theme: themeFor(shell),
            routerConfig: router,
          ),
        ),
      );
      if (isDesktop) {
        ProviderScope.containerOf(
          tester.element(find.byType(DesktopSearchScreen)),
        ).read(searchQueryControllerProvider.notifier).set('acdc');
      } else {
        await tester.enterText(find.byType(TextField), 'acdc');
      }
      await tester.pump();
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('${shell.name}: tap en el álbum externo', (tester) async {
        await pumpSearch(tester, shell);

        await tester.tap(find.text('Live Album'));
        await tester.pumpAndSettle();

        expect(
          tester.widget<AlbumScreen>(find.byType(AlbumScreen)).albumRef,
          'ytm:MP1',
        );
      });

      testWidgets('${shell.name}: tap en el álbum de On your server', (
        tester,
      ) async {
        await pumpSearch(tester, shell);

        await tester.tap(find.text('The Razors Edge').last);
        await tester.pumpAndSettle();

        expect(
          tester.widget<AlbumScreen>(find.byType(AlbumScreen)).albumRef,
          'al-1',
        );
      });
    }
  });
}
