// Página de artista externa (M7 C11): cabecera con y sin oyentes, singles tras
// los álbumes en Discography (D-158), sin seguir / reproducir todo /
// aleatorio, cada estado, y la navegación (búsqueda -> artista, discografía ->
// álbum, similares -> otro artista) con su browse_id.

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
import 'package:melora_client/features/search/desktop_search_screen.dart';
import 'package:melora_client/features/search/external_artist_screen.dart';
import 'package:melora_client/features/search/search_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/search_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/ui/error_state.dart';
import 'package:melora_client/ui/loading_state.dart';
import 'package:melora_client/ui/search_entity_rows.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'UC_abc';

ExternalPageResult<ExternalArtistPage> _page({
  String status = 'ok',
  String? monthlyListeners = '1.4M monthly listeners',
}) {
  final bool isOk = status == 'ok';
  return ExternalPageSuccess<ExternalArtistPage>(
    ExternalArtistPage.fromJson(<String, dynamic>{
      'artist': isOk
          ? <String, dynamic>{
              'browse_id': _browseId,
              'name': 'Remote Band',
              'monthly_listeners': monthlyListeners,
            }
          : null,
      'top_tracks': isOk
          ? <dynamic>[
              localTrackRowFixture(),
              <String, dynamic>{
                'video_id': 'vid-9',
                'title': 'Only On Provider',
                'artists': <dynamic>['Remote Band'],
                'album_title': 'Provider Album',
                'duration_ms': 200000,
                'explicit': false,
              },
            ]
          : <dynamic>[],
      'albums': isOk
          ? <dynamic>[
              <String, dynamic>{
                'browse_id': 'MP_album',
                'title': 'Big Album',
                'artists': <dynamic>['Remote Band'],
                'year': 2001,
              },
            ]
          : <dynamic>[],
      'singles': isOk
          ? <dynamic>[
              <String, dynamic>{
                'browse_id': 'MP_single',
                'title': 'Lone Single',
                'artists': <dynamic>['Remote Band'],
                'year': 2005,
              },
            ]
          : <dynamic>[],
      'related': isOk
          ? <dynamic>[
              <String, dynamic>{'browse_id': 'UC_other', 'name': 'Other Band'},
            ]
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
  Widget? home,
}) async {
  _sizeFor(tester, shell);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        externalArtistPageProvider.overrideWith((ref, String browseId) async {
          await gate?.future;
          return repository.artist(baseUrl: 'http://x', browseId: browseId);
        }),
      ],
      child: MaterialApp(
        theme: _themeFor(shell),
        home:
            home ??
            const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
      ),
    ),
  );
  await tester.pump();
  await tester.pump();
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('${shell.name}:', () {
      testWidgets('pinta cabecera, oyentes, pistas y secciones', (
        tester,
      ) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(artistResult: _page());
        await _pump(tester, repository, shell);

        expect(repository.artistCalls, <String>[_browseId]);
        expect(find.text('Remote Band'), findsWidgets);
        expect(find.text('1.4M monthly listeners'), findsOneWidget);
        expect(find.text('Thunderstruck'), findsOneWidget);
        expect(find.text('Only On Provider'), findsOneWidget);
        expect(find.text(AppStrings.artistSimilarArtists), findsOneWidget);
        expect(find.text('Other Band'), findsOneWidget);
      });

      testWidgets('sin oyentes mensuales no inventa ninguno', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            artistResult: _page(monthlyListeners: null),
          ),
          shell,
        );

        expect(find.text('Remote Band'), findsWidgets);
        expect(find.textContaining('monthly'), findsNothing);
      });

      testWidgets('los singles van en Discography, después de los álbumes', (
        tester,
      ) async {
        await _pump(
          tester,
          FakeExternalPageRepository(artistResult: _page()),
          shell,
        );

        expect(find.text(AppStrings.artistDiscography), findsOneWidget);
        expect(find.text(AppStrings.albumKindSingle), findsNothing);
        final Offset album = tester.getTopLeft(find.text('Big Album'));
        final Offset single = tester.getTopLeft(find.text('Lone Single'));
        final bool singleAfterAlbum = shell == MeloraShell.desktop
            ? (single.dy > album.dy || single.dx > album.dx)
            : single.dx > album.dx;
        expect(singleAfterAlbum, isTrue);
      });

      testWidgets('sin seguir, reproducir todo, aleatorio ni descargar todo', (
        tester,
      ) async {
        await _pump(
          tester,
          FakeExternalPageRepository(artistResult: _page()),
          shell,
        );

        expect(find.text(AppStrings.artistFollow), findsNothing);
        expect(find.byIcon(Icons.person_add_alt_1_outlined), findsNothing);
        expect(find.text(AppStrings.albumPlay), findsNothing);
        expect(find.text(AppStrings.albumShuffle), findsNothing);
        expect(find.text(AppStrings.albumDownloadAll), findsNothing);
        expect(find.byIcon(Icons.shuffle_rounded), findsNothing);
      });

      testWidgets('cargando', (tester) async {
        final Completer<void> gate = Completer<void>();
        addTearDown(() {
          if (!gate.isCompleted) gate.complete();
        });
        await _pump(
          tester,
          FakeExternalPageRepository(artistResult: _page()),
          shell,
          gate: gate,
        );

        expect(find.byType(LoadingState), findsOneWidget);
      });

      testWidgets('unavailable del proveedor', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            artistResult: _page(status: 'unavailable'),
          ),
          shell,
        );

        expect(find.text(AppStrings.externalArtistUnavailable), findsOneWidget);
        expect(find.byType(ErrorState), findsOneWidget);
      });

      testWidgets('rate_limited del proveedor', (tester) async {
        await _pump(
          tester,
          FakeExternalPageRepository(
            artistResult: _page(status: 'rate_limited'),
          ),
          shell,
        );

        expect(find.text(AppStrings.externalArtistRateLimited), findsOneWidget);
      });

      testWidgets('404 e id inválido: no encontrado, sin reintento', (
        tester,
      ) async {
        for (final ExternalPageError error in <ExternalPageError>[
          ExternalPageError.notFound,
          ExternalPageError.invalidBrowseId,
        ]) {
          await _pump(
            tester,
            FakeExternalPageRepository(
              artistResult: ExternalPageFailure<ExternalArtistPage>(error),
            ),
            shell,
          );

          expect(find.text(AppStrings.artistNotFound), findsOneWidget);
          expect(find.text(AppStrings.retry), findsNothing);
        }
      });

      testWidgets('error de red: reintentar vuelve a pedirlo', (tester) async {
        final FakeExternalPageRepository repository =
            FakeExternalPageRepository(
              artistResult: const ExternalPageFailure<ExternalArtistPage>(
                ExternalPageError.network,
              ),
            );
        await _pump(tester, repository, shell);
        expect(find.text(AppStrings.catalogServerUnavailable), findsOneWidget);

        await tester.tap(find.text(AppStrings.retry));
        await tester.pump();
        await tester.pump();

        expect(repository.artistCalls, <String>[_browseId, _browseId]);
      });
    });
  }

  group('navegación hacia y desde la página externa', () {
    Future<void> pumpRouted(
      WidgetTester tester,
      MeloraShell shell,
      Widget home,
    ) async {
      _sizeFor(tester, shell);
      final GoRouter router = GoRouter(
        routes: <RouteBase>[
          GoRoute(path: '/', builder: (_, _) => home),
          GoRoute(
            path: Routes.externalArtistPattern,
            builder: (_, GoRouterState state) =>
                Text('artista ${state.pathParameters['id']}'),
          ),
          GoRoute(
            path: Routes.albumPagePattern,
            builder: (_, GoRouterState state) =>
                Text('album ${state.pathParameters['ref']}'),
          ),
        ],
      );
      addTearDown(router.dispose);
      await tester.pumpWidget(
        ProviderScope(
          overrides: [
            platformOverrideProvider.overrideWithValue(shell),
            externalArtistPageProvider.overrideWith(
              (ref, String browseId) async => FakeExternalPageRepository(
                artistResult: _page(),
              ).artist(baseUrl: 'http://x', browseId: browseId),
            ),
            searchControllerProvider.overrideWith(
              () => StubSearchController(
                loadedSearchState(searchResponseFixture()),
              ),
            ),
          ],
          child: MaterialApp.router(
            theme: _themeFor(shell),
            routerConfig: router,
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
    }

    for (final MeloraShell shell in MeloraShell.values) {
      testWidgets('${shell.name}: el artista externo de la búsqueda abre su '
          'página por browse_id', (tester) async {
        final bool isDesktop = shell == MeloraShell.desktop;
        await pumpRouted(
          tester,
          shell,
          isDesktop
              ? const Scaffold(body: DesktopSearchScreen())
              : const SearchScreen(),
        );
        if (isDesktop) {
          ProviderScope.containerOf(
            tester.element(find.byType(DesktopSearchScreen)),
          ).read(searchQueryControllerProvider.notifier).set('acdc');
        } else {
          await tester.enterText(find.byType(TextField), 'acdc');
        }
        await tester.pump();

        // La fila del servidor va primero; la externa, la última.
        await tester.tap(find.byType(SearchArtistRow).last);
        await tester.pumpAndSettle();

        expect(find.text('artista UC1'), findsOneWidget);
      });

      testWidgets('${shell.name}: un álbum de la discografía abre '
          'externalAlbum y un similar abre otro artista externo', (
        tester,
      ) async {
        await pumpRouted(
          tester,
          shell,
          const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
        );

        await tester.tap(find.text('Lone Single'));
        await tester.pumpAndSettle();
        expect(find.text('album ytm:MP_single'), findsOneWidget);

        // Vuelve a una página nueva para probar el segundo salto.
        await pumpRouted(
          tester,
          shell,
          const Scaffold(body: ExternalArtistScreen(browseId: _browseId)),
        );
        await tester.tap(find.text('Other Band'));
        await tester.pumpAndSettle();
        expect(find.text('artista UC_other'), findsOneWidget);
      });
    }
  });
}
