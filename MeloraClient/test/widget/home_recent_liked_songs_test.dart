// M10 C15 (D-196): Liked Songs en «Recently played» de Home y en el «Open» de
// la cola. Las dos shells. Se comprueba el **widget** de destino, no la cadena
// de la ruta (lección de M8): una ruta que no existe o que lleva a otra
// pantalla no puede pasar por buena.

import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_riverpod/misc.dart' show Override;
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/app/theme/melora_theme.dart';
import 'package:melora_client/data/api/library_saves_repository.dart';
import 'package:melora_client/data/api/recently_played_repository.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/library/desktop_library_screen.dart';
import 'package:melora_client/features/library/library_index_screens.dart';
import 'package:melora_client/features/player/queue_screen.dart';
import 'package:melora_client/features/shell/desktop_queue_panel.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/state/server_catalog_controller.dart';
import 'package:melora_client/state/session_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_followed_artists_view_store.dart';
import '../support/fake_library_saves_repository.dart';
import '../support/fake_liked_view_sort_store.dart';
import '../support/fake_record_store.dart';
import '../support/fake_saved_albums_view_store.dart';
import '../support/fake_signed_in_session.dart';
import '../support/playlist_download_fakes.dart';
import '../support/playlist_rows.dart';

/// El cuerpo de `GET /me/recently-played` con un `kind` que este cliente no
/// conoce en medio, entre un álbum y Liked Songs.
Map<String, dynamic> _bodyWithUnknownKind() => <String, dynamic>{
  'items': <Map<String, dynamic>>[
    <String, dynamic>{
      'kind': 'album',
      'album': <String, dynamic>{
        'id': 'al-1',
        'title': 'Midnight Atlas',
        'artist': <String, dynamic>{'name': 'Nova Reyes'},
      },
      'last_played_at': '2026-10-18T10:00:00Z',
    },
    <String, dynamic>{
      'kind': 'podcast',
      'podcast': <String, dynamic>{'id': 'po-1', 'title': 'Un podcast'},
      'last_played_at': '2026-10-18T09:00:00Z',
    },
    <String, dynamic>{
      'kind': 'liked_songs',
      'liked_songs': <String, dynamic>{'track_count': 12},
      'last_played_at': '2026-10-18T08:00:00Z',
    },
  ],
};

class _SeededRecentlyPlayed extends RecentlyPlayedController {
  _SeededRecentlyPlayed(this.items);

  final List<RecentContext> items;

  @override
  RecentlyPlayedState build() => RecentlyPlayedState(items: items);

  @override
  Future<void> refresh() async {}
}

LikedTrackEntry _likedEntry(String trackId) => LikedTrackEntry(
  addedAt: DateTime.utc(2026, 10, 18),
  row: buildPlaylistEntry(
    'liked-$trackId',
    trackId,
    availability: Availability.available,
  ).row,
);

List<Override> _savesOverrides(FakeLibrarySavesRepository server) => <Override>[
  librarySavesRepositoryProvider.overrideWithValue(server),
  likedViewSortStoreProvider.overrideWithValue(FakeLikedViewSortStore()),
  savedAlbumsViewStoreProvider.overrideWithValue(FakeSavedAlbumsViewStore()),
  followedArtistsViewStoreProvider.overrideWithValue(
    FakeFollowedArtistsViewStore(),
  ),
  albumPollSchedulerProvider.overrideWithValue(ManualPollScheduler().call),
  listenOutboxStoreProvider.overrideWithValue(FakeRecordStore()),
];

/// La pantalla (móvil) o pestaña (escritorio) Liked **real**, tal como la
/// montan los routers de producción.
Widget _realLiked(MeloraShell shell) => shell == MeloraShell.desktop
    ? const DesktopLibraryScreen(tab: DesktopLibraryTab.liked)
    : const LikedSongsScreen();

Finder _realLikedFinder(MeloraShell shell) => shell == MeloraShell.desktop
    ? find.byWidgetPredicate(
        (Widget w) =>
            w is DesktopLibraryScreen && w.tab == DesktopLibraryTab.liked,
      )
    : find.byType(LikedSongsScreen);

void _sizeView(WidgetTester tester, MeloraShell shell) {
  tester.view.physicalSize = shell == MeloraShell.desktop
      ? const Size(1400, 4000)
      : const Size(412, 4000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

ThemeData _theme(MeloraShell shell) =>
    shell == MeloraShell.desktop ? MeloraTheme.desktop() : MeloraTheme.mobile();

Future<void> _pumpHome(
  WidgetTester tester,
  MeloraShell shell,
  List<RecentContext> items,
) async {
  _sizeView(tester, shell);
  FakeSignedInSession.userId = 'user-a';
  final GoRouter router = GoRouter(
    routes: <RouteBase>[
      GoRoute(
        path: '/',
        builder: (_, _) => shell == MeloraShell.desktop
            ? const Scaffold(body: DesktopHomeScreen())
            : const HomeScreen(),
      ),
      GoRoute(path: Routes.libraryLiked, builder: (_, _) => _realLiked(shell)),
      GoRoute(
        path: Routes.catalogAlbumPattern,
        builder: (_, GoRouterState s) =>
            Text('ALBUM PAGE ${s.pathParameters['id']}'),
      ),
    ],
  );
  addTearDown(router.dispose);
  await tester.pumpWidget(
    ProviderScope(
      overrides: <Override>[
        platformOverrideProvider.overrideWithValue(shell),
        playbackSchedulerProvider.overrideWithValue((_, _) {}),
        recentlyPlayedControllerProvider.overrideWith(
          () => _SeededRecentlyPlayed(items),
        ),
        ..._savesOverrides(
          FakeLibrarySavesRepository(likedEntries: <LikedTrackEntry>[]),
        ),
      ],
      child: MaterialApp.router(theme: _theme(shell), routerConfig: router),
    ),
  );
  await tester.pump();
}

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group('Home ${shell.name}', () {
      testWidgets(
        'la tarjeta liked_songs pinta «Liked Songs» y abre Liked real',
        (WidgetTester tester) async {
          await _pumpHome(tester, shell, <RecentContext>[
            RecentContext.likedSongs(lastPlayedAt: DateTime.utc(2026, 10, 18)),
          ]);

          expect(find.text(AppStrings.homeRecentlyPlayed), findsOneWidget);
          expect(find.text(AppStrings.playingFromLikedSongs), findsOneWidget);
          expect(find.byIcon(Icons.favorite_rounded), findsWidgets);
          expect(_realLikedFinder(shell), findsNothing);

          await tester.tap(find.text(AppStrings.playingFromLikedSongs));
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 300));

          expect(_realLikedFinder(shell), findsOneWidget);
        },
      );

      testWidgets('un kind desconocido no rompe el estante', (
        WidgetTester tester,
      ) async {
        await _pumpHome(
          tester,
          shell,
          parseRecentlyPlayed(_bodyWithUnknownKind()),
        );

        expect(tester.takeException(), isNull);
        expect(find.text(AppStrings.homeRecentlyPlayed), findsOneWidget);
        expect(find.text('Midnight Atlas'), findsOneWidget);
        expect(find.text(AppStrings.playingFromLikedSongs), findsOneWidget);
        expect(find.text('Un podcast'), findsNothing);
      });
    });

    group('Cola ${shell.name}', () {
      testWidgets('«Open» con contexto Liked abre Liked real', (
        WidgetTester tester,
      ) async {
        _sizeView(tester, shell);
        FakeSignedInSession.userId = 'user-a';
        final GoRouter router = GoRouter(
          initialLocation: Routes.libraryLiked,
          routes: <RouteBase>[
            GoRoute(
              path: Routes.libraryLiked,
              builder: (_, _) => _realLiked(shell),
            ),
            GoRoute(
              path: Routes.queue,
              builder: (_, _) => shell == MeloraShell.desktop
                  ? const Scaffold(
                      body: SizedBox(
                        width: 320,
                        height: 700,
                        child: DesktopQueuePanel(),
                      ),
                    )
                  : const QueueScreen(),
            ),
          ],
        );
        addTearDown(router.dispose);
        await tester.pumpWidget(
          ProviderScope(
            overrides: <Override>[
              platformOverrideProvider.overrideWithValue(shell),
              sessionControllerProvider.overrideWith(FakeSignedInSession.new),
              playbackSchedulerProvider.overrideWithValue((_, _) {}),
              ..._savesOverrides(
                FakeLibrarySavesRepository(
                  likedEntries: <LikedTrackEntry>[_likedEntry('a')],
                ),
              ),
            ],
            child: MaterialApp.router(
              theme: _theme(shell),
              routerConfig: router,
            ),
          ),
        );
        for (int i = 0; i < 10; i++) {
          await tester.pump(const Duration(milliseconds: 100));
        }

        // Play desde Liked: la cola nace con el «Playing from» real.
        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();
        router.go(Routes.queue);
        await tester.pump();
        await tester.pump(const Duration(seconds: 2));
        expect(_realLikedFinder(shell), findsNothing);
        expect(find.text(AppStrings.playingFromLikedSongs), findsWidgets);

        await tester.tap(find.text(AppStrings.queueOpen));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));

        expect(_realLikedFinder(shell), findsOneWidget);
      });
    });
  }

  test('un kind desconocido se salta y el resto del estante se conserva', () {
    final List<RecentContext> items = parseRecentlyPlayed(
      _bodyWithUnknownKind(),
    );

    expect(items.map((RecentContext c) => c.kind), <RecentContextKind>[
      RecentContextKind.album,
      RecentContextKind.likedSongs,
    ]);
  });
}
