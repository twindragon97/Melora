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

import '../../features/admin/admin_screen.dart';
import '../../features/catalog/catalog_album_screen.dart';
import '../../features/catalog/catalog_artist_screen.dart';
import '../../features/detail/album_screen.dart';
import '../../features/detail/artist_screen.dart';
import '../../features/detail/playlist_screen.dart';
import '../../features/downloads/desktop_downloads_screen.dart';
import '../../features/downloads/needs_pick_screen.dart';
import '../../features/home/desktop_home_screen.dart';
import '../../features/lastfm/lastfm_screen.dart';
import '../../features/library/desktop_library_screen.dart';
import '../../features/search/external_album_screen.dart';
import '../../features/search/external_artist_screen.dart';
import '../../features/search/genre_screen.dart';
import '../../features/search/desktop_search_screen.dart';
import '../../features/onboarding/connect_screen.dart';
import '../../features/onboarding/desktop_onboarding_frame.dart';
import '../../features/onboarding/login_screen.dart';
import '../../features/onboarding/splash_screen.dart';
import '../../features/playlists/playlist_editor_screen.dart';
import '../../features/settings/desktop_settings_screen.dart';
import '../../features/settings/settings_screen.dart';
import '../../features/shell/desktop_shell.dart';
import '../../features/spotify_import/spotify_import_screen.dart';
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
/// enlace del sidebar, de una pantalla o de un deep link);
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

  /// Una redirección (`context.replace`) sustituye la entrada actual en vez de
  /// añadir otra: así Atrás no cae en la página de paso, que volvería a saltar
  /// y dejaría el historial atascado. Al cambiar la entrada antes del
  /// `replace`, el [recordLocation] posterior ve que ya es la actual y no hace
  /// nada. Sin historial (móvil, donde no se usa) no hace nada.
  void replaceCurrent(String location) {
    if (state.index < 0) {
      return;
    }
    final List<String> entries = <String>[...state.entries];
    entries[state.index] = location;
    state = DesktopHistoryState(entries: entries, index: state.index);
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
      ShellRoute(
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
            Routes.catalogAlbumPattern,
            (GoRouterState state) =>
                CatalogAlbumScreen(albumId: state.pathParameters['id']!),
          ),
          _instantRoute(
            Routes.externalAlbumPattern,
            (GoRouterState state) =>
                ExternalAlbumScreen(browseId: state.pathParameters['id']!),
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
            (_) => const SpotifyImportScreen(),
          ),
        ],
      ),
    ],
  );
}
