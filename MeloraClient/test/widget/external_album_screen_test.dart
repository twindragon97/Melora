// Página de álbum externa (M7 C10): cabecera y las dos clases de fila, sin
// seguir, cada estado, y el tap del álbum
// externo en la búsqueda (móvil y escritorio) hacia la ruta con su browse_id.

import 'dart:async';

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';

ExternalPageResult<ExternalAlbumPage> _page({
  String status = 'ok',
  List<Map<String, dynamic>>? tracks,
}) {
  final bool isOk = status == 'ok';
  return ExternalPageSuccess<ExternalAlbumPage>(
    ExternalAlbumPage.fromJson(<String, dynamic>{
      'album': isOk
          ? <String, dynamic>{
              'browse_id': _browseId,
              'title': 'Live Album',
              'artists': <dynamic>['AC/DC', 'Guest'],
              'year': 1992,
            }
          : null,
      'tracks': isOk
          ? (tracks ??
                <Map<String, dynamic>>[
                  localTrackRowFixture(),
                  <String, dynamic>{
                    'video_id': 'vid-9',
                    'title': 'Only On Provider',
                    'artists': <dynamic>['AC/DC'],
                    'album_title': 'Live Album',
                    'duration_ms': 200000,
                    'explicit': false,
                  },
                ])
          : <dynamic>[],
      'external': <String, dynamic>{'status': status},
    }),
  );
}

void _sizeFor(WidgetTester tester, MeloraShell shell) {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

ThemeData _themeFor(MeloraShell shell) =>
    shell == MeloraShell.desktop ? MeloraTheme.desktop() : MeloraTheme.mobile();

Future<void> _pump(
  WidgetTester tester,
  FakeExternalPageRepository repository,
  MeloraShell shell, {
  Completer<void>? gate,
}) async {
  _sizeFor(tester, shell);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        externalAlbumPageProvider.overrideWith((ref, String browseId) async {
          await gate?.future;
          return repository.album(baseUrl: 'http://x', browseId: browseId);
        }),
      ],
      child: MaterialApp(
        theme: _themeFor(shell),
        home: const Scaffold(body: ExternalAlbumScreen(browseId: _browseId)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('pinta cabecera y las dos clases de fila', (tester) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(albumResult: _page());
        await _pump(tester, repository, shell);

        expect(repository.albumCalls, <String>[_browseId]);
        expect(find.text('Live Album'), findsWidgets);
        expect(find.textContaining('AC/DC, Guest · 1992'), findsOneWidget);
        expect(find.text('Thunderstruck'), findsOneWidget);
        expect(find.text('Only On Provider'), findsOneWidget);
      });

      testWidgets('no ofrece guardar/seguir sin permiso de la página', (
        tester,
      ) async {
        await _pump(
          tester,
          FakeExternalPageRepository(albumResult: _page()),
          shell,
        );

        expect(find.text(AppStrings.albumSave), findsNothing);
        expect(find.textContaining('Follow'), findsNothing);
      });

      testWidgets('sin pistas: mensaje de álbum vacío', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            albumResult: _page(tracks: <Map<String, dynamic>>[]),
          ),
          shell,
        );

        expect(find.text(AppStrings.albumEmpty), findsOneWidget);
      });

      testWidgets('cargando', (tester) async {
        final Completer<void> gate = Completer<void>();
        addTearDown(() {
          if (!gate.isCompleted) gate.complete();
        });
        await _pump(
          tester,
          FakeExternalPageRepository(albumResult: _page()),
          shell,
          gate: gate,
        );

        expect(find.byType(LoadingState), findsOneWidget);
      });

      testWidgets('unavailable del proveedor', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(albumResult: _page(status: 'unavailable')),
          shell,
        );

        expect(find.text(AppStrings.externalAlbumUnavailable), findsOneWidget);
        expect(find.byType(ErrorState), findsOneWidget);
      });

      testWidgets('rate_limited del proveedor', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            albumResult: _page(status: 'rate_limited'),
          ),
          shell,
        );

        expect(find.text(AppStrings.externalAlbumRateLimited), findsOneWidget);
      });

      testWidgets('404: no encontrado, sin reintento', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            albumResult: const ExternalPageFailure<ExternalAlbumPage>(
              ExternalPageError.notFound,
            ),
          ),
          shell,
        );

        expect(find.text(AppStrings.albumNotFound), findsOneWidget);
        expect(find.text(AppStrings.retry), findsNothing);
      });

      testWidgets('error de red: reintentar vuelve a pedirlo', (tester) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(
              albumResult: const ExternalPageFailure<ExternalAlbumPage>(
                ExternalPageError.network,
              ),
            );
        await _pump(tester, repository, shell);
        expect(find.text(AppStrings.catalogServerUnavailable), findsOneWidget);

        await tester.tap(find.text(AppStrings.retry));
        await tester.pump();
        await tester.pump();

        expect(repository.albumCalls, <String>[_browseId, _browseId]);
      });
    });
  }

  group('búsqueda: el álbum externo abre su página por browse_id', () {
    Future<void> pumpSearch(WidgetTester tester, MeloraShell shell) async {
      _sizeFor(tester, shell);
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
            theme: _themeFor(shell),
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
