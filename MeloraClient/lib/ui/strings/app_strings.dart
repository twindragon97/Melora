import '../../app/theme/melora_shell.dart';
import '../../domain/admin.dart';
import '../../domain/track.dart';

/// Catálogo único de textos de UI de Melora.
///
/// Todo el texto de interfaz vive aquí, agrupado por pantalla, en inglés.
/// M0 entrega solo inglés (estructurado para añadir castellano después,
/// ver `m0-client-architecture.md` §13.2). Ningún widget declara un
/// literal de texto de UI por su cuenta.
///
/// Este bloque (B1) siembra el catálogo con los textos que ya exige la
/// especificación (estados de pista, textos con divergencia móvil/desktop
/// explícita) y con los títulos y textos de apoyo del inventario de
/// pantallas de §9. Cada bloque de `features/` que implemente una pantalla
/// añade aquí los textos que le falten: ninguno debe escribirse en el
/// widget.
abstract final class AppStrings {
  AppStrings._();

  // ---------------------------------------------------------------------
  // Estados de disponibilidad de pista (tabla de §4). Divergen entre
  // móvil y desktop.
  // ---------------------------------------------------------------------

  static String availabilityLabel(
    Availability availability,
    MeloraShell shell,
  ) {
    final bool isMobile = shell == MeloraShell.mobile;
    switch (availability) {
      case Availability.available:
        return isMobile ? 'On your server' : 'On server';
      case Availability.downloading:
        return 'Downloading';
      case Availability.queued:
        return 'Queued';
      case Availability.matching:
        return 'Matching…';
      case Availability.needsPick:
        return 'Needs your pick';
      case Availability.failed:
        return 'Failed';
      case Availability.notAvailable:
        return isMobile ? 'Not on your server' : 'Not on server';
    }
  }

  /// Aviso de que el audio descargado vive en el servidor, no en el
  /// dispositivo del usuario. Diverge entre móvil ("phone") y desktop
  /// ("this computer").
  static String savedToServerNotYourDevice(MeloraShell shell) {
    return shell == MeloraShell.mobile
        ? 'Saved to your server, not your phone'
        : 'Saved to your server, not this computer';
  }

  // ---------------------------------------------------------------------
  // Acciones de pista (`D-11`), comunes a hoja inferior móvil y menú
  // contextual de desktop.
  // ---------------------------------------------------------------------

  static const String actionPlay = 'Play';
  static const String actionPlayNext = 'Play next';
  static const String actionAddToQueue = 'Add to queue';
  static const String actionAddToPlaylist = 'Add to playlist';
  static const String actionLike = 'Like';
  static const String actionUnlike = 'Unlike';
  static const String actionGoToAlbum = 'Go to album';
  static const String actionGoToArtist = 'Go to artist';
  static const String actionDownload = 'Download';
  static const String actionCancelDownload = 'Cancel download';
  static const String actionRetryDownload = 'Try again';
  static const String actionChoosePick = 'Choose version';
  static const String actionReprioritise = 'Move up in queue';

  /// Píldora corta de `needsPick` dentro de una fila ("Choose" en el
  /// prototipo). El menú y la hoja usan el texto largo, [actionChoosePick].
  static const String rowActionChoose = 'Choose';

  // ---------------------------------------------------------------------
  // Confianza de coincidencia (`D-33`): nunca un porcentaje.
  // ---------------------------------------------------------------------

  static const String matchConfidenceHigh = 'High';
  static const String matchConfidenceMedium = 'Medium';
  static const String matchConfidenceLow = 'Low';

  // ---------------------------------------------------------------------
  // Bloque B4a: primitivas del design system.
  // ---------------------------------------------------------------------

  /// Etiqueta que marca una sección como privada del usuario actual
  /// (`section_header.dart`).
  static const String sectionOnlyYours = 'Only yours';

  /// Título y mensaje genéricos de `RestrictedState`: explican que faltan
  /// permisos sin revelar qué contiene la sección restringida.
  static const String restrictedStateTitle = 'Restricted';
  static const String restrictedStateMessage =
      "You don't have permission to view this section";

  // Línea de datos de `download_bar.dart`. Solo se usan los campos que
  // `DownloadProgress` realmente trae: el widget nunca inventa un dato.
  static const String downloadBarSizeUnit = 'MB';
  static const String downloadBarSpeedUnit = 'MB/s';
  static const String downloadBarOf = '/';
  static const String downloadBarSegmentSeparator = ' · ';

  static String downloadBarSizeLabel({
    required int downloadedBytes,
    required int totalBytes,
  }) {
    final double downloadedMb = downloadedBytes / (1000 * 1000);
    final double totalMb = totalBytes / (1000 * 1000);
    return '${downloadedMb.toStringAsFixed(1)} $downloadBarSizeUnit '
        '$downloadBarOf ${totalMb.toStringAsFixed(1)} $downloadBarSizeUnit';
  }

  static String downloadBarSpeedLabel(double bytesPerSecond) {
    final double megabytesPerSecond = bytesPerSecond / (1000 * 1000);
    return '${megabytesPerSecond.toStringAsFixed(1)} $downloadBarSpeedUnit';
  }

  /// "ETA 4s", como en el prototipo (M:L1135). Por encima del minuto,
  /// "ETA 3m 05s".
  static String downloadBarEtaLabel(int etaSeconds) {
    if (etaSeconds < 60) {
      return 'ETA ${etaSeconds}s';
    }
    final int minutes = etaSeconds ~/ 60;
    final String seconds = (etaSeconds % 60).toString().padLeft(2, '0');
    return 'ETA ${minutes}m ${seconds}s';
  }

  // ---------------------------------------------------------------------
  // Bloque B4b: filas de pista y tarjetas.
  // ---------------------------------------------------------------------

  /// Insignia de `MixCard`.
  static const String mixBadgeLabel = 'Mix';

  // Cabecera de `TrackTableRow` (desktop). Las columnas de acción, ♥ y ✕
  // no llevan texto de cabecera, solo espacio reservado.
  static const String trackTableColumnIndex = '#';
  static const String trackTableColumnTitle = 'Title';
  static const String trackTableColumnAlbum = 'Album';
  static const String trackTableColumnState = 'State';
  static const String trackTableColumnDuration = 'Time';

  /// Duración de una pista en `m:ss`, para la columna Time de la tabla y la
  /// fila compacta de móvil.
  static String trackDurationLabel(Duration duration) {
    final int minutes = duration.inMinutes;
    final int seconds = duration.inSeconds % 60;
    final String paddedSeconds = seconds.toString().padLeft(2, '0');
    return '$minutes:$paddedSeconds';
  }

  /// Etiqueta del contador `cancelled` del resumen agregado de descargas
  /// (`hero_header.dart`). `Availability` no tiene un estado "cancelled"
  /// propio (ver `domain/track_list.dart`), así que no sale de
  /// `availabilityLabel`.
  static const String downloadSummaryCancelledLabel = 'Cancelled';

  // ---------------------------------------------------------------------
  // Navegación (pestañas móviles y entradas de sidebar de desktop).
  // ---------------------------------------------------------------------

  static const String navHome = 'Home';
  static const String navSearch = 'Search';
  static const String navLibrary = 'Library';
  static const String navDownloads = 'Downloads';
  static const String navProfile = 'Profile';
  static const String navSettings = 'Settings';
  static const String navAdmin = 'Administration';

  // ---------------------------------------------------------------------
  // 1. Splash. Textos del prototipo (`STR.en`, M:L904).
  // ---------------------------------------------------------------------

  static const String splashTagline = 'Your music, your way';

  // ---------------------------------------------------------------------
  // 2. Connect to your server.
  // ---------------------------------------------------------------------

  static const String connectTitle = 'Connect to your server';
  static const String connectSubtitle =
      'Melora streams from the library on your own machine. Point it at your '
      'server to begin.';
  static const String connectServerUrlLabel = 'Server URL';
  static const String connectServerUrlHint = 'https://music.melora.io';
  static const String connectOr = 'or';

  // Banner de estado: título y explicación de cada fase (M:L915-919).
  static const String connectCheckingConnection = 'Reaching your server';
  static const String connectCheckingConnectionSub =
      'Checking the address over your network.';
  static const String connectServerOk = 'Server found';

  /// `D-23`: sin sesión el servidor no expone estadísticas. El prototipo
  /// enseñaba aquí "12,480 tracks · version 1.6"; se sustituye por algo que
  /// el handshake público sí puede decir.
  static const String connectServerOkSub = 'A Melora server is answering.';
  static const String connectAuthRequired = 'Authentication required';
  static const String connectAuthRequiredSub =
      'This server asks every device to sign in.';
  static const String connectIncompatibleServer =
      'That address is not a Melora server';
  static const String connectIncompatibleServerSub =
      'Melora expects a server running a compatible version.';
  static const String connectNetworkError = "Couldn't connect to your server";
  static const String connectNetworkErrorSub =
      'Check your connection or try again.';

  /// `D-48`: HTTP solo se admite en red local, y avisando.
  static const String connectInsecureLocalNetworkWarning =
      'This connection is not encrypted';
  static const String connectInsecureLocalNetworkWarningSub =
      'Plain HTTP is only allowed on your local network. Use it only on a '
      'network you trust.';

  /// `D-48`: HTTP hacia una dirección remota se rechaza, sin opción de
  /// continuar igualmente.
  static const String connectRemoteHttpRejected =
      'Remote servers need HTTPS';
  static const String connectRemoteHttpRejectedSub =
      'Melora only allows plain HTTP on your local network.';
  static const String connectScanQrCode = 'Scan QR code';
  static const String connectScanQrCodeDisabledHint =
      'Coming in a later milestone: scan a QR code from another signed-in '
      'device to fill in the address.';

  static const String connectConnectButton = 'Connect';
  static const String connectConnectingButton = 'Connecting…';
  static const String connectContinueButton = 'Continue';
  static const String connectTryAgainButton = 'Try again';

  // ---------------------------------------------------------------------
  // 3. Login.
  // ---------------------------------------------------------------------

  static const String loginTitle = 'Welcome back';
  static const String loginSubtitle = 'Sign in to your account on this server.';
  static const String loginOnline = 'Online';
  static const String loginUsernameLabel = 'Username';
  static const String loginPasswordLabel = 'Password';
  static const String loginRememberDevice = 'Remember this device';
  static const String loginServerLabel = 'Server';
  static const String loginChangeServer = 'Change';
  static const String loginSubmit = 'Sign in';
  static const String loginInvalidCredentials =
      'Incorrect username or password';
  static const String loginUsernameRequired = 'Enter your username';
  static const String loginPasswordRequired = 'Enter your password';
  static const String loginShowPassword = 'Show';
  static const String loginHidePassword = 'Hide';
  static const String loginConnectedToLabel = 'Connected to';

  // ---------------------------------------------------------------------
  // 4. Home.
  // ---------------------------------------------------------------------

  static const String homeTitle = 'Home';
  static const String homeLinkLastFmPrompt =
      'Link Last.fm to get recommendations built from what you actually listen to';
  static const String homeLastFmWarmingUp =
      'Still learning your taste — recommendations will improve as you listen';
  static const String homeLoadError = 'This section could not be loaded';
  static const String homeEmpty = 'Nothing to show here yet';
  static const String homeGreetingMorning = 'Good morning';
  static const String homeGreetingAfternoon = 'Good afternoon';
  static const String homeGreetingEvening = 'Good evening';
  static const String homeRecentlyPlayed = 'Recently played';
  static const String homeMadeForYou = 'Made for you';
  static const String homeQuickPicks = 'Quick picks';
  static const String homeYourPlaylists = 'Your playlists';
  static const String homeLinkLastFmButton = 'Link Last.fm';
  static const String homeFromYourLibrary = 'From your library';

  /// Subtítulo de una tarjeta de playlist con su número de pistas
  /// (bloque B6b, sección `Your playlists` de Home).
  static String playlistTrackCountLabel(int count) {
    return count == 1 ? '1 song' : '$count songs';
  }

  // ---------------------------------------------------------------------
  // 5. Search.
  // ---------------------------------------------------------------------

  static const String searchTitle = 'Search';
  static const String searchHint = 'Search your server';
  static const String searchRecent = 'Recent searches';
  static const String searchBrowse = 'Browse';
  static const String searchNoResults = 'No results found';
  static const String searchError = 'Search failed. Try again';
  static const String searchOnYourServer = 'On your server';
  static const String searchNotOnYourServerYet = 'Not on your server yet';
  static const String searchSpotifyUrlDetected =
      'This looks like a Spotify playlist link. Import it instead?';
  static const String importSpotifyAction = 'Import playlist';
  static const String searchFilterAll = 'All';
  static const String searchFilterSongs = 'Songs';
  static const String searchFilterArtists = 'Artists';
  static const String searchFilterAlbums = 'Albums';

  // ---------------------------------------------------------------------
  // 6. Album.
  // ---------------------------------------------------------------------

  static const String albumPlay = 'Play';
  static const String albumShuffle = 'Shuffle';
  static const String albumDownloadAll = 'Download all';
  static const String albumSave = 'Save album';
  static const String albumRemove = 'Remove';
  static const String albumNotFound = 'This album could not be found';
  static const String albumEmpty = 'This album has no tracks';
  static const String albumKindAlbum = 'Album';
  static const String albumKindSingle = 'Single';
  static const String albumKindEp = 'EP';

  // ---------------------------------------------------------------------
  // 7. Artist.
  // ---------------------------------------------------------------------

  static const String artistFollow = 'Follow';
  static const String artistUnfollow = 'Unfollow';
  static const String artistTopTracks = 'Popular';
  static const String artistDiscography = 'Discography';
  static const String artistSimilarArtists = 'Fans also like';
  static const String artistNotFound = 'This artist could not be found';

  /// Sin separador de miles con `intl` (no es una dependencia aprobada para
  /// M0): agrupa a mano de 3 en 3 desde la derecha.
  static String monthlyListenersLabel(int count) {
    final String raw = count.toString();
    final StringBuffer buffer = StringBuffer();
    for (int i = 0; i < raw.length; i++) {
      final int remaining = raw.length - i;
      if (i > 0 && remaining % 3 == 0) {
        buffer.write(',');
      }
      buffer.write(raw[i]);
    }
    return '${buffer.toString()} monthly listeners';
  }

  // ---------------------------------------------------------------------
  // 8. Playlist.
  // ---------------------------------------------------------------------

  static const String playlistEdit = 'Edit';
  static const String mixNotFound = 'This mix could not be found';
  static const String playlistSaveAsPlaylist = 'Save as playlist';
  static const String playlistResync = 'Re-sync';
  static const String playlistResyncDisabledHint =
      'Coming soon: keep this playlist in sync with its original source';
  static const String playlistEmpty = 'This playlist has no tracks yet';
  static const String playlistNotFound = 'This playlist could not be found';
  static const String playlistSavedAsPlaylistConfirmation =
      'Saved to your playlists';

  // ---------------------------------------------------------------------
  // 9. Library (hub).
  // ---------------------------------------------------------------------

  static const String libraryTitle = 'Your Library';
  static const String libraryLikedSongs = 'Liked songs';
  static const String libraryHistory = 'History';
  static const String libraryPlaylists = 'Playlists';
  static const String libraryAlbums = 'Albums';
  static const String libraryArtists = 'Artists';
  static const String libraryRecentlyAdded = 'Recently added';

  // ---------------------------------------------------------------------
  // 10-12. Índices de Playlists / Albums / Artists.
  // ---------------------------------------------------------------------

  static const String sortRecent = 'Recent';
  static const String sortAlphabetical = 'A–Z';
  static const String createPlaylist = 'Create playlist';
  static const String importPlaylist = 'Import playlist';
  static const String playlistCreate = 'New playlist';
  static const String playlistsEmpty = 'You have no playlists yet';
  static const String albumsEmpty = 'You have no saved albums yet';
  static const String artistsEmpty = 'You have no followed artists yet';

  // ---------------------------------------------------------------------
  // 13. Liked songs.
  // ---------------------------------------------------------------------

  static const String likedSongsPrivateBadge = 'Only you can see this';
  static const String likedSongsEmpty = 'Songs you like will show up here';

  // ---------------------------------------------------------------------
  // 14. History.
  // ---------------------------------------------------------------------

  static const String historyEmpty = 'Your listening history will show up here';

  // ---------------------------------------------------------------------
  // 15-16. Create / Edit playlist.
  // ---------------------------------------------------------------------

  static const String playlistNameLabel = 'Name';
  static const String playlistDescriptionLabel = 'Description';
  static const String playlistNameRequired = 'Give your playlist a name';
  static const String playlistCreated = 'Playlist created';
  static const String playlistSaved = 'Playlist saved';
  static const String playlistDeleted = 'Playlist deleted';
  static const String playlistDelete = 'Delete playlist';
  static const String playlistDeleteConfirmTitle = 'Delete this playlist?';
  static String playlistDeleteConfirmBody(String name) =>
      '“$name” will be removed from your library. This cannot be undone.';

  /// `D-10`: reordenar a mano entra en v1. El asa arrastra de verdad.
  static const String playlistReorderHint = 'Drag to reorder';
  static const String save = 'Save';

  // ---------------------------------------------------------------------
  // 17. Downloads.
  // ---------------------------------------------------------------------

  static const String downloadsTitle = 'Downloads';
  static const String downloadsEmpty = 'No downloads in progress';
  static const String downloadsCancelRequest = 'Cancel request';

  // ---------------------------------------------------------------------
  // 18. Needs your pick.
  // ---------------------------------------------------------------------

  static const String needsPickTitle = 'Needs your pick';
  static const String needsPickChoose = 'Choose this version';
  static const String needsPickCancel = 'Cancel';
  static const String needsPickNoCandidates =
      'No versions to choose from right now';
  static const String needsPickChosen = 'Version chosen. Downloading now.';

  /// `D-33`: la confianza se enseña en banda (Alta/Media/Baja), **nunca**
  /// como un porcentaje exacto.
  static String needsPickConfidenceLabel(String band) => ' match';
  static String needsPickExplanation(String trackTitle) =>
      'Melora found several versions of 201C\u201D and is not '
      'confident enough to pick one. Choose the right one.';

  // ---------------------------------------------------------------------
  // 19. Player completo.
  // ---------------------------------------------------------------------

  static const String playerQueue = 'Queue';
  static const String playerAddToPlaylist = actionAddToPlaylist;
  static const String playerNowPlaying = 'Now playing';
  static const String playerNothingPlaying = 'Nothing is playing right now';
  static const String playerFormatInfoTitle = 'File info';

  /// Ficha técnica real del asset (`D-37`). Se componen los datos que el
  /// asset trae de verdad; Melora nunca promete un formato que la fuente no
  /// entrega.
  static String playerFormatInfoLine({
    required String codec,
    required int bitrateKbps,
    required int sampleRateHz,
    required int channels,
    required String container,
  }) {
    final String kHz = (sampleRateHz / 1000).toStringAsFixed(1);
    final String channelLabel = channels == 2 ? 'Stereo' : '$channels ch';
    return '${codec.toUpperCase()} · $bitrateKbps kbps · $kHz kHz · '
        '$channelLabel · ${container.toUpperCase()}';
  }

  // ---------------------------------------------------------------------
  // 20. Queue.
  // ---------------------------------------------------------------------

  static const String queueNowPlaying = 'Now playing';
  static const String queueNextUp = 'Next up';
  static const String queueClear = 'Clear queue';
  static const String queuePlayingFrom = 'Playing from';
  static const String queueOpen = 'Open';
  static const String queueEmpty = 'Your queue is empty';
  static const String queueNothingNext = 'Nothing queued after this track';

  // ---------------------------------------------------------------------
  // 21-22. Profile.
  // ---------------------------------------------------------------------

  static const String profileTitle = 'Profile';
  static String profileMemberSince(int year) => 'Listener since ';
  static const String profileServerCardTitle = 'Your server';
  static String profileServerVersion(String version) => 'Version ';
  static const String profileEditProfile = 'Edit profile';
  static const String profileAccount = 'Account';
  static const String profileAppearance = 'Appearance';
  static const String profileNotifications = 'Notifications';
  static const String profilePrivacy = 'Privacy';
  static const String profilePrivacyAttributionNotice =
      'Your listening data may be sent to Last.fm if you link your account';
  static const String profileDevices = 'Devices';
  static const String profileDevicesSignOutOne = 'Sign out of this device';
  static const String profileDevicesSignOutOthers = 'Sign out of other devices';
  static const String profileDevicesSignOutAll = 'Sign out of all devices';
  static const String profileHelp = 'Help';

  // ---------------------------------------------------------------------
  // 23. Settings.
  // ---------------------------------------------------------------------

  static const String settingsPlayback = 'Playback';
  static const String settingsStreamingQuality = 'Streaming quality';
  static const String settingsStreamingQualityAuto = 'Automatic';
  static const String settingsGaplessPlayback = 'Gapless playback';
  static const String settingsSectionPlaceholderBody =
      'This section will be completed alongside the feature it configures.';
  static const String devicesCurrentDevice = 'This device';

  // Panel de demostración de M0. Es andamiaje y se retira con el backend
  // real (`m0-client-architecture.md` §8).
  static const String demoRoleTitle = 'Force effective role';
  static const String demoLastFmTitle = 'Force Last.fm state';
  static const String demoHomeTitle = 'Force Home state';
  static const String demoSearchTitle = 'Force Search state';
  static const String demoLibraryTitle = 'Force Library state';
  static const String demoDownloadsTitle = 'Force Downloads state';
  static const String demoConnectionTitle = 'Force connection phase';
  static const String demoActive = 'Active';
  static const String demoReset = 'Reset all demo states';
  static const String settingsDownloads = 'Downloads';
  static const String settingsGeneral = 'General';
  static const String settingsLanguage = 'Language';
  static const String settingsLanguageDisabledHint =
      'Coming soon: more languages once M0 ships English-only text';
  static const String settingsDemoStates = 'M0 demo states';
  static const String settingsDemoStatesHint =
      'Development tool for M0: forces states that have no real backend yet. '
      'Removed once real data is available';
  static const String settingsSignOut = 'Sign out';

  // ---------------------------------------------------------------------
  // 24. Linked accounts → Last.fm.
  // ---------------------------------------------------------------------

  static const String lastFmTitle = 'Last.fm';
  static const String lastFmLink = 'Link Last.fm';
  static const String lastFmDemoUsername = 'joel';
  static const String lastFmBenefits =
      'Linking Last.fm turns on personalised mixes, recommendations and '
      'scrobbling. Melora does not generate recommendations without it.';
  static const String lastFmNotLinked = 'Not linked';
  static const String lastFmLinking = 'Linking…';
  static const String lastFmLinked = 'Linked';
  static const String lastFmWarmingUp = 'Warming up';
  static const String lastFmError = 'Something went wrong linking Last.fm';
  static const String lastFmUnlink = 'Unlink';
  static const String lastFmUnlinkConfirmTitle = 'Unlink Last.fm?';
  static const String lastFmUnlinkConfirmBody =
      'Melora will stop scrobbling and using your Last.fm history';
  static const String lastFmRecentlyScrobbled = 'Recently scrobbled';
  static const String lastFmAttribution = 'Music data and images from Last.fm';

  // ---------------------------------------------------------------------
  // 25. Spotify import.
  // ---------------------------------------------------------------------

  static const String spotifyImportTitle = 'Import from Spotify';
  static const String spotifyImportUrlHint = 'Paste a Spotify playlist link';
  static const String spotifyImportDownloadMissing = 'Download missing tracks';
  static const String spotifyImportFetch = 'Look up playlist';
  static const String spotifyImportConfirm = 'Import playlist';

  /// `D-40`: cuando el proveedor se rompe, se dice. Nunca una playlist
  /// incompleta presentada como si la importación hubiera ido bien.
  static const String spotifyImportUnavailable =
      'Importing from Spotify is temporarily unavailable';

  static String spotifyImportResolving(int resolved, int total) =>
      'Resolving $resolved of $total tracks against YouTube Music…';
  static const String spotifyImportSummaryTitle = 'Import summary';
  static const String spotifyImportFound = 'Found';
  static const String spotifyImportDownloaded = 'Downloaded';
  static const String spotifyImportAlreadyPresent = 'Already on your server';
  static const String spotifyImportPending = 'Pending';
  static const String spotifyImportNeedsPick = 'Needs your pick';
  static const String spotifyImportFailed = 'Failed';
  static const String spotifyImportProviderUnavailable =
      'The import service is unavailable right now. Try again later';

  // ---------------------------------------------------------------------
  // 26. Administración.
  // ---------------------------------------------------------------------

  static const String adminUsers = 'Users';
  static const String adminUsersInvite = 'Invite user';
  static const String adminUsersDisable = 'Disable';
  static const String adminUsersRemove = 'Remove';
  static const String adminUsersChangeRole = 'Change role';
  static const String adminUsersTransferOwner = 'Transfer ownership';
  static const String adminInvitations = 'Invitations';
  static const String adminDownloadQueueGlobal = 'Download queue';
  static const String adminRequestedBy = 'Requested by';
  static const String adminStorage = 'Storage';
  static const String adminProviders = 'Sources';
  static const String adminIndexHint =
      'Pick a section from Profile to manage this instance.';
  static const String adminUserDisabled = 'Disabled';
  static const String adminActionApplied = 'Done';

  /// `D-24`: cuando una operación no está permitida, se dice por qué. No se
  /// aplica a medias ni se calla.
  static const String adminActionForbidden =
      'You do not have permission to do that to this user';
  static const String adminActionNeedsOwner =
      'An instance must always have exactly one active Owner';
  static const String adminActionNotFound = 'That user no longer exists';
  static const String adminInvitationValid = 'Valid';
  static const String adminInvitationUsed = 'Used';
  static const String adminInvitationRevoked = 'Revoked';
  static const String adminInvitationExpired = 'Expired';
  static const String adminStorageTracks = 'Tracks';
  static const String adminStorageAlbums = 'Albums';
  static const String adminStorageAudio = 'Audio';
  static const String adminStorageArtwork = 'Artwork';

  static String adminStorageBytes(int bytes) {
    final double gigabytes = bytes / (1000 * 1000 * 1000);
    return '${gigabytes.toStringAsFixed(1)} GB';
  }

  /// `D-29`: de un proveedor se muestra su **estado**, nunca su secreto.
  static const String adminProviderConfigured = 'Configured';
  static const String adminProviderNotConfigured = 'Not configured';
  static const String adminProviderNeedsUpdate = 'Needs update';
  static const String adminProviderAuthError = 'Authentication error';

  static String adminProviderStateLabel(ProviderConfigState state) {
    switch (state) {
      case ProviderConfigState.configured:
        return 'Configured';
      case ProviderConfigState.notConfigured:
        return 'Not configured';
      case ProviderConfigState.needsUpdate:
        return 'Needs update';
      case ProviderConfigState.authError:
        return 'Authentication error';
    }
  }

  // ---------------------------------------------------------------------
  // 27-28. Track actions / Add to playlist.
  // ---------------------------------------------------------------------

  static const String trackActionsSheetTitle = 'Track options';
  static const String addToPlaylistSheetTitle = 'Add to playlist';
  static const String addToPlaylistCreateNew = 'New playlist';

  // Confirmaciones y avisos del flujo de descarga.
  static const String downloadConfirmTitle = 'Download this track?';
  static String downloadConfirmMessage(String title) =>
      '“$title” is not on your server yet. Melora will download it so you can '
      'play it.';
  static const String downloadConfirmAction = 'Download';
  static const String downloadRequested = 'Added to your downloads';
  static const String downloadAllRequested = 'Missing tracks added to your '
      'downloads';
  static const String downloadCancelled = 'Download request cancelled';
  static const String downloadRetrying = 'Trying that download again';

  /// `D-09`: si la pista ya se está descargando para este usuario, no se crea
  /// otra solicitud; solo se le enseña el progreso que ya existe.
  static const String downloadAlreadyInProgress =
      'This track is already downloading';
  static const String downloadReprioritiseHint =
      'Drag tracks in Downloads to reprioritise them';
  static const String toastPlayingNext = 'Playing next';
  static const String toastAddedToQueue = 'Added to queue';
  static const String nothingToPlayYet =
      'Nothing here is on your server yet. Download something first.';

  // ---------------------------------------------------------------------
  // Genéricos.
  // ---------------------------------------------------------------------

  static const String cancel = 'Cancel';
  static const String confirm = 'Confirm';
  static const String retry = 'Retry';
  static const String close = 'Close';

  // ---------------------------------------------------------------------
  // Bloque B5: arranque, shells y navegación. Títulos de pantallas que
  // todavía no tienen uno propio más arriba, y textos de las pantallas de
  // relleno que los bloques siguientes sustituyen.
  // ---------------------------------------------------------------------

  static const String appName = 'Melora';
  static const String screenTitleAlbum = 'Album';
  static const String screenTitleArtist = 'Artist';
  static const String screenTitlePlaylist = 'Playlist';
  static const String screenTitleMix = 'Mix';
  static const String screenTitlePlayer = 'Player';
  static const String screenTitleQueue = 'Queue';
  static const String screenTitleEditPlaylist = 'Edit playlist';

  /// Aviso visible en cada pantalla de relleno del bloque B5, para que
  /// quede claro que es andamiaje temporal y no la UI final.
  static const String scaffoldPlaceholderNotice =
      'M0 scaffold screen — replaced by the real UI in a later block';

  /// Enlace del panel "Now playing" de escritorio hacia la página del
  /// artista de la pista actual.
  static const String nowPlayingGoToArtist = 'Go to artist';
}
