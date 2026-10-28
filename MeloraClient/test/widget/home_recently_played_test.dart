// M8 C10: "Recently played" de Home desde el controlador real
// (`m8-library.md` 2.4.2). Vacio no se pinta, album y artista llevan titulo
// y subtitulo, tocar abre su pagina, "Because you played" ya no sale y cerrar
// sesion vacia el estante.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/bootstrap_result.dart';
import 'package:melora_client/data/api/handshake_repository.dart';
import 'package:melora_client/data/api/handshake_result.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/domain/server_artwork.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/detail/playlist_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/playlist_cover.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_auth_repository.dart';
import '../support/fake_handshake_repository.dart';
import '../support/fake_token_store.dart';

final DateTime _when = DateTime.utc(2026, 10, 16, 12);

RecentContext _album() => RecentContext(
  kind: RecentContextKind.album,
  id: 'al-1',
  title: 'Midnight Atlas',
  artistName: 'Nova Reyes',
  lastPlayedAt: _when,
);

RecentContext _artist() => RecentContext(
  kind: RecentContextKind.artist,
  id: 'ar-1',
  title: 'Nova Reyes',
  lastPlayedAt: _when,
);

RecentContext _playlist() => RecentContext(
  kind: RecentContextKind.playlist,
  id: 'pl-1',
  title: 'Gym mix',
  lastPlayedAt: _when,
);

int refreshes = 0;

class _FakeRecentlyPlayedController extends RecentlyPlayedController {
  _FakeRecentlyPlayedController(this.items);

  final List<RecentContext> items;

  @override
  RecentlyPlayedState build() => RecentlyPlayedState(items: items);

  @override
  Future<void> refresh() async => refreshes++;
}

class _FakeRepository implements RecentlyPlayedRepository {
  _FakeRepository(this.items);

  final List<RecentContext> items;

  @override
  Future<RecentlyPlayedResult> fetch({required String baseUrl}) async =>
      RecentlyPlayedSuccess(items);
}

Future<void> _pump(
  WidgetTester tester,
  List<RecentContext> items, {
  required MeloraShell shell,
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
        builder: (_, _) => shell == MeloraShell.mobile
            ? const HomeScreen()
            : const Scaffold(body: DesktopHomeScreen()),
      ),
      GoRoute(
        path: '/playlist/:id',
        builder: (_, GoRouterState s) =>
            PlaylistScreen(playlistId: s.pathParameters['id']!),
      ),
      GoRoute(
        path: '/catalog/artist/:id',
        builder: (_, GoRouterState s) =>
            Text('ARTIST PAGE ${s.pathParameters['id']}'),
      ),
      GoRoute(
        path: Routes.albumPagePattern,
        builder: (_, GoRouterState s) =>
            Text('ALBUM PAGE ${s.pathParameters['ref']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: [
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        recentlyPlayedControllerProvider.overrideWith(
          () => _FakeRecentlyPlayedController(items),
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

void main() {
  testWidgets('Home movil refresca una vez al volver a ser visible', (
    WidgetTester tester,
  ) async {
    refreshes = 0;
    final ValueNotifier<bool> visible = ValueNotifier<bool>(true);
    addTearDown(visible.dispose);
    tester.view.physicalSize = const Size(412, 4000);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(
      ProviderScope(
        overrides: [
          platformOverrideProvider.overrideWithValue(MeloraShell.mobile),
          playbackSchedulerProvider.overrideWithValue((_, _) {}),
          recentlyPlayedControllerProvider.overrideWith(
            () => _FakeRecentlyPlayedController(<RecentContext>[_album()]),
          ),
        ],
        child: MaterialApp(
          theme: MeloraTheme.mobile(),
          home: ValueListenableBuilder<bool>(
            valueListenable: visible,
            builder: (_, bool isVisible, _) =>
                TickerMode(enabled: isVisible, child: const HomeScreen()),
          ),
        ),
      ),
    );
    await tester.pump();
    expect(refreshes, 1);

    visible.value = false;
    await tester.pump();
    expect(refreshes, 1);

    visible.value = true;
    await tester.pump();
    await tester.pump();
    expect(refreshes, 2);

    await tester.pump();
    expect(refreshes, 2);
  });

  testWidgets('Home movil: un reciente playlist pinta el mosaico de sus teselas', (
    WidgetTester tester,
  ) async {
    const List<String> ids = <String>['t-a', 't-b', 't-c', 't-d'];
    await _pump(tester, <RecentContext>[
      RecentContext(
        kind: RecentContextKind.playlist,
        id: 'pl-1',
        title: 'Gym mix',
        lastPlayedAt: _when,
        artworkTiles: <ServerArtwork>[
          for (final String id in ids)
            ServerArtwork(
              artworkId: id,
              state: ServerArtworkState.available,
            ),
        ],
      ),
    ], shell: MeloraShell.mobile);

    final Finder covers = find.byType(PlaylistCover);
    expect(covers, findsOneWidget);
    expect(tester.widget<PlaylistCover>(covers).tiles, ids);
  });

  testWidgets('Home escritorio: un reciente playlist pinta el mosaico', (
    WidgetTester tester,
  ) async {
    const List<String> ids = <String>['t-a', 't-b', 't-c', 't-d'];
    await _pump(tester, <RecentContext>[
      RecentContext(
        kind: RecentContextKind.playlist,
        id: 'pl-1',
        title: 'Gym mix',
        lastPlayedAt: _when,
        artworkTiles: <ServerArtwork>[
          for (final String id in ids)
            ServerArtwork(
              artworkId: id,
              state: ServerArtworkState.available,
            ),
        ],
      ),
    ], shell: MeloraShell.desktop);

    final Finder covers = find.byType(PlaylistCover);
    expect(covers, findsOneWidget);
    expect(tester.widget<PlaylistCover>(covers).tiles, ids);
  });

  for (final MeloraShell shell in MeloraShell.values) {
    group('Home ${shell.name}', () {
      testWidgets('estante vacio no se pinta', (WidgetTester tester) async {
        await _pump(tester, const <RecentContext>[], shell: shell);

        expect(find.text(AppStrings.homeRecentlyPlayed), findsNothing);
      });

      testWidgets('album y artista llevan titulo y subtitulo', (
        WidgetTester tester,
      ) async {
        await _pump(tester, <RecentContext>[_album(), _artist()], shell: shell);

        expect(find.text(AppStrings.homeRecentlyPlayed), findsOneWidget);
        expect(find.text('Midnight Atlas'), findsOneWidget);
        expect(find.text(AppStrings.detailKindArtist), findsOneWidget);
        // El nombre del artista: subtitulo del album y titulo de su tarjeta.
        expect(find.text('Nova Reyes'), findsNWidgets(2));
      });

      testWidgets('tocar un artista abre su pagina', (
        WidgetTester tester,
      ) async {
        await _pump(tester, <RecentContext>[_album(), _artist()], shell: shell);

        await tester.tap(find.text(AppStrings.detailKindArtist));
        await tester.pumpAndSettle();
        expect(find.text('ARTIST PAGE ar-1'), findsOneWidget);
      });

      testWidgets('un reciente playlist abre la pantalla de la playlist', (
        WidgetTester tester,
      ) async {
        await _pump(tester, <RecentContext>[_playlist()], shell: shell);

        expect(find.text('Gym mix'), findsOneWidget);
        expect(find.text(AppStrings.detailKindPlaylist), findsOneWidget);

        await tester.tap(find.text('Gym mix'));
        // La pantalla de destino carga con un indicador que anima sin parar.
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));

        expect(
          find.byWidgetPredicate(
            (Widget w) => w is PlaylistScreen && w.playlistId == 'pl-1',
          ),
          findsOneWidget,
        );
        expect(find.text('ALBUM PAGE pl-1'), findsNothing);
      });

      testWidgets('tocar un album abre su pagina', (WidgetTester tester) async {
        await _pump(tester, <RecentContext>[_album()], shell: shell);

        await tester.tap(find.text('Midnight Atlas'));
        await tester.pumpAndSettle();
        expect(find.text('ALBUM PAGE al-1'), findsOneWidget);
      });
    });
  }

  testWidgets('Because you played no aparece en Home movil', (
    WidgetTester tester,
  ) async {
    await _pump(tester, <RecentContext>[_album()], shell: MeloraShell.mobile);

    expect(find.textContaining('Because you played'), findsNothing);
    expect(find.text(AppStrings.homeNewBadge.toUpperCase()), findsNothing);
  });

  test('cerrar sesion vacia el estante', () async {
    final ProviderContainer container = ProviderContainer(
      overrides: [
        handshakeRepositoryProvider.overrideWithValue(
          FakeHandshakeRepository(
            (_) async => HandshakeResult.success(buildHandshakeResponse()),
          ),
        ),
        authRepositoryProvider.overrideWithValue(
          FakeAuthRepository(
            ({
              required String baseUrl,
              required String username,
              required String password,
              required bool rememberDevice,
              String? deviceName,
              String? platform,
              String? deviceId,
            }) async => LoginSuccess(buildLoginResponse()),
            bootstrapHandler: ({required String baseUrl}) async =>
                BootstrapSuccess(buildBootstrapResponse()),
          ),
        ),
        tokenStoreProvider.overrideWithValue(FakeTokenStore()),
        recentlyPlayedRepositoryProvider.overrideWithValue(
          _FakeRepository(<RecentContext>[_album(), _artist()]),
        ),
      ],
    );
    addTearDown(container.dispose);
    container.listen(recentlyPlayedControllerProvider, (_, _) {});
    final SessionController session = container.read(
      sessionControllerProvider.notifier,
    );
    await session.connect('https://music.melora.io');
    await session.signIn(
      username: 'joel',
      password: 'irrelevant',
      rememberDevice: true,
    );
    await pumpEventQueue();
    expect(
      container.read(recentlyPlayedControllerProvider).items,
      hasLength(2),
    );

    await session.signOut();
    await pumpEventQueue();

    expect(container.read(recentlyPlayedControllerProvider).items, isEmpty);
  });
}
