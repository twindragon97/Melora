// M10 v2 C3 (B.1, B.2): `/catalog/artist/:id` es un resolutor. Con canal de
// YouTube Music salta, con `replace`, a la página viva; sin él pinta la página
// de reserva (D-212): nombre, álbumes del servidor y Follow, sin "Similar
// artists" (desviación §8.7).

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/features/catalog/catalog_detail_state.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/state/toast_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/playlist_download_fakes.dart';
import '../support/search_screen_fixtures.dart';

class _AuthenticatedSession extends SessionController {
  @override
  SessionState build() => const SessionState(
    phase: ConnectionPhase.authenticated,
    server: ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    permissions: <Permission>{},
    rememberDevice: false,
    activeSessions: <Session>[],
  );
}

const String _previousPage = 'previous-page';
const String _livePage = 'live-page';

/// Arranca en una página previa y empuja `/catalog/artist/artist-A` encima,
/// como hace cualquier punto de entrada real.
Future<GoRouter> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required GetArtistHandler handler,
}) async {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1440, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final ManualPollScheduler scheduler = ManualPollScheduler();
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(path: '/', builder: (_, _) => const Text(_previousPage)),
      GoRoute(
        path: Routes.catalogArtistPattern,
        builder: (_, GoRouterState state) =>
            CatalogArtistScreen(artistId: state.pathParameters['id']!),
      ),
      GoRoute(
        path: Routes.externalArtistPattern,
        builder: (_, GoRouterState state) =>
            Text('$_livePage:${state.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(_AuthenticatedSession.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
        listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
        albumPollSchedulerProvider.overrideWithValue(scheduler.call),
        toastSchedulerProvider.overrideWithValue((_, _) {}),
        catalogRepositoryProvider.overrideWithValue(
          FakeCatalogRepository(getArtistHandler: handler),
        ),
      ],
      child: MaterialApp.router(
        theme: shell == MeloraShell.desktop
            ? MeloraTheme.desktop()
            : MeloraTheme.mobile(),
        routerConfig: router,
      ),
    ),
  );
  router.push(Routes.catalogArtist('artist-A'));
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
  return router;
}

GetArtistHandler _artist({
  String? browseId,
  ExternalArtistOnServer? onYourServer,
}) => ({required String baseUrl, required String artistId}) async {
  return ArtistDetailSuccess(
    ArtistDetailResponse(
      id: 'artist-A',
      name: 'Test Artist',
      albums: const <AlbumSummaryResponse>[
        AlbumSummaryResponse(
          id: 'album-1',
          title: 'Server Album',
          releaseDate: null,
          releaseType: 'album',
          edition: 'standard',
          totalTracks: 3,
          artwork: null,
        ),
      ],
      canFollowArtist: true,
      youtubeMusicBrowseId: browseId,
      onYourServer: onYourServer,
    ),
  );
};

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('con canal salta a la página viva y Atrás vuelve a la '
          'anterior, no al resolutor', (WidgetTester tester) async {
        final GoRouter router = await _pump(
          tester,
          shell: shell,
          handler: _artist(browseId: 'UCabc'),
        );

        expect(find.text('$_livePage:UCabc'), findsOneWidget);
        expect(find.byType(CatalogArtistScreen), findsNothing);

        router.pop();
        await tester.pump();
        await tester.pump();

        expect(find.text(_previousPage), findsOneWidget);
        expect(find.byType(CatalogArtistScreen), findsNothing);
      });

      testWidgets('sin canal pinta la página de reserva: nombre, álbumes y '
          'Follow, sin artistas similares', (WidgetTester tester) async {
        await _pump(tester, shell: shell, handler: _artist());

        expect(find.byType(CatalogArtistScreen), findsOneWidget);
        expect(find.text('Test Artist'), findsWidgets);
        expect(find.text('Server Album'), findsOneWidget);
        expect(
          shell == MeloraShell.desktop
              ? find.text(AppStrings.artistFollow)
              : find.byTooltip(AppStrings.artistFollow),
          findsOneWidget,
        );
        expect(find.text(AppStrings.artistSimilarArtists), findsNothing);
        expect(find.textContaining(_livePage), findsNothing);
      });

      testWidgets('la reserva pinta las pistas del servidor y no repite los '
          'álbumes', (WidgetTester tester) async {
        await _pump(
          tester,
          shell: shell,
          handler: _artist(onYourServer: _serverBlock(withTrack: true)),
        );

        expect(find.text(AppStrings.searchOnYourServer), findsOneWidget);
        expect(find.text('Thunderstruck'), findsOneWidget);
        // El álbum sale de la discografía del catálogo, no de este bloque.
        expect(find.text('Server Album'), findsOneWidget);
      });

      testWidgets('la reserva sin pistas del servidor no pinta la sección', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          handler: _artist(onYourServer: _serverBlock(withTrack: false)),
        );

        expect(find.text(AppStrings.searchOnYourServer), findsNothing);
        expect(find.text('Server Album'), findsOneWidget);
      });

      testWidgets('el error de carga sigue mostrando el fallo', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          handler:
              ({required String baseUrl, required String artistId}) async =>
                  const ArtistDetailFailure(CatalogErrorCode.notFound),
        );

        expect(find.byType(CatalogDetailFailureView), findsOneWidget);
      });
    });
  }
}

/// Bloque `on_your_server` que repite el álbum que el catálogo ya lista.
ExternalArtistOnServer _serverBlock({required bool withTrack}) =>
    ExternalArtistOnServer.tryParse(<String, dynamic>{
      'tracks': <dynamic>[if (withTrack) localTrackRowFixture()],
      'albums': <dynamic>[
        <String, dynamic>{
          'id': 'album-1',
          'title': 'Server Album',
          'release_date': null,
          'release_type': 'album',
          'edition': 'standard',
          'total_tracks': 3,
          'artwork': null,
        },
      ],
      'total_tracks': withTrack ? 1 : 0,
    })!;
