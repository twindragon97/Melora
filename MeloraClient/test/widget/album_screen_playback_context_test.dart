// Reproducir desde `AlbumScreen` manda el contexto según la clase de
// referencia (M8 C1; M10 v2 C7, D-215): un álbum del servidor `album`, uno de
// YouTube Music `external_album`. La cola dice «Playing from <álbum>» y apunta
// a `Routes.albumPage(ref)`; la tarjeta de Recently played abre esa ruta.

import 'package:flutter/material.dart' hide SearchController;
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:go_router/go_router.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/app/routing/routes.dart';
import 'package:melora_client/app/theme/melora_shell.dart';
import 'package:melora_client/data/api/album_page.dart';
import 'package:melora_client/data/api/external_page_repository.dart';
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/album_page_json.dart';
import '../support/album_screen_harness.dart';
import '../support/fake_album_repository.dart';
import '../support/search_screen_fixtures.dart';
import '../support/ytm_album_fixture.dart';

const String _browseId = 'MPREb_abc';

class _SeededRecentlyPlayed extends RecentlyPlayedController {
  _SeededRecentlyPlayed(this.items);

  final List<RecentContext> items;

  @override
  RecentlyPlayedState build() => RecentlyPlayedState(items: items);

  @override
  Future<void> refresh() async {}
}

FakeAlbumRepository _serverAlbum() =>
    FakeAlbumRepository(<String, ExternalPageResult<AlbumPage>>{
      'al-1': ExternalPageSuccess<AlbumPage>(
        AlbumPage.fromJson(
          albumPageJson(items: <Map<String, dynamic>>[localTrackRowFixture()]),
        ),
      ),
    });

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets('un álbum del servidor manda `album` y apunta a su página', (
        tester,
      ) async {
        final ProviderContainer container = await pumpAlbumScreen(
          tester,
          shell: shell,
          albums: _serverAlbum(),
          albumRef: 'al-1',
        );

        await tester.tap(find.text('Thunderstruck'));
        await tester.pump();
        expect(
          container.read(playbackControllerProvider).playbackContext,
          const PlaybackContext.album('al-1'),
        );

        await tester.tap(find.text(AppStrings.albumPlay));
        await tester.pump();
        expect(
          container.read(queueControllerProvider).playingFromRouteTarget,
          Routes.albumPage('al-1'),
        );
      });

      testWidgets(
        'play en un álbum ytm manda external_album y titula la cola',
        (tester) async {
          final ProviderContainer container = await pumpAlbumScreen(
            tester,
            shell: shell,
            albums: fakeYtmAlbum(
              browseId: _browseId,
              items: <Map<String, dynamic>>[localTrackRowFixture()],
            ),
            albumRef: ytmAlbumRef(_browseId),
          );

          await tester.tap(find.text(AppStrings.albumPlay));
          await tester.pump();

          expect(
            container.read(playbackControllerProvider).playbackContext,
            const PlaybackContext.externalAlbum(
              browseId: _browseId,
              title: 'Live Album',
            ),
          );
          final QueueState queue = container.read(queueControllerProvider);
          expect(queue.playingFromLabel, 'Live Album');
          expect(
            queue.playingFromRouteTarget,
            Routes.albumPage('ytm:$_browseId'),
          );
        },
      );

      testWidgets('la tarjeta external_album abre la página del álbum', (
        tester,
      ) async {
        sizeViewFor(tester, shell);
        final GoRouter router = GoRouter(
          routes: <RouteBase>[
            GoRoute(
              path: '/',
              builder: (_, _) => shell == MeloraShell.desktop
                  ? const Scaffold(body: DesktopHomeScreen())
                  : const HomeScreen(),
            ),
            GoRoute(
              path: Routes.albumPagePattern,
              builder: (_, GoRouterState s) =>
                  Text('ALBUM ${s.pathParameters['ref']}'),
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
                () => _SeededRecentlyPlayed(<RecentContext>[
                  RecentContext.externalAlbum(
                    id: _browseId,
                    title: 'Live Album',
                    lastPlayedAt: DateTime.utc(2026, 10, 18),
                  ),
                ]),
              ),
            ],
            child: MaterialApp.router(
              theme: themeFor(shell),
              routerConfig: router,
            ),
          ),
        );
        await tester.pump();

        expect(find.text('Live Album'), findsOneWidget);
        await tester.tap(find.text('Live Album'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));

        expect(find.text('ALBUM ytm:$_browseId'), findsOneWidget);
      });
    });
  }
}
