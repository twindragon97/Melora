/// Router de escritorio: una pila global tipo navegador (`m0-client-
/// architecture.md` §9.2, `D-17`), con historial propio para poder ofrecer
/// atrás/adelante (algo que `go_router` no da de fábrica: hacer `pop`
/// descarta la página, no la deja disponible para "adelante").
///
/// `connect` y `login` sí existen en escritorio (`D-19`), fuera del shell.
/// **No existe** la ruta `/profile` (`D-20`): el avatar de la barra de
/// título lleva a `/settings`. `/player` y `/queue` no son rutas: son el
/// panel derecho de `DesktopShell`.
library;

import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:go_router/go_router.dart';

import '../../features/common/placeholder_screen.dart';
import '../../features/onboarding/splash_screen.dart';
import '../../features/shell/desktop_shell.dart';
import '../../ui/strings/app_strings.dart';
import 'routes.dart';

/// Historial de navegación de escritorio: una lista de ubicaciones y un
/// índice dentro de ella, igual que el historial de un navegador.
class DesktopHistoryState {
  const DesktopHistoryState({required this.entries, required this.index});

  final List<String> entries;
  final int index;

  String? get current => entries.isEmpty ? null : entries[index];
  bool get canGoBack => index > 0;
  bool get canGoForward => entries.isNotEmpty && index < entries.length - 1;
}

/// Notifier del historial. [recordLocation] se llama cada vez que
/// `DesktopShell` recibe una ubicación nueva de `go_router` (venga de un
/// enlace del sidebar, de un `PlaceholderScreen` o de un deep link);
/// [back]/[forward] mueven el índice sin volver a registrar la ubicación a
/// la que se llega, para no confundir "ir hacia atrás" con "navegar a un
/// sitio nuevo" (lo que rompería la pila de "adelante").
class DesktopHistoryController extends Notifier<DesktopHistoryState> {
  bool _suppressNextRecord = false;

  @override
  DesktopHistoryState build() =>
      const DesktopHistoryState(entries: <String>[], index: -1);

  void recordLocation(String location) {
    if (_suppressNextRecord) {
      _suppressNextRecord = false;
      return;
    }
    if (state.current == location) {
      return;
    }
    final List<String> truncated = state.index >= 0
        ? state.entries.sublist(0, state.index + 1)
        : const <String>[];
    state = DesktopHistoryState(
      entries: <String>[...truncated, location],
      index: truncated.length,
    );
  }

  String? back() {
    if (!state.canGoBack) {
      return null;
    }
    _suppressNextRecord = true;
    state = DesktopHistoryState(entries: state.entries, index: state.index - 1);
    return state.current;
  }

  String? forward() {
    if (!state.canGoForward) {
      return null;
    }
    _suppressNextRecord = true;
    state = DesktopHistoryState(entries: state.entries, index: state.index + 1);
    return state.current;
  }
}

final NotifierProvider<DesktopHistoryController, DesktopHistoryState>
desktopHistoryProvider =
    NotifierProvider<DesktopHistoryController, DesktopHistoryState>(
      DesktopHistoryController.new,
    );

GoRouter buildDesktopRouter() {
  return GoRouter(
    initialLocation: Routes.splash,
    routes: <RouteBase>[
      GoRoute(path: Routes.splash, builder: (_, _) => const SplashScreen()),
      GoRoute(
        path: Routes.connect,
        builder: (_, _) => const PlaceholderScreen(
          title: AppStrings.connectTitle,
          links: <PlaceholderLink>[
            PlaceholderLink(AppStrings.loginTitle, Routes.login),
          ],
        ),
      ),
      GoRoute(
        path: Routes.login,
        builder: (_, _) => const PlaceholderScreen(
          title: AppStrings.loginTitle,
          links: <PlaceholderLink>[
            PlaceholderLink(AppStrings.navHome, Routes.home),
          ],
        ),
      ),
      ShellRoute(
        builder: (_, GoRouterState state, Widget child) =>
            DesktopShell(location: state.uri.toString(), child: child),
        routes: <RouteBase>[
          GoRoute(
            path: Routes.home,
            builder: (_, _) => PlaceholderScreen(
              title: AppStrings.homeTitle,
              links: <PlaceholderLink>[
                PlaceholderLink(
                  AppStrings.screenTitleAlbum,
                  Routes.album('album-acdc-back-in-black'),
                ),
                PlaceholderLink(
                  AppStrings.screenTitleArtist,
                  Routes.artist('artist-acdc'),
                ),
              ],
            ),
          ),
          GoRoute(
            path: Routes.search,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.searchTitle),
          ),
          GoRoute(
            path: Routes.library,
            builder: (_, _) => const PlaceholderScreen(
              title: AppStrings.libraryTitle,
              links: <PlaceholderLink>[
                PlaceholderLink(
                  AppStrings.libraryPlaylists,
                  Routes.libraryPlaylists,
                ),
                PlaceholderLink(AppStrings.libraryAlbums, Routes.libraryAlbums),
                PlaceholderLink(
                  AppStrings.libraryArtists,
                  Routes.libraryArtists,
                ),
                PlaceholderLink(
                  AppStrings.libraryLikedSongs,
                  Routes.libraryLiked,
                ),
                PlaceholderLink(
                  AppStrings.libraryHistory,
                  Routes.libraryHistory,
                ),
              ],
            ),
          ),
          GoRoute(
            path: Routes.libraryPlaylists,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.libraryPlaylists),
          ),
          GoRoute(
            path: Routes.libraryAlbums,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.libraryAlbums),
          ),
          GoRoute(
            path: Routes.libraryArtists,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.libraryArtists),
          ),
          GoRoute(
            path: Routes.libraryLiked,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.libraryLikedSongs),
          ),
          GoRoute(
            path: Routes.libraryHistory,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.libraryHistory),
          ),
          GoRoute(
            path: Routes.playlistNew,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.createPlaylist),
          ),
          GoRoute(
            path: Routes.playlistEditPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.screenTitleEditPlaylist} '
                  '${state.pathParameters['id']}',
            ),
          ),
          GoRoute(
            path: Routes.albumPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.screenTitleAlbum} ${state.pathParameters['id']}',
            ),
          ),
          GoRoute(
            path: Routes.artistPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.screenTitleArtist} ${state.pathParameters['id']}',
            ),
          ),
          GoRoute(
            path: Routes.playlistPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.screenTitlePlaylist} '
                  '${state.pathParameters['id']}',
            ),
          ),
          GoRoute(
            path: Routes.mixPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.screenTitleMix} ${state.pathParameters['id']}',
            ),
          ),
          GoRoute(
            path: Routes.downloads,
            builder: (_, _) => PlaceholderScreen(
              title: AppStrings.downloadsTitle,
              links: <PlaceholderLink>[
                PlaceholderLink(
                  AppStrings.needsPickTitle,
                  Routes.downloadsPick('demo-request-1'),
                ),
              ],
            ),
          ),
          GoRoute(
            path: Routes.downloadsPickPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.needsPickTitle} '
                  '${state.pathParameters['requestId']}',
            ),
          ),
          GoRoute(
            path: Routes.settings,
            builder: (_, _) => const PlaceholderScreen(
              title: AppStrings.navSettings,
              links: <PlaceholderLink>[
                PlaceholderLink(
                  AppStrings.lastFmTitle,
                  Routes.settingsLinkedAccountsLastFm,
                ),
              ],
            ),
          ),
          GoRoute(
            path: Routes.settingsLinkedAccountsLastFm,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.lastFmTitle),
          ),
          GoRoute(
            path: Routes.settingsSectionPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.navSettings} · '
                  '${state.pathParameters['section']}',
            ),
          ),
          GoRoute(
            path: Routes.admin,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.navAdmin),
          ),
          GoRoute(
            path: Routes.adminSectionPattern,
            builder: (_, GoRouterState state) => PlaceholderScreen(
              title:
                  '${AppStrings.navAdmin} · ${state.pathParameters['section']}',
            ),
          ),
          GoRoute(
            path: Routes.importSpotify,
            builder: (_, _) =>
                const PlaceholderScreen(title: AppStrings.spotifyImportTitle),
          ),
        ],
      ),
    ],
  );
}
