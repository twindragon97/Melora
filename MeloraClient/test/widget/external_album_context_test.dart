// M10 v2 C7 (D-215): reproducir desde una página de álbum de YouTube Music
// manda el contexto `external_album`, la cola dice «Playing from <álbum>» y la
// tarjeta de Recently played abre la página externa. Las dos shells. Se
// comprueba el widget de destino, no la cadena de la ruta.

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
import 'package:melora_client/domain/playback_context.dart';
import 'package:melora_client/domain/recent_context.dart';
import 'package:melora_client/features/home/desktop_home_screen.dart';
import 'package:melora_client/features/home/home_screen.dart';
import 'package:melora_client/features/search/external_album_screen.dart';
import 'package:melora_client/state/external_page_providers.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/recently_played_controller.dart';
import 'package:melora_client/ui/strings/app_strings.dart';

import '../support/fake_external_page_repository.dart';
import '../support/search_screen_fixtures.dart';

const String _browseId = 'MPREb_abc';

class _SeededRecentlyPlayed extends RecentlyPlayedController {
  _SeededRecentlyPlayed(this.items);

  final List<RecentContext> items;

  @override
  RecentlyPlayedState build() => RecentlyPlayedState(items: items);

  @override
  Future<void> refresh() async {}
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

void main() {
  for (final MeloraShell shell in MeloraShell.values) {
    group(shell.name, () {
      testWidgets(
        'play desde la página manda external_album y titula la cola',
        (tester) async {
          _sizeFor(tester, shell);
          final FakeExternalPageRepository repository =
              FakeExternalPageRepository(
                albumResult: ExternalPageSuccess<ExternalAlbumPage>(
                  ExternalAlbumPage.fromJson(<String, dynamic>{
                    'album': <String, dynamic>{
                      'browse_id': _browseId,
                      'title': 'Live Album',
                      'artists': <dynamic>['AC/DC'],
                      'year': 1992,
                    },
                    'tracks': <dynamic>[localTrackRowFixture()],
                    'external': <String, dynamic>{'status': 'ok'},
                  }),
                ),
              );
          final ProviderContainer container = ProviderContainer(
            overrides: [
              platformOverrideProvider.overrideWithValue(shell),
              playbackSchedulerProvider.overrideWithValue((_, _) {}),
              externalAlbumPageProvider.overrideWith(
                (ref, String id) async =>
                    repository.album(baseUrl: 'http://x', browseId: id),
              ),
            ],
          );
          addTearDown(container.dispose);
          await tester.pumpWidget(
            UncontrolledProviderScope(
              container: container,
              child: MaterialApp(
                theme: _themeFor(shell),
                home: const Scaffold(
                  body: ExternalAlbumScreen(browseId: _browseId),
                ),
              ),
            ),
          );
          await tester.pump();
          await tester.pump();

          await tester.tap(find.text(AppStrings.albumPlay));
          await tester.pump();

          expect(
            container.read(playbackControllerProvider).playbackContext,
            const PlaybackContext.externalAlbum(
              browseId: _browseId,
              title: 'Live Album',
            ),
          );
          expect(
            container.read(queueControllerProvider).playingFromLabel,
            'Live Album',
          );
        },
      );

      testWidgets('la tarjeta external_album abre la página externa', (
        tester,
      ) async {
        _sizeFor(tester, shell);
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
                  Text('EXTERNAL ${s.pathParameters['ref']}'),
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
              theme: _themeFor(shell),
              routerConfig: router,
            ),
          ),
        );
        await tester.pump();

        expect(find.text('Live Album'), findsOneWidget);
        await tester.tap(find.text('Live Album'));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));

        expect(find.text('EXTERNAL ytm:$_browseId'), findsOneWidget);
      });
    });
  }
}
