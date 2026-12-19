/// Router de escritorio: una pila global tipo navegador, con historial propio para poder ofrecer
/// atrás/adelante (algo que `go_router` no da de fábrica: hacer `pop`
/// descarta la página, no la deja disponible para "adelante").
///
/// `connect` y `login` sí existen en escritorio, fuera del shell.
/// **No existe** la ruta `/profile`: el avatar de la barra de
/// título lleva a `/settings`. `/player` y `/queue` no son rutas: son el
/// panel derecho de `DesktopShell`.
library;

import 'package:flutter/widgets.dart';
import 'package:go_router/go_router.dart';

import 'album_route_observer.dart';
import '../../features/admin/admin_screen.dart';
import '../../features/album/album_screen.dart' as unified_album;
import '../../features/catalog/catalog_artist_screen.dart';
import '../../features/detail/album_screen.dart';
import '../../features/detail/artist_screen.dart';
import '../../features/detail/playlist_screen.dart';
import '../../features/downloads/desktop_downloads_screen.dart';
import '../../features/downloads/needs_pick_screen.dart';
import '../../features/home/desktop_home_screen.dart';
import '../../features/lastfm/lastfm_screen.dart';
import '../../features/recommendations/listenbrainz_screen.dart';
import '../../features/recommendations/recommendations_screen.dart';
import '../../features/library/desktop_library_screen.dart';
import '../../features/search/external_artist_screen.dart';
import '../../features/search/genre_screen.dart';
import '../../features/search/desktop_search_screen.dart';
import '../../features/onboarding/connect_screen.dart';
import '../../features/onboarding/desktop_onboarding_frame.dart';
import '../../features/onboarding/accept_invite_screen.dart';
import '../../features/onboarding/reset_password_screen.dart';
import '../../features/onboarding/login_screen.dart';
import '../../features/onboarding/splash_screen.dart';
import '../../features/playlists/playlist_editor_screen.dart';
import '../../features/settings/desktop_settings_screen.dart';
import '../../features/settings/settings_screen.dart';
import '../../features/shell/desktop_shell.dart';
import '../../features/spotify_import/spotify_import_screen.dart';
import 'routes.dart';

/// Una página del shell de escritorio, sin animación de entrada.
///
/// Cambiar de pantalla aquí no es un gesto de navegación como en móvil: es un
/// clic en el sidebar, y lo único que cambia es el panel central. La
/// transición por defecto de Material (un zoom con fundido de 300 ms) deja
/// durante ese rato la pantalla anterior superpuesta sobre la nueva, que es
/// exactamente lo que no debe pasar en una ventana de escritorio.
GoRoute _instantRoute(String path, Widget Function(GoRouterState) build) {
  return GoRoute(
    path: path,
    pageBuilder: (_, GoRouterState state) =>
        NoTransitionPage<void>(key: state.pageKey, child: build(state)),
  );
}

GoRouter buildDesktopRouter() {
  return GoRouter(
    initialLocation: Routes.splash,
    routes: <RouteBase>[
      GoRoute(path: Routes.splash, builder: (_, _) => const SplashScreen()),
      GoRoute(
        path: Routes.connect,
        builder: (_, _) => const DesktopOnboardingFrame(child: ConnectScreen()),
      ),
      GoRoute(
        path: Routes.login,
        builder: (_, _) => const DesktopOnboardingFrame(child: LoginScreen()),
      ),
      GoRoute(
        path: Routes.acceptInvite,
        builder: (BuildContext context, _) => DesktopOnboardingFrame(
          child: AcceptInviteScreen(
            onCreateAccount:
                ({
                  required String code,
                  required String username,
                  required String password,
                }) => registerWithSession(
                  context,
                  code: code,
                  username: username,
                  password: password,
                ),
          ),
        ),
      ),
      GoRoute(
        path: Routes.resetPassword,
        builder: (_, _) =>
            const DesktopOnboardingFrame(child: ResetPasswordScreen()),
      ),
      ShellRoute(
        observers: <NavigatorObserver>[
          albumRouteObservers[desktopShellObserver],
        ],
        builder: (_, GoRouterState state, Widget child) =>
            DesktopShell(location: state.uri.toString(), child: child),
        routes: <RouteBase>[
          _instantRoute(Routes.home, (_) => const DesktopHomeScreen()),
          _instantRoute(Routes.search, (_) => const DesktopSearchScreen()),
          _instantRoute(
            Routes.library,
            (_) => const DesktopLibraryScreen(tab: DesktopLibraryTab.playlists),
          ),
          _instantRoute(
            Routes.libraryPlaylists,
            (_) => const DesktopLibraryScreen(tab: DesktopLibraryTab.playlists),
          ),
          _instantRoute(
            Routes.libraryAlbums,
            (_) => const DesktopLibraryScreen(tab: DesktopLibraryTab.albums),
          ),
          _instantRoute(
            Routes.libraryArtists,
            (_) => const DesktopLibraryScreen(tab: DesktopLibraryTab.artists),
          ),
          _instantRoute(
            Routes.libraryLiked,
            (_) => const DesktopLibraryScreen(tab: DesktopLibraryTab.liked),
          ),
          _instantRoute(
            Routes.libraryHistory,
            (_) => const DesktopLibraryScreen(tab: DesktopLibraryTab.history),
          ),
          _instantRoute(
            Routes.catalogArtistPattern,
            (GoRouterState state) =>
                CatalogArtistScreen(artistId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.albumPagePattern,
            (GoRouterState state) => unified_album.AlbumScreen(
              albumRef: state.pathParameters['ref']!,
            ),
          ),
          _instantRoute(
            Routes.externalArtistPattern,
            (GoRouterState state) =>
                ExternalArtistScreen(browseId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.genrePattern,
            (GoRouterState state) =>
                GenreScreen(genre: state.pathParameters['genre']!),
          ),
          _instantRoute(
            Routes.playlistNew,
            (GoRouterState state) => PlaylistCreateScreen(
              initialTrackId: state.uri.queryParameters['add'],
            ),
          ),
          _instantRoute(
            Routes.playlistEditPattern,
            (GoRouterState state) =>
                PlaylistEditScreen(playlistId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.albumPattern,
            (GoRouterState state) =>
                AlbumScreen(albumId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.artistPattern,
            (GoRouterState state) =>
                ArtistScreen(artistId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.playlistPattern,
            (GoRouterState state) =>
                PlaylistScreen(playlistId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.mixPattern,
            (GoRouterState state) =>
                MixScreen(mixId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.downloads,
            (_) => const DesktopDownloadsScreen(),
          ),
          _instantRoute(
            Routes.downloadsPickPattern,
            (GoRouterState state) =>
                NeedsPickScreen(trackId: state.pathParameters['requestId']!),
          ),
          _instantRoute(Routes.settings, (_) => const DesktopSettingsScreen()),
          _instantRoute(
            Routes.settingsRecommendations,
            (_) => const RecommendationsScreen(),
          ),
          _instantRoute(
            Routes.settingsRecommendationsListenBrainz,
            (_) => const ListenBrainzScreen(),
          ),
          _instantRoute(
            Routes.settingsLinkedAccountsLastFm,
            (_) => const LastFmScreen(),
          ),
          _instantRoute(
            Routes.settingsSectionPattern,
            (GoRouterState state) => SettingsSectionScreen(
              section: state.pathParameters['section']!,
            ),
          ),
          _instantRoute(Routes.admin, (_) => const DesktopSettingsScreen()),
          _instantRoute(
            Routes.adminSectionPattern,
            (GoRouterState state) =>
                AdminScreen(section: state.pathParameters['section']!),
          ),
          _instantRoute(
            Routes.importSpotify,
            (GoRouterState state) => SpotifyImportScreen(
              initialUrl: state.uri.queryParameters['url'],
            ),
          ),
        ],
      ),
    ],
  );
}
