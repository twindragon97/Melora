// Defecto de M8 (owner, Windows): una entidad del servidor (pista, artista o
// album de "Recently played") navegaba a `/artist/:id` y `/album/:id`, las
// pantallas de atrezo de M0, y abria "This artist could not be found". Estas
// pruebas navegan de verdad contra las pantallas reales de catalogo, con un
// repositorio falso que si conoce la entidad, y las rutas de atrezo se
// registran con un centinela para que un regreso al atajo se vea.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/album_repository.dart';
import 'package:melora_client/data/api/catalog_repository.dart';
import 'package:melora_client/data/api/catalog_responses.dart';
import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';
import 'package:melora_client/features/album/album_screen.dart';
import 'package:melora_client/features/catalog/catalog_artist_screen.dart';
import 'package:melora_client/features/detail/detail_scaffold.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/shell/desktop_now_playing_panel.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_detail_fixture.dart';
import '../support/fake_catalog_repository.dart';
import '../support/fake_library_saves_repository.dart';

const String _atrezoSentinel = 'PANTALLA DE ATREZO';

class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
      server: const ServerInfo(
        serverName: 'Melora',
        url: 'http://melora.test',
        productId: 'melora',
        apiVersion: 'v1',
        minimumClientVersion: '1.0.0',
        authenticationRequired: true,
        serverVersion: '1.4.0',
        serverFeatures: <String>[],
      ),
    );
  }
}

class _FakeRecentlyPlayed extends RecentlyPlayedController {
  _FakeRecentlyPlayed(this.items);

  final List<RecentContext> items;

  @override
  RecentlyPlayedState build() => RecentlyPlayedState(items: items);

  @override
  Future<void> refresh() async {}
}

FakeCatalogRepository _repository() => FakeCatalogRepository(
  getArtistHandler:
      ({required String baseUrl, required String artistId}) async =>
          ArtistDetailSuccess(
            ArtistDetailResponse(
              id: artistId,
              name: 'Nova Reyes',
              albums: const <AlbumSummaryResponse>[],
            ),
          ),
);

Future<void> _pump(
  WidgetTester tester, {
  required MeloraShell shell,
  required Widget home,
  List<RecentContext> recent = const <RecentContext>[],
}) async {
  tester.view.physicalSize = shell == MeloraShell.mobile
      ? const Size(412, 4000)
      : const Size(1400, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => Scaffold(body: home),
      ),
      GoRoute(
        path: '/artist/:id',
        builder: (_, _) => const Text(_atrezoSentinel),
      ),
      GoRoute(
        path: '/album/:id',
        builder: (_, _) => const Text(_atrezoSentinel),
      ),
      GoRoute(
        path: '/catalog/artist/:id',
        builder: (_, GoRouterState s) =>
            CatalogArtistScreen(artistId: s.pathParameters['id']!),
      ),
      GoRoute(
        path: Routes.albumPagePattern,
        builder: (_, GoRouterState s) =>
            AlbumScreen(albumRef: s.pathParameters['ref']!),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        catalogRepositoryProvider.overrideWithValue(_repository()),
        albumRepositoryProvider.overrideWithValue(
          fakeAlbumDetail(id: 'al-1', title: 'Midnight Atlas'),
        ),
        librarySavesRepositoryProvider.overrideWithValue(
          FakeLibrarySavesRepository(),
        ),
        recentlyPlayedControllerProvider.overrideWith(
          () => _FakeRecentlyPlayed(recent),
        ),
      ],
      child: MaterialApp.router(
        theme: shell == MeloraShell.mobile
            ? MeloraTheme.mobile()
            : MeloraTheme.desktop(),
        routerConfig: router,
      ),
    ),
  );
  await tester.pump();
}

Future<void> _settle(WidgetTester tester) async {
  for (int i = 0; i < 10; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
}

void _expectArtistPage() {
  expect(find.text(_atrezoSentinel), findsNothing);
  expect(find.byType(CatalogArtistScreen), findsOneWidget);
  expect(find.text(AppStrings.artistNotFound), findsNothing);
  expect(find.text('Nova Reyes'), findsWidgets);
}

void _expectAlbumPage() {
  expect(find.text(_atrezoSentinel), findsNothing);
  expect(find.byType(AlbumScreen), findsOneWidget);
}

final RecentContext _recentAlbum = RecentContext(
  kind: RecentContextKind.album,
  id: 'al-1',
  title: 'Midnight Atlas',
  artistName: 'Nova Reyes',
  lastPlayedAt: DateTime.utc(2026, 10, 16, 12),
);

final RecentContext _recentArtist = RecentContext(
  kind: RecentContextKind.artist,
  id: 'ar-1',
  title: 'Nova Reyes',
  lastPlayedAt: DateTime.utc(2026, 10, 16, 12),
);

Track _serverTrack() => const Track(
  id: 'server-track-1',
  title: 'Server Song',
  artistId: 'ar-1',
  artistName: 'Nova Reyes',
  albumId: 'al-1',
  albumName: 'Midnight Atlas',
  duration: Duration(minutes: 3),
  artworkId: 'server-track-1',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'variant-key-1',
  assetId: 'asset-1',
);

void main() {
  testWidgets('Go to artist del panel Now playing abre la pagina de catalogo', (
    WidgetTester tester,
  ) async {
    await _pump(
      tester,
      shell: MeloraShell.desktop,
      home: const DesktopNowPlayingPanel(),
    );
    final ProviderContainer container = ProviderScope.containerOf(
      tester.element(find.byType(DesktopNowPlayingPanel)),
    );
    container
        .read(playbackControllerProvider.notifier)
        .playTrack('server-track-1', track: _serverTrack());
    await tester.pump();

    await tester.tap(find.text(AppStrings.nowPlayingGoToArtist));
    await _settle(tester);

    _expectArtistPage();
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Recently played ${shell.name}', () {
      final Widget home = shell == MeloraShell.mobile
          ? const HomeScreen()
          : const DesktopHomeScreen();

      testWidgets('la tarjeta de artista abre la pagina de catalogo', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          home: home,
          recent: <RecentContext>[_recentArtist],
        );

        await tester.tap(find.text(AppStrings.detailKindArtist));
        await _settle(tester);

        _expectArtistPage();
      });

      testWidgets('la tarjeta de album abre la pagina de catalogo', (
        WidgetTester tester,
      ) async {
        await _pump(
          tester,
          shell: shell,
          home: home,
          recent: <RecentContext>[_recentAlbum],
        );

        await tester.tap(find.text('Midnight Atlas'));
        await _settle(tester);

        _expectAlbumPage();
      });
    });
  }

  for (final MeloraShell shell in MeloraShell.values) {
    for (final TrackAction action in <TrackAction>[
      TrackAction.goToArtist,
      TrackAction.goToAlbum,
    ]) {
      testWidgets('${action.name} de una fila del servidor abre catalogo '
          '(${shell.name})', (WidgetTester tester) async {
        final TrackListItem item = trackListItemFromResponse(
          albumDetailFirstRow(
            albumId: 'al-1',
            albumTitle: 'Midnight Atlas',
            artistId: 'ar-1',
          ),
        );
        await _pump(
          tester,
          shell: shell,
          home: Consumer(
            builder: (BuildContext context, WidgetRef ref, _) => TextButton(
              onPressed: () => handleTrackAction(context, ref, item, action),
              child: const Text('GO'),
            ),
          ),
        );

        await tester.tap(find.text('GO'));
        await _settle(tester);

        if (action == TrackAction.goToArtist) {
          _expectArtistPage();
        } else {
          _expectAlbumPage();
        }
      });
    }
  }
}
