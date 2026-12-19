/// Router móvil: `StatefulShellRoute.indexedStack` con cinco ramas (Home,
/// Search, Library, Downloads, Profile), cada una con su propia pila y
/// posición de scroll. `splash`, `connect` y `login` viven fuera
/// del shell, a pantalla completa. `/player` y `/queue` son pantallas
/// completas por encima del shell.
library;

import 'package:flutter/widgets.dart';
import 'package:go_router/go_router.dart';

import '../../features/onboarding/connect_screen.dart';
import '../../features/onboarding/accept_invite_screen.dart';
import '../../features/onboarding/reset_password_screen.dart';
import '../../features/onboarding/login_screen.dart';
import '../../features/album/album_screen.dart' as unified_album;
import '../../features/catalog/catalog_artist_screen.dart';
import '../../features/detail/album_screen.dart';
import '../../features/detail/artist_screen.dart';
import '../../features/detail/playlist_screen.dart';
import '../../features/downloads/downloads_screen.dart';
import '../../features/downloads/needs_pick_screen.dart';
import '../../features/home/home_screen.dart';
import '../../features/player/player_screen.dart';
import '../../features/admin/admin_invitation_detail.dart';
import '../../features/admin/admin_invite_create.dart';
import '../../features/admin/admin_account_queue_screen.dart';
import '../../features/admin/admin_screen.dart';
import '../../features/admin/admin_user_detail.dart';
import '../../features/lastfm/lastfm_screen.dart';
import '../../features/recommendations/listenbrainz_screen.dart';
import '../../features/recommendations/recommendations_screen.dart';
import '../../features/playlists/playlist_editor_screen.dart';
import '../../features/profile/profile_screen.dart';
import '../../features/settings/settings_screen.dart';
import '../../features/spotify_import/spotify_import_screen.dart';
import '../../features/player/queue_screen.dart';
import '../../features/library/library_hub_screen.dart';
import '../../features/library/library_index_screens.dart';
import '../../features/onboarding/splash_screen.dart';
import '../../features/search/external_artist_screen.dart';
import '../../features/search/genre_screen.dart';
import '../../features/search/search_screen.dart';
import '../../features/shell/mobile_shell.dart';
import 'album_route_observer.dart';
import 'routes.dart';

/// Construye las cuatro rutas de detalle (`album/:id`, `artist/:id`,
/// `playlist/:id`, `mix/:id`) que cada rama con navegación profunda
/// necesita para conservar su propia pila: duplicarlas por rama
/// es la forma estándar de dar a cada pestaña un historial independiente
/// con `StatefulShellRoute.indexedStack`.
List<RouteBase> _detailRoutes() => <RouteBase>[
  GoRoute(
    path: Routes.albumPattern,
    builder: (_, GoRouterState state) =>
        AlbumScreen(albumId: state.pathParameters['id']!),
  ),
  GoRoute(
    path: Routes.artistPattern,
    builder: (_, GoRouterState state) =>
        ArtistScreen(artistId: state.pathParameters['id']!),
  ),
  GoRoute(
    path: Routes.playlistPattern,
    builder: (_, GoRouterState state) =>
        PlaylistScreen(playlistId: state.pathParameters['id']!),
  ),
  GoRoute(
    path: Routes.mixPattern,
    builder: (_, GoRouterState state) =>
        MixScreen(mixId: state.pathParameters['id']!),
  ),
  GoRoute(
    path: Routes.albumPagePattern,
    builder: (_, GoRouterState state) =>
        unified_album.AlbumScreen(albumRef: state.pathParameters['ref']!),
  ),
  GoRoute(
    path: Routes.externalArtistPattern,
    builder: (_, GoRouterState state) =>
        ExternalArtistScreen(browseId: state.pathParameters['id']!),
  ),
  GoRoute(
    path: Routes.genrePattern,
    builder: (_, GoRouterState state) =>
        GenreScreen(genre: state.pathParameters['genre']!),
  ),
];

/// Página real de artista del catálogo (sin índice). Viven solo en la rama de Biblioteca y no en `_detailRoutes()`
/// (que las cuatro ramas duplican).
List<RouteBase> _catalogRoutes() => <RouteBase>[
  GoRoute(
    path: Routes.catalogArtistPattern,
    builder: (_, GoRouterState state) =>
        CatalogArtistScreen(artistId: state.pathParameters['id']!),
  ),
];

/// Rutas de ajustes + administración + importación de Spotify, alcanzables
/// desde Profile en móvil.
List<RouteBase> _settingsAndAdminRoutes() => <RouteBase>[
  GoRoute(path: Routes.settings, builder: (_, _) => const SettingsScreen()),
  GoRoute(
    path: Routes.settingsRecommendations,
    builder: (_, _) => const RecommendationsScreen(),
  ),
  GoRoute(
    path: Routes.settingsRecommendationsListenBrainz,
    builder: (_, _) => const ListenBrainzScreen(),
  ),
  GoRoute(
    path: Routes.settingsLinkedAccountsLastFm,
    builder: (_, _) => const LastFmScreen(),
  ),
  GoRoute(
    path: Routes.settingsSectionPattern,
    builder: (_, GoRouterState state) =>
        SettingsSectionScreen(section: state.pathParameters['section']!),
  ),
  GoRoute(
    path: Routes.admin,
    builder: (_, _) => const AdminScreen(section: 'index'),
  ),
  GoRoute(
    path: Routes.adminUserPattern,
    builder: (_, GoRouterState state) =>
        AdminUserDetailScreen(userId: state.pathParameters['userId']!),
  ),
  GoRoute(
    path: Routes.adminAccountQueuePattern,
    builder: (_, GoRouterState state) => AdminAccountQueueScreen(
      accountId: state.pathParameters['userId']!,
      initialName: state.extra as String?,
    ),
  ),
  GoRoute(
    path: Routes.adminInviteNew,
    builder: (_, _) => const InviteUserScreen(),
  ),
  GoRoute(
    path: Routes.adminInvitationPattern,
    builder: (_, GoRouterState state) => AdminInvitationDetailScreen(
      invitationId: state.pathParameters['invitationId']!,
    ),
  ),
  GoRoute(
    path: Routes.adminSectionPattern,
    builder: (_, GoRouterState state) =>
        AdminScreen(section: state.pathParameters['section']!),
  ),
];

GoRouter buildMobileRouter() {
  return GoRouter(
    initialLocation: Routes.splash,
    routes: <RouteBase>[
      GoRoute(path: Routes.splash, builder: (_, _) => const SplashScreen()),
      GoRoute(path: Routes.connect, builder: (_, _) => const ConnectScreen()),
      GoRoute(path: Routes.login, builder: (_, _) => const LoginScreen()),
      GoRoute(
        path: Routes.acceptInvite,
        builder: (BuildContext context, _) => AcceptInviteScreen(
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
      GoRoute(
        path: Routes.resetPassword,
        builder: (_, _) => const ResetPasswordScreen(),
      ),
      GoRoute(path: Routes.player, builder: (_, _) => const PlayerScreen()),
      GoRoute(path: Routes.queue, builder: (_, _) => const QueueScreen()),
      // Fuera del shell a propósito, por dos motivos. Uno: se entra a ellas
      // desde varias pestañas, y una ruta registrada en dos ramas se
      // resuelve siempre en la primera, llevándose al usuario de pestaña.
      // Dos: aquí arriba, `/playlist/new` se compara antes que el
      // `/playlist/:id` de las ramas, que si no lo capturaría como una
      // playlist llamada "new" y enseñaría "no se encuentra".
      GoRoute(
        path: Routes.importSpotify,
        builder: (_, GoRouterState state) =>
            SpotifyImportScreen(initialUrl: state.uri.queryParameters['url']),
      ),
      GoRoute(
        path: Routes.playlistNew,
        builder: (_, GoRouterState state) => PlaylistCreateScreen(
          initialTrackId: state.uri.queryParameters['add'],
        ),
      ),
      GoRoute(
        path: Routes.playlistEditPattern,
        builder: (_, GoRouterState state) =>
            PlaylistEditScreen(playlistId: state.pathParameters['id']!),
      ),
      StatefulShellRoute.indexedStack(
        builder: (_, _, StatefulNavigationShell shell) =>
            MobileShell(navigationShell: shell),
        branches: <StatefulShellBranch>[
          StatefulShellBranch(
            observers: <NavigatorObserver>[
              albumRouteObservers[homeBranchObserver],
            ],
            routes: <RouteBase>[
              GoRoute(path: Routes.home, builder: (_, _) => const HomeScreen()),
              ..._detailRoutes(),
            ],
          ),
          StatefulShellBranch(
            observers: <NavigatorObserver>[
              albumRouteObservers[searchBranchObserver],
            ],
            routes: <RouteBase>[
              GoRoute(
                path: Routes.search,
                builder: (_, _) => const SearchScreen(),
              ),
              ..._detailRoutes(),
            ],
          ),
          StatefulShellBranch(
            // Una rama con `AlbumScreen` necesita saber cuándo vuelve a ser la
            // visible tras desechar la que la tapaba.
            observers: <NavigatorObserver>[
              albumRouteObservers[libraryBranchObserver],
            ],
            routes: <RouteBase>[
              GoRoute(
                path: Routes.library,
                builder: (_, _) => const LibraryHubScreen(),
              ),
              GoRoute(
                path: Routes.libraryPlaylists,
                builder: (_, _) => const LibraryPlaylistsScreen(),
              ),
              GoRoute(
                path: Routes.libraryAlbums,
                builder: (_, _) => const LibraryAlbumsScreen(),
              ),
              GoRoute(
                path: Routes.libraryArtists,
                builder: (_, _) => const LibraryArtistsScreen(),
              ),
              GoRoute(
                path: Routes.libraryLiked,
                builder: (_, _) => const LikedSongsScreen(),
              ),
              GoRoute(
                path: Routes.libraryHistory,
                builder: (_, _) => const HistoryScreen(),
              ),
              ..._catalogRoutes(),
              ..._detailRoutes(),
            ],
          ),
          StatefulShellBranch(
            routes: <RouteBase>[
              GoRoute(
                path: Routes.downloads,
                builder: (_, _) => const DownloadsScreen(),
              ),
              GoRoute(
                path: Routes.downloadsPickPattern,
                builder: (_, GoRouterState state) => NeedsPickScreen(
                  trackId: state.pathParameters['requestId']!,
                ),
              ),
            ],
          ),
          StatefulShellBranch(
            routes: <RouteBase>[
              GoRoute(
                path: Routes.profile,
                builder: (_, _) => const ProfileScreen(),
              ),
              ..._settingsAndAdminRoutes(),
            ],
          ),
        ],
      ),
    ],
  );
}
