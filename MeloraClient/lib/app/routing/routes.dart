/// Nombres estables de ruta de toda la app. Nadie escribe una ruta a mano en un widget: siempre una constante
/// de aquí, o uno de los helpers para las rutas con parámetro.
library;

abstract final class Routes {
  Routes._();

  // Fuera del shell, a pantalla completa, en ambas plataformas.
  static const String splash = '/splash';
  static const String connect = '/connect';
  static const String login = '/login';

  /// Aceptar invitación sin sesión. No es `/invite/:code`: esa
  /// ruta es la página web del servidor, no de la app.
  static const String acceptInvite = '/accept-invite';

  /// Canjear un reset de credencial sin sesión. No es `/reset`:
  /// esa es la página web del servidor.
  static const String resetPassword = '/reset-password';

  // Pestañas móvil / entradas de sidebar de escritorio.
  static const String home = '/home';
  static const String search = '/search';
  static const String library = '/library';
  static const String downloads = '/downloads';

  /// Solo existe en móvil: en escritorio el avatar lleva a
  /// [settings] directamente y esta ruta no se registra en
  /// `desktop_router.dart`.
  static const String profile = '/profile';

  static const String albumPattern = '/album/:id';
  static String album(String id) => '/album/$id';

  /// Vista única de álbum. [ref] es `ytm:MPREb_…` o un UUID: un solo segmento,
  /// codificado para que `:` sobreviva al router.
  static const String albumPagePattern = '/albums/:ref';
  static String albumPage(String ref) => '/albums/${Uri.encodeComponent(ref)}';

  /// Vista única de un álbum de YouTube Music a partir de su browse id.
  static String albumPageFromBrowseId(String browseId) =>
      albumPage('ytm:$browseId');

  static const String artistPattern = '/artist/:id';
  static String artist(String id) => '/artist/$id';

  static const String playlistPattern = '/playlist/:id';
  static String playlist(String id) =>
      '/playlist/${Uri.encodeComponent(id)}';

  static const String mixPattern = '/mix/:id';
  static String mix(String id) => '/mix/${Uri.encodeComponent(id)}';

  // El catálogo real vive fuera de `/artist/:id` y `/album/:id` a
  // propósito -- esas siguen sirviendo al mock.
  // No hay índice `/catalog`; se entra por la búsqueda y por las páginas
  // de artista y álbum (el álbum es `Routes.albumPage`).
  static const String catalogArtistPattern = '/catalog/artist/:id';
  static String catalogArtist(String id) => '/catalog/artist/$id';

  /// Artista del proveedor externo, por `browse_id`.
  static const String externalArtistPattern = '/external/artist/:id';
  static String externalArtist(String browseId) => '/external/artist/$browseId';

  /// Página de género (`rock`, `metal`, `classical`).
  static const String genrePattern = '/genre/:genre';
  static String genre(String genre) => '/genre/$genre';

  static const String libraryPlaylists = '/library/playlists';
  static const String libraryAlbums = '/library/albums';
  static const String libraryArtists = '/library/artists';
  static const String libraryLiked = '/library/liked';
  static const String libraryHistory = '/library/history';

  static const String playlistNew = '/playlist/new';

  /// Crear una playlist con esta pista dentro (`initial_track_id`).
  static String playlistNewWithTrack(String trackId) =>
      '/playlist/new?add=${Uri.encodeQueryComponent(trackId)}';

  static const String playlistEditPattern = '/playlist/:id/edit';
  static String playlistEdit(String id) => '/playlist/$id/edit';

  static const String downloadsPickPattern = '/downloads/pick/:requestId';
  static String downloadsPick(String requestId) => '/downloads/pick/$requestId';

  /// Pantalla completa en móvil. **No es una ruta en escritorio**: allí es
  /// el panel derecho (`desktop_shell.dart`).
  static const String player = '/player';

  /// Pantalla completa en móvil. **No es una ruta en escritorio**: allí es
  /// el panel derecho (`desktop_shell.dart`).
  static const String queue = '/queue';

  static const String settings = '/settings';

  static const String settingsSectionPattern = '/settings/:section';
  static String settingsSection(String section) => '/settings/$section';

  static const String settingsRecommendations = '/settings/recommendations';

  static const String settingsRecommendationsListenBrainz =
      '/settings/recommendations/listenbrainz';

  static const String settingsLinkedAccountsLastFm =
      '/settings/linked-accounts/lastfm';

  static const String importSpotify = '/import/spotify';

  /// Abre la importación ya con el enlace pegado: arranca sola.
  static String importSpotifyFrom(String url) => Uri(
    path: importSpotify,
    queryParameters: <String, String>{'url': url},
  ).toString();

  /// Solo visible con permisos. En escritorio es una entrada propia del
  /// sidebar; en móvil se llega desde Profile.
  static const String admin = '/admin';

  static const String adminSectionPattern = '/admin/:section';
  static String adminSection(String section) => '/admin/$section';
  static const String adminUserPattern = '/admin/users/:userId';
  static String adminUser(String userId) => '/admin/users/$userId';

  /// Ficha de una cuenta en la cola de descargas del servidor (móvil 05).
  static const String adminAccountQueuePattern =
      '/admin/queue/accounts/:userId';
  static String adminAccountQueue(String userId) =>
      '/admin/queue/accounts/${Uri.encodeComponent(userId)}';

  /// Raíz de las invitaciones: cuelga de «Users and access» en el sidebar.
  static const String adminInvitations = '/admin/invitations';

  /// Formulario de invitar (móvil 02). Va antes que el patrón de abajo en el
  /// router, que si no lo tomaría por un id.
  static const String adminInviteNew = '/admin/invitations/new';
  static const String adminInvitationPattern = '/admin/invitations/:invitationId';
  static String adminInvitation(String invitationId) =>
      '/admin/invitations/${Uri.encodeComponent(invitationId)}';
}
