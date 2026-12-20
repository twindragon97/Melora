import '../../app/theme/melora_shell.dart';
import '../../data/api/admin_duplicates_repository.dart' show MergeUndoBlock;
import '../../data/api/downloads_responses.dart';
import '../../data/api/matching_responses.dart' show MatchBand;
import '../../data/api/mixes_repository.dart' show MixKind;
import '../../domain/track.dart';
import '../../domain/user.dart';
import '../../state/admin_providers_provider.dart' show ProviderChip;
import 'app_catalog.dart';
import 'number_format.dart';

/// Catálogo único de textos de UI de Melora.
///
/// Todo el texto de interfaz vive aquí, agrupado por pantalla, en inglés.
/// Ningún widget declara un literal de texto de UI por su cuenta.
///
/// El catálogo incluye los estados de pista, los textos con divergencia
/// móvil/desktop explícita y los títulos y textos de apoyo de cada pantalla.
/// Cada bloque de `features/` que implemente una pantalla añade aquí los
/// textos que le falten: ninguno debe escribirse en el widget.
abstract final class AppStrings {
  AppStrings._();

  // ---------------------------------------------------------------------
  // Estados de disponibilidad de pista. Divergen entre móvil y desktop.
  // ---------------------------------------------------------------------

  static String availabilityLabel(
    Availability availability,
    MeloraShell shell,
  ) {
    final bool isMobile = shell == MeloraShell.mobile;
    switch (availability) {
      case Availability.available:
        return isMobile
            ? AppCatalog.of('On your server')
            : AppCatalog.of('On server');
      case Availability.downloading:
        return AppCatalog.of('Downloading');
      case Availability.queued:
        return AppCatalog.of('Queued');
      case Availability.matching:
        return AppCatalog.of('Matching…');
      case Availability.needsPick:
        return AppCatalog.of('Needs your pick');
      case Availability.failed:
        return AppCatalog.of('Failed');
      case Availability.notAvailable:
        return isMobile
            ? AppCatalog.of('Not on your server')
            : AppCatalog.of('Not on server');
    }
  }

  /// Recuento de pistas en un estado («3 fallidas», «1 por elegir»). No
  /// reutiliza [availabilityLabel]: esa es el estado de UNA fila («Falló») y
  /// pegada a un número no concuerda en español. Sólo `available` y
  /// `notAvailable` distinguen la shell, como las etiquetas de fila.
  static String availabilityCountLabel(
    Availability availability,
    int count,
    MeloraShell shell,
  ) {
    final bool isMobile = shell == MeloraShell.mobile;
    final bool isSingular = count == 1;
    final String template;
    switch (availability) {
      case Availability.available:
        template = isMobile
            ? AppCatalog.of('{count} On your server')
            : AppCatalog.of('{count} On server');
      case Availability.downloading:
        template = AppCatalog.of('{count} Downloading');
      case Availability.queued:
        template = AppCatalog.of('{count} Queued');
      case Availability.matching:
        template = AppCatalog.of('{count} Matching…');
      case Availability.needsPick:
        template = AppCatalog.of('{count} Needs your pick');
      case Availability.failed:
        template = isSingular
            ? AppCatalog.of('1 Failed')
            : AppCatalog.of('{count} Failed');
      case Availability.notAvailable:
        template = isMobile
            ? (isSingular
                  ? AppCatalog.of('1 Not on your server')
                  : AppCatalog.of('{count} Not on your server'))
            : (isSingular
                  ? AppCatalog.of('1 Not on server')
                  : AppCatalog.of('{count} Not on server'));
    }
    return template.replaceAll('{count}', '$count');
  }

  /// Etiqueta de una fila que el proveedor ya no tiene. Texto
  /// revisable; es la señal que no depende del color.
  static String get trackNoLongerAvailable =>
      AppCatalog.of('No longer available');

  /// Aviso de que el audio descargado vive en el servidor, no en el
  /// dispositivo del usuario. Diverge entre móvil ("phone") y desktop
  /// ("this computer").
  static String savedToServerNotYourDevice(MeloraShell shell) {
    return shell == MeloraShell.mobile
        ? AppCatalog.of('Saved to your server, not your phone')
        : AppCatalog.of('Saved to your server, not this computer');
  }

  // ---------------------------------------------------------------------
  // Acciones de pista, comunes a hoja inferior móvil y menú
  // contextual de desktop.
  // ---------------------------------------------------------------------

  static String get actionPlay => AppCatalog.of('Play');
  static String get actionPlayNext => AppCatalog.of('Play next');
  static String get actionAddToQueue => AppCatalog.of('Add to queue');
  static String get actionAddToPlaylist => AppCatalog.of('Add to playlist');
  static String get actionLike => AppCatalog.of('Like');
  static String get actionUnlike => AppCatalog.of('Unlike');
  static String get actionGoToAlbum => AppCatalog.of('Go to album');
  static String get actionGoToArtist => AppCatalog.of('Go to artist');
  static String get actionGoToRadio => AppCatalog.of('Go to radio');
  static String get actionDownload => AppCatalog.of('Download');
  static String get actionCancelDownload => AppCatalog.of('Cancel download');
  static String get actionRetryDownload => AppCatalog.of('Try again');
  static String get actionChoosePick => AppCatalog.of('Choose version');
  static String get actionReprioritise => AppCatalog.of('Move up in queue');

  /// Píldora corta de `needsPick` dentro de una fila ("Choose" en el
  /// prototipo). El menú y la hoja usan el texto largo, [actionChoosePick].
  static String get rowActionChoose => AppCatalog.of('Choose');

  // ---------------------------------------------------------------------
  // Confianza de coincidencia: nunca un porcentaje.
  //
  // `matchConfidenceHigh/Medium/Low` («High», «Medium», «Low») vivían aquí y se
  // retiraron: pegaban la palabra suelta a «Coincidencia», lo que
  // en español daba «Coincidencia Alta», con mayúscula a mitad de frase. Ahora
  // la frase entera es la clave («High match» → «Coincidencia alta»), que
  // además deja al traductor decidir el orden.
  // ---------------------------------------------------------------------

  // ---------------------------------------------------------------------
  // Primitivas del design system.
  // ---------------------------------------------------------------------

  /// Etiqueta que marca una sección como privada del usuario actual
  /// (`section_header.dart`).
  static String get sectionOnlyYours => AppCatalog.of('Only yours');

  /// Título y mensaje genéricos de `RestrictedState`: explican que faltan
  /// permisos sin revelar qué contiene la sección restringida.
  static String get restrictedStateTitle => AppCatalog.of('Restricted');
  static String get restrictedStateMessage =>
      AppCatalog.of("You don't have permission to view this section");

  // Línea de datos de `download_bar.dart`. Solo se usan los campos que
  // `DownloadProgress` realmente trae: el widget nunca inventa un dato.
  // Las unidades y los separadores no cambian de idioma, pero pasan por el
  // catálogo igualmente, para poder cambiarlos (p. ej. a MiB) en un sólo
  // sitio.
  static String get downloadBarSizeUnit => AppCatalog.of('MB');
  static String get downloadBarSpeedUnit => AppCatalog.of('MB/s');
  static String get downloadBarOf => AppCatalog.of('/');
  static String get downloadBarSegmentSeparator => AppCatalog.of(' · ');
  // Una descarga con bytes medibles cuya velocidad caducó (o aún no
  // llegó) enseña guion, no calla el segmento.
  static String get downloadBarSpeedUnknown => AppCatalog.of('—');
  static String get downloadBarEtaUnknown => AppCatalog.of('ETA —');
  static String get downloadsSpeedLabel => AppCatalog.of('Speed');
  static String get downloadsSpeedNone => AppCatalog.of('—');
  static String get downloadsServerFreeSpaceLabel =>
      AppCatalog.of('Server free space');

  static String downloadBarSizeLabel({
    required int downloadedBytes,
    required int totalBytes,
  }) {
    final double downloadedMb = downloadedBytes / (1000 * 1000);
    final double totalMb = totalBytes / (1000 * 1000);
    return '${formatDecimal(downloadedMb)} $downloadBarSizeUnit '
        '$downloadBarOf ${formatDecimal(totalMb)} $downloadBarSizeUnit';
  }

  static String downloadBarSpeedLabel(double bytesPerSecond) {
    final double megabytesPerSecond = bytesPerSecond / (1000 * 1000);
    return '${formatDecimal(megabytesPerSecond)} $downloadBarSpeedUnit';
  }

  /// "ETA 4s", como en el prototipo. Por encima del minuto,
  /// "ETA 3m 05s".
  static String downloadBarEtaLabel(int etaSeconds) {
    if (etaSeconds < 60) {
      return AppCatalog.of(
        'ETA {seconds}s',
      ).replaceAll('{seconds}', '$etaSeconds');
    }
    final int minutes = etaSeconds ~/ 60;
    final String seconds = (etaSeconds % 60).toString().padLeft(2, '0');
    return AppCatalog.fill(AppCatalog.of('ETA {minutes}m {seconds}s'), {
      'minutes': '$minutes',
      'seconds': seconds,
    });
  }

  // ---------------------------------------------------------------------
  // Filas de pista y tarjetas.
  // ---------------------------------------------------------------------

  /// Insignia de `MixCard`.
  static String get mixBadgeLabel => AppCatalog.of('Mix');

  // Cabecera de `TrackTableRow` (desktop). Las columnas de acción, ♥ y ✕
  // no llevan texto de cabecera, solo espacio reservado.
  static String get trackTableColumnIndex => AppCatalog.of('#');
  static String get trackTableColumnTitle => AppCatalog.of('Title');
  static String get trackTableColumnAlbum => AppCatalog.of('Album');
  static String get trackTableColumnState => AppCatalog.of('State');
  static String get trackTableColumnDuration => AppCatalog.of('Time');

  /// Duración de una pista en `m:ss`, para la columna Time de la tabla y la
  /// fila compacta de móvil.
  static String trackDurationLabel(Duration duration) {
    final int minutes = duration.inMinutes;
    final int seconds = duration.inSeconds % 60;
    final String paddedSeconds = seconds.toString().padLeft(2, '0');
    return '$minutes:$paddedSeconds';
  }

  /// Contador `cancelled` del resumen agregado de descargas
  /// (`hero_header.dart`). `Availability` no tiene un estado "cancelled"
  /// propio (ver `domain/track_list.dart`), así que no sale de
  /// `availabilityCountLabel`.
  static String cancelledCountLabel(int count) => count == 1
      ? AppCatalog.of('1 Cancelled')
      : AppCatalog.of('{count} Cancelled').replaceAll('{count}', '$count');

  // ---------------------------------------------------------------------
  // Navegación (pestañas móviles y entradas de sidebar de desktop).
  // ---------------------------------------------------------------------

  static String get navHome => AppCatalog.of('Home');
  static String get navSearch => AppCatalog.of('Search');
  static String get navLibrary => AppCatalog.of('Library');
  static String get navDownloads => AppCatalog.of('Downloads');
  static String get navProfile => AppCatalog.of('Profile');
  static String get navSettings => AppCatalog.of('Settings');
  static String get navAdmin => AppCatalog.of('Administration');

  // ---------------------------------------------------------------------
  // 1. Splash. Textos del prototipo (`STR.en`).
  // ---------------------------------------------------------------------

  static String get splashTagline => AppCatalog.of('Your music, your way');

  // ---------------------------------------------------------------------
  // 2. Connect to your server.
  // ---------------------------------------------------------------------

  static String get connectTitle => AppCatalog.of('Connect to your server');
  static String get connectSubtitle => AppCatalog.of(
    'Melora streams from the library on your own machine. Point it at your '
    'server to begin.',
  );
  static String get connectServerUrlLabel => AppCatalog.of('Server URL');
  static const String connectServerUrlHint = 'https://music.melora.io';
  static String get connectOr => AppCatalog.of('or');

  // Banner de estado: título y explicación de cada fase.
  static String get connectCheckingConnection =>
      AppCatalog.of('Reaching your server');
  static String get connectCheckingConnectionSub =>
      AppCatalog.of('Checking the address over your network.');
  static String get connectServerOk => AppCatalog.of('Server found');

  /// Sin sesión el servidor no expone estadísticas. El prototipo
  /// enseñaba aquí "12,480 tracks · version 1.6"; se sustituye por algo que
  /// el handshake público sí puede decir.
  static String get connectServerOkSub =>
      AppCatalog.of('A Melora server is answering.');
  static String get connectAuthRequired =>
      AppCatalog.of('Authentication required');
  static String get connectAuthRequiredSub =>
      AppCatalog.of('This server asks every device to sign in.');
  static String get connectIncompatibleServer =>
      AppCatalog.of('That address is not a Melora server');
  static String get connectIncompatibleServerSub =>
      AppCatalog.of('Melora expects a server running a compatible version.');
  static String get connectNetworkError =>
      AppCatalog.of("Couldn't connect to your server");
  static String get connectNetworkErrorSub =>
      AppCatalog.of('Check your connection or try again.');

  /// Texto propio: al arrancar, el almacén seguro del sistema no contestó a
  /// tiempo, así que no se sabe si hay sesión guardada (no se ha borrado nada).
  static String get connectStoredSessionUnreadable =>
      AppCatalog.of("Couldn't check your saved sign-in");
  static String get connectStoredSessionUnreadableSub => AppCatalog.of(
    "Your device's secure storage didn't respond. Your session hasn't been "
    'removed. Try again.',
  );

  /// HTTP solo se admite en red local, y avisando.
  static String get connectInsecureLocalNetworkWarning =>
      AppCatalog.of('This connection is not encrypted');
  static String get connectInsecureLocalNetworkWarningSub => AppCatalog.of(
    'Plain HTTP is only allowed on your local network. Use it only on a '
    'network you trust.',
  );

  /// HTTP hacia una dirección remota se rechaza, sin opción de
  /// continuar igualmente.
  static String get connectRemoteHttpRejected =>
      AppCatalog.of('Remote servers need HTTPS');
  static String get connectRemoteHttpRejectedSub =>
      AppCatalog.of('Melora only allows plain HTTP on your local network.');
  static String get connectScanQrCode => AppCatalog.of('Scan QR code');
  static String get connectScanQrCodeDisabledHint => AppCatalog.of(
    'Coming in a later milestone: scan a QR code from another signed-in '
    'device to fill in the address.',
  );

  static String get connectConnectButton => AppCatalog.of('Connect');
  static String get connectConnectingButton => AppCatalog.of('Connecting…');
  static String get connectContinueButton => AppCatalog.of('Continue');
  static String get connectTryAgainButton => AppCatalog.of('Try again');

  // ---------------------------------------------------------------------
  // 3. Login.
  // ---------------------------------------------------------------------

  static String get loginTitle => AppCatalog.of('Welcome back');
  static String get loginSubtitle =>
      AppCatalog.of('Sign in to your account on this server.');
  static String get loginOnline => AppCatalog.of('Online');
  static String get loginUsernameLabel => AppCatalog.of('Username');
  static String get loginPasswordLabel => AppCatalog.of('Password');
  static String get loginRememberDevice =>
      AppCatalog.of('Remember this device');
  static String get loginServerLabel => AppCatalog.of('Server');
  static String get loginChangeServer => AppCatalog.of('Change');
  static String get loginSubmit => AppCatalog.of('Sign in');
  static String get loginInvalidCredentials =>
      AppCatalog.of('Incorrect username or password');
  static String get loginUsernameRequired =>
      AppCatalog.of('Enter your username');
  static String get loginPasswordRequired =>
      AppCatalog.of('Enter your password');
  static String get loginShowPassword =>
      AppCatalog.of('Show', context: 'password');
  static String get loginHidePassword =>
      AppCatalog.of('Hide', context: 'password');
  static String get loginConnectedToLabel => AppCatalog.of('Connected to');

  // Aceptar invitación.
  static String get acceptInviteEntry => AppCatalog.of('Accept invite');
  static String get acceptInvitePasteTitle => AppCatalog.of('Accept an invite');
  static String get acceptInvitePasteLead => AppCatalog.of(
    'Paste the invite code or the whole invite link you were sent.',
  );
  static String get acceptInviteCodeLabel =>
      AppCatalog.of('Invite code or link');
  static String get acceptInviteContinue => AppCatalog.of('Continue');
  static String get acceptInviteBackToSignIn =>
      AppCatalog.of('Back to sign in');
  static String get acceptInviteUseAnotherCode =>
      AppCatalog.of('Use a different code');
  static String get acceptInviteInvalidCode =>
      AppCatalog.of("This invite code isn't valid");
  static String get acceptInviteExpiredOrRevoked =>
      AppCatalog.of('This invite has expired or was revoked');
  static String get acceptInviteAlreadyUsed =>
      AppCatalog.of('This invite has already been used');
  static String get acceptInviteRateLimited =>
      AppCatalog.of('Too many attempts. Wait a moment and try again.');
  static String get acceptInviteUnreachable => AppCatalog.of(
    "Couldn't check the invite. Check your connection and try again.",
  );
  static String get acceptInviteChecking => AppCatalog.of('Checking invite');
  static String acceptInviteJoinTitle(String serverName) =>
      AppCatalog.of('Join {server}').replaceAll('{server}', serverName);

  /// Va seguido del rol en negrita y de [acceptInviteChooseSignIn].
  static String acceptInviteInvitedYouAs(
    String inviter, {
    required bool isAdmin,
  }) => (isAdmin
          ? AppCatalog.of('{inviter} invited you as an ')
          : AppCatalog.of('{inviter} invited you as a '))
      .replaceAll('{inviter}', inviter);
  static String get acceptInviteRoleUser =>
      AppCatalog.of('User', context: 'role');
  static String get acceptInviteRoleAdmin => AppCatalog.of('Admin');
  static String get acceptInviteChooseSignIn =>
      AppCatalog.of('Choose how you will sign in.');
  // Desviación del marco 04 (que dice «Letters, numbers and underscores.»):
  // el servidor también admite `.` y `-`.
  static String get acceptInviteUsernameHint =>
      AppCatalog.of('Letters, numbers, dots, dashes and underscores.');
  static String get acceptInviteUsernameInvalid => AppCatalog.of(
    'Use 1–64 letters, numbers, dots, dashes or underscores. Not only numbers.',
  );
  static String get acceptInviteUsernameTaken =>
      AppCatalog.of('That username is taken');
  static String get acceptInviteCreatingAccount =>
      AppCatalog.of('Creating account…');
  static String get acceptInviteNoLongerValid =>
      AppCatalog.of('This invite is no longer valid');
  static String get acceptInviteRegisterUnavailable => AppCatalog.of(
    "The server can't create accounts right now. Try again later.",
  );
  static String get acceptInviteRegisterFailed => AppCatalog.of(
    "Couldn't create the account. Check your connection and try again.",
  );
  static String get acceptInviteSessionNotEstablished => AppCatalog.of(
    "Your account was created, but we couldn't sign you in. Go back to sign in.",
  );
  static String get acceptInvitePasswordLabel => AppCatalog.of('Password');
  static String get acceptInviteConfirmLabel =>
      AppCatalog.of('Confirm password');
  static String get acceptInvitePasswordsDoNotMatch =>
      AppCatalog.of('Passwords do not match.');
  static String get acceptInviteCreateAccount =>
      AppCatalog.of('Create account');

  // Reset password sin sesión. Textos propios: los marcos no
  // dibujan esta pantalla.
  static String get resetPasswordEntry => AppCatalog.of('Reset password');
  static String get resetPasswordTitle => AppCatalog.of('Reset password');
  static String get resetPasswordLead => AppCatalog.of(
    'Paste the reset code or the whole reset link your admin sent you, then choose a new password.',
  );
  static String get resetPasswordCodeLabel =>
      AppCatalog.of('Reset code or link');
  static String get resetPasswordNewLabel => AppCatalog.of('New password');
  static String get resetPasswordConfirmLabel =>
      AppCatalog.of('Confirm password');
  static String get resetPasswordSubmit => AppCatalog.of('Set new password');
  static String get resetPasswordSubmitting =>
      AppCatalog.of('Setting password…');
  static String get resetPasswordCodeRequired =>
      AppCatalog.of('Paste the reset code or link.');
  static String get resetPasswordInvalid => AppCatalog.of(
    "This reset link isn't valid. It may have expired, been used or been replaced. Ask your admin for a new one.",
  );
  static String get resetPasswordUnavailable => AppCatalog.of(
    "The server can't reset passwords right now. Try again later.",
  );
  static String get resetPasswordFailed => AppCatalog.of(
    "Couldn't set the new password. Check your connection and try again.",
  );
  static String resetPasswordRateLimited(int seconds) =>
      AppCatalog.of(
        'Too many attempts. Wait {seconds} s and try again.',
      ).replaceAll('{seconds}', '$seconds');
  static String get resetPasswordDone => AppCatalog.of(
    'Your password was changed. Sign in with your new password.',
  );

  /// Servidor inalcanzable o `5xx`
  /// durante el login. A propósito distinto del error de credenciales: no
  /// saca al usuario de la pantalla, solo explica que fue la red.
  static String get loginServerUnreachable => AppCatalog.of(
    "Couldn't reach the server. Check your connection and try again.",
  );

  /// Lo que ve el usuario cuando el servidor cierra su
  /// sesión (revocada, o reutilización de un refresh token detectada).
  /// Reutiliza el mismo hueco de mensaje que `loginInvalidCredentials`, no
  /// una pantalla nueva.
  static String get loginSessionEnded =>
      AppCatalog.of('Your session ended. Sign in again.');

  /// La cuenta se desactivó (evento `account.status_changed` o
  /// `session.revoked` con `account_disabled`). Si el evento no llega, el
  /// servidor no distingue este caso de una sesión revocada
  /// (`auth.session_revoked`) y sale `loginSessionEnded`.
  static String get loginAccountDisabled => AppCatalog.of(
    'Your account has been disabled. Contact the administrator.',
  );

  /// `session.revoked` con `password_changed`.
  static String get loginPasswordChanged =>
      AppCatalog.of('Your password was changed. Sign in again.');

  /// `session.revoked` con `user_revoked*`.
  static String get loginSessionRevokedElsewhere => AppCatalog.of(
    'This session was signed out from another device. Sign in again.',
  );

  /// Texto de login según el `reason_code` de `session.revoked`.
  static String loginMessageForRevocation(String? reasonCode) =>
      switch (reasonCode) {
        'account_disabled' => loginAccountDisabled,
        'password_changed' => loginPasswordChanged,
        'user_revoked' ||
        'user_revoked_others' ||
        'user_revoked_all' => loginSessionRevokedElsewhere,
        _ => loginSessionEnded,
      };

  /// Si el servidor no puede decir quién eres justo después de un login
  /// correcto, **no se entra**. Fingir que eras un oyente escondería la
  /// administración sin explicar nada, que es peor: parecería que faltan
  /// funciones en vez de que falta una respuesta.
  static String get loginProfileUnavailable => AppCatalog.of(
    "Signed in, but your profile couldn't be loaded. Try again.",
  );

  /// Texto propio (no de Spotify): tras registrarse, la cuenta existe pero la
  /// sesión no se pudo abrir, y el login debe decir eso y no «perfil».
  static String get registerAccountCreatedSignIn =>
      AppCatalog.of('Your account was created. Sign in to continue.');

  /// Retardo progresivo por cuenta,
  /// siempre `401`, nunca `429` -- el mensaje es el único indicio.
  static String loginRateLimitedMessage(int retryAfterSeconds) {
    return AppCatalog.of(
      'Too many attempts. Try again in {seconds}s.',
    ).replaceAll('{seconds}', '$retryAfterSeconds');
  }

  // ---------------------------------------------------------------------
  // 4. Home.
  // ---------------------------------------------------------------------

  static String get homeTitle => AppCatalog.of('Home');
  static String get homeLinkLastFmPrompt => AppCatalog.of(
    'Link Last.fm to get recommendations built from what you actually listen to',
  );
  static String get homeLastFmWarmingUp => AppCatalog.of(
    'Still learning your taste — recommendations will improve as you listen',
  );
  static String get homeLoadError =>
      AppCatalog.of('This section could not be loaded');
  static String get homeEmpty => AppCatalog.of('Nothing to show here yet');
  static String get homeGreetingMorning => AppCatalog.of('Good morning');
  static String get homeGreetingAfternoon => AppCatalog.of('Good afternoon');
  static String get homeGreetingEvening => AppCatalog.of('Good evening');
  static String get homeRecentlyPlayed => AppCatalog.of('Recently played');
  static String get homeMadeForYou => AppCatalog.of('Made for you');
  static String get homeArtistMixes => AppCatalog.of('Artist mixes');
  static String get homeGenreMixes => AppCatalog.of('Genre mixes');
  static String get homeRecommendedRadios =>
      AppCatalog.of('Recommended radios');
  static String get homeQuickPicks => AppCatalog.of('Quick picks');
  static String get homeYourPlaylists => AppCatalog.of('Your playlists');
  static String get homeLinkLastFmButton => AppCatalog.of('Connect Last.fm');
  static String get homeFromYourLibrary => AppCatalog.of('From your library');

  /// Segunda línea del saludo ("Ready when you are, Joel").
  /// Las cadenas con valores se buscan con un marcador `{nombre}` y se
  /// rellenan después, para que la clave no dependa del valor.
  static String homeGreetingTitle(String name) =>
      AppCatalog.of('Ready when you are, {name}').replaceAll('{name}', name);
  static String homeBecauseYouPlayed(String artist) =>
      AppCatalog.of('Because you played {artist}').replaceAll('{artist}', artist);
  static String get homeNewBadge => AppCatalog.of('New');
  static String get homeResume => AppCatalog.of('Resume');

  /// Aviso: sin Last.fm, Melora no genera recomendaciones.
  static String get homePersonalizeTitle =>
      AppCatalog.of('Personalise your Home');

  /// Vacío de Inicio sin mixes y sin Last.fm vinculado: se explica qué hace
  /// falta, y vincular Last.fm queda como opción aparte.
  static String get homeNoMixesTitle => AppCatalog.of('Your mixes start here');
  static String get homeNoMixesMessage =>
      AppCatalog.of('Listen to some music and your mixes will appear here');

  /// Vacío de Inicio cuando ningún servicio de recomendación trabaja: no se
  /// promete nada.
  static String get homeNoServiceTitle => AppCatalog.of('No mixes available');
  static String get homeNoServiceMessage => AppCatalog.of(
    'No recommendation service is active on this server right now',
  );

  /// Aviso: vinculado, pero todavía sin datos suficientes.
  static String get homeWarmingTitle =>
      AppCatalog.of('Personalization warming up');
  static String get homeProRequiredTitle =>
      AppCatalog.of('Recommendations paused');
  static String get homeProRequiredMessage => AppCatalog.of(
    'Paused: Last.fm requires Pro on this server. Your scrobbles still arrive.',
  );

  /// Insignia de una tarjeta de mix según su estrategia.
  static String mixBadge(MixKind kind) => switch (kind) {
    MixKind.daily => AppCatalog.of('Daily mix'),
    MixKind.discovery => AppCatalog.of('Discovery'),
    MixKind.deepCuts => AppCatalog.of('Deep cuts'),
    MixKind.artist => AppCatalog.of('Artist mix'),
    MixKind.genre => AppCatalog.of('Genre mix'),
    MixKind.radio => AppCatalog.of('Radio'),
  };

  /// Título de una tarjeta de mix: el servidor sólo manda `kind` y
  /// `slot`; el texto lo pone el cliente.
  static String mixCardTitle(MixKind kind, int slot) => switch (kind) {
    MixKind.daily => AppCatalog.of('Daily Mix {slot}').replaceAll('{slot}', '$slot'),
    MixKind.discovery => AppCatalog.of('Discovery Mix'),
    MixKind.deepCuts => AppCatalog.of('Deep Cuts'),
    // Reserva si `title` viene null.
    MixKind.artist => AppCatalog.of('Artist Mix'),
    MixKind.genre => AppCatalog.of('Genre Mix'),
    MixKind.radio => AppCatalog.of('Radio'),
  };

  /// Aviso cuando el enlace de la atribución de Last.fm no se pudo abrir.
  static String get homeLastFmLinkNotOpened =>
      AppCatalog.of("Couldn't open Last.fm. Try again in a moment.");

  /// Subtítulo de una tarjeta de playlist con su número de pistas
  /// (sección `Your playlists` de Home).
  static String playlistTrackCountLabel(int count) {
    if (count == 1) return AppCatalog.of('1 song');
    return AppCatalog.of('{count} songs').replaceAll('{count}', '$count');
  }

  // ---------------------------------------------------------------------
  // 5. Search.
  // ---------------------------------------------------------------------

  static String get searchTitle => AppCatalog.of('Search');
  static String get searchHint => AppCatalog.of('Songs, artists, albums');
  static String get searchRecent => AppCatalog.of('Recent searches');
  static String get searchRecentClear => AppCatalog.of('Clear');
  static String searchRecentRemove(String query) =>
      AppCatalog.of('Remove "{query}" from recent searches')
          .replaceAll('{query}', query);
  static String get searchBrowse => AppCatalog.of('Browse');
  static String get searchNoResults => AppCatalog.of('No results found');
  static String get searchError => AppCatalog.of('Search failed. Try again');
  static String get searchOnYourServer => AppCatalog.of('On your server');

  /// Bloque de descripción de la página externa de artista.
  static String get artistAbout => AppCatalog.of('About');
  static String get artistAboutMore => AppCatalog.of('More');
  static String get artistAboutLess => AppCatalog.of('Less');
  static String get searchNotOnYourServerYet =>
      AppCatalog.of('Not on your server yet');
  static String get searchNotOnServerSub => AppCatalog.of(
    'Melora found these elsewhere. Download one and it lands on your server for good.',
  );
  static String get importSpotifyAction => AppCatalog.of('Import playlist');
  static String get searchFilterAll => AppCatalog.of('All');
  static String get searchFilterSongs => AppCatalog.of('Songs');
  static String get searchFilterArtists => AppCatalog.of('Artists');
  static String get searchFilterAlbums => AppCatalog.of('Albums');
  static String get searchArtists => AppCatalog.of('Artists');
  static String get searchAlbums => AppCatalog.of('Albums');
  static String searchResultsFor(String query) =>
      AppCatalog.of('Results for “{query}”').replaceAll('{query}', query);
  static String playlistCoverLabel(String playlistName) =>
      AppCatalog.of('Cover of {playlistName}')
          .replaceAll('{playlistName}', playlistName);
  static String get searchExternalUnavailable => AppCatalog.of(
    'Search outside your server is unavailable right now. What is already on your server is shown above.',
  );
  static String get searchExternalRateLimited => AppCatalog.of(
    'Too many searches outside your server. Try again in a moment.',
  );
  static String get searchQueryTooLong =>
      AppCatalog.of('That search is too long.');
  static String get searchSongs => AppCatalog.of('Songs');

  // ---------------------------------------------------------------------
  // 6. Album.
  // ---------------------------------------------------------------------

  static String get albumPlay => AppCatalog.of('Play');
  static String get albumShuffle => AppCatalog.of('Shuffle');
  static String get albumDownloadAll => AppCatalog.of('Download all');
  static String get albumCancelDownload => AppCatalog.of('Cancel download');
  static String get albumSave => AppCatalog.of('Save album');

  /// Etiqueta del botón del álbum del catálogo real (desviación del
  /// prototipo); "Saved" es [albumSavedState].
  static String get albumSaveShort => AppCatalog.of('Save');
  static String get albumSavedState => AppCatalog.of('Saved');
  static String get albumNotFound =>
      AppCatalog.of('This album could not be found');
  static String get externalAlbumUnavailable => AppCatalog.of(
    'This album cannot be loaded from outside your server right now. Try '
    'again later',
  );
  static String get externalAlbumRateLimited => AppCatalog.of(
    'Too many requests outside your server. Try again in a moment',
  );
  static String get genreKicker => AppCatalog.of('Genre');
  static String get genreNotFound =>
      AppCatalog.of('This genre could not be found');
  static String get genreEmpty => AppCatalog.of('No songs found for this genre');
  static String get genreUnavailable => AppCatalog.of(
    'This genre cannot be loaded from outside your server right now. Try '
    'again later',
  );
  static String get genreRateLimited => AppCatalog.of(
    'Too many requests outside your server. Try again in a moment',
  );

  /// Rótulos del hero de detalle (`albumOf` / `artistOf` /
  /// `playlistOf`).
  static String get detailKindArtist => AppCatalog.of('Artist');
  static String get detailKindPlaylist => AppCatalog.of('Playlist');

  /// "Playing from" de una cola con contexto Liked Songs.
  static String get playingFromLikedSongs => AppCatalog.of('Liked Songs');
  static String get detailKindImportedPlaylist =>
      AppCatalog.of('Imported playlist');

  /// Marca bajo el título de una playlist importada.
  static String get playlistImportedFromSpotify =>
      AppCatalog.of('Imported from Spotify');
  static String playlistSavedFromMix(String title) =>
      AppCatalog.of('Saved from {title}').replaceAll('{title}', title);
  static String get playlistOriginLinkCopied =>
      AppCatalog.of('Spotify link copied');
  static String playlistPendingCount(int count) => count == 1
      ? AppCatalog.of('1 pending')
      : AppCatalog.of('{count} pending').replaceAll('{count}', '$count');

  /// Anuncio al resolverse filas sin pista.
  static String importRowResolved(String title) =>
      AppCatalog.of('{title} found').replaceAll('{title}', title);
  static String importRowsResolved(int count) =>
      AppCatalog.of('{count} songs found').replaceAll('{count}', '$count');

  /// Avisos de una importación en segundo plano.
  static String importFinishedToast(String name) => name.isEmpty
      ? AppCatalog.of('Import finished')
      : AppCatalog.of('Import finished · {name}').replaceAll('{name}', name);
  static String importFailedToast(String name) => name.isEmpty
      ? AppCatalog.of('Import failed')
      : AppCatalog.of('Import failed · {name}').replaceAll('{name}', name);
  static String get importOpenPlaylist => AppCatalog.of('Open playlist');
  static String get importTryAgain => AppCatalog.of('Try again');

  /// Cabecera de la playlist mientras se importa.
  static String get importHeaderReading =>
      AppCatalog.of('Reading from Spotify…');
  static String importHeaderFinding(int done, int total) => AppCatalog.fill(
    AppCatalog.of('Finding songs · {done} of {total}'),
    {'done': '$done', 'total': '$total'},
  );
  static String get importHeaderFindingUnknown =>
      AppCatalog.of('Finding songs…');
  static String get importCardFallbackName => AppCatalog.of('Spotify playlist');
  static String get unresolvedLookingForIt => AppCatalog.of('Looking for it…');
  static String get unresolvedNeedsPick => AppCatalog.of('Needs your pick');
  static String get unresolvedNotFound => AppCatalog.of('Not found');
  static String get unresolvedMenuTooltip => AppCatalog.of('More');
  static String get unresolvedRemoveFromPlaylist =>
      AppCatalog.of('Remove from playlist');
  static String detailMinutes(int minutes) =>
      AppCatalog.of('{minutes} min').replaceAll('{minutes}', '$minutes');
  static String artistAlbumCount(int count) => count == 1
      ? AppCatalog.of('1 album')
      : AppCatalog.of('{count} albums').replaceAll('{count}', '$count');
  static String mixMadeFor(String name) =>
      AppCatalog.of('Made for {name}').replaceAll('{name}', name);

  /// Un mix vacío no es una playlist vacía: lo rehace el servidor, no el usuario.
  static String get mixEmpty =>
      AppCatalog.of('This mix has no tracks right now');
  static String mixUpdated(DateTime generatedAt) => AppCatalog.of(
    'Updated {date}',
  ).replaceAll('{date}', historyDateLabel(generatedAt.toLocal()));
  static String get albumEmpty => AppCatalog.of('This album has no tracks');
  static String get albumKindAlbum => AppCatalog.of('Album');
  static String get albumKindSingle => AppCatalog.of('Single');
  static String get albumKindEp => AppCatalog.of('EP');

  // ---------------------------------------------------------------------
  // 7. Artist.
  // ---------------------------------------------------------------------

  static String get artistFollow => AppCatalog.of('Follow');
  static String get artistFollowingState => AppCatalog.of('Following');
  static String get artistDiscography => AppCatalog.of('Discography');
  static String get artistSimilarArtists => AppCatalog.of('Fans also like');
  static String get artistNotFound =>
      AppCatalog.of('This artist could not be found');
  static String get externalArtistUnavailable => AppCatalog.of(
    'This artist cannot be loaded from outside your server right now. Try '
    'again later',
  );
  static String get externalArtistRateLimited => AppCatalog.of(
    'Too many requests outside your server. Try again in a moment',
  );

  // `monthlyListenersLabel` se retiró aquí: la ficha de artista de la
  // biblioteca no muestra ese dato y la de artista **externo** pinta el texto
  // que manda el servidor, así que no lo llamaba nadie.

  // ---------------------------------------------------------------------
  // 8. Playlist.
  // ---------------------------------------------------------------------

  static String get playlistEdit => AppCatalog.of('Edit');
  static String get mixNotFound => AppCatalog.of('This mix could not be found');
  static String get mixLoadFailed => AppCatalog.of("Couldn't load this mix");
  static String get radioBuilding => AppCatalog.of('Building your radio…');
  static String get radioNotEnoughMusic =>
      AppCatalog.of('Not enough music to build this radio yet');
  static String get radioStarting => AppCatalog.of('Starting radio…');
  static String get radioReady => AppCatalog.of('Your radio is ready');
  static String get heroMoreOptions => AppCatalog.of('More options');
  static String get radioNotFound =>
      AppCatalog.of("This radio can't be started");
  static String get radioRateLimited =>
      AppCatalog.of('Too many radios requested. Try again in a moment');
  static String get radioDailyLimit => AppCatalog.of(
    "You've started a lot of new radios today. Try again later, or open one you already have.",
  );
  static String get radioStartFailed =>
      AppCatalog.of("Couldn't start the radio. Try again");
  static String get playlistSaveAsPlaylist =>
      AppCatalog.of('Save as playlist');
  static String get playlistEmpty =>
      AppCatalog.of('This playlist has no tracks yet');
  static String get playlistNotFound =>
      AppCatalog.of('This playlist could not be found');
  static String get playlistsLoadFailed =>
      AppCatalog.of("Your playlists couldn't be loaded");
  static String get playlistLoadFailed =>
      AppCatalog.of("This playlist couldn't be loaded. Try again");
  static String get playlistSavedAsPlaylistConfirmation =>
      AppCatalog.of('Saved to Your Library');
  static String get mixSaveOpen => AppCatalog.of('Open');
  static String get mixSaveRetry => AppCatalog.of('Retry');
  static String get mixSaveSaving => AppCatalog.of('Saving playlist…');
  static String get mixSaveFailed =>
      AppCatalog.of("Couldn't save this mix as a playlist");
  static String get mixSaveGenerationGone =>
      AppCatalog.of('This mix was refreshed. Review it and save again');
  static String get mixSaveUnconfirmed =>
      AppCatalog.of("Couldn't confirm the save. Check your Library");
  static String get mixSaveLimitReached =>
      AppCatalog.of("You've reached the playlist limit");

  // ---------------------------------------------------------------------
  // 9. Library (hub).
  // ---------------------------------------------------------------------

  static String get libraryTitle => AppCatalog.of('Your library');
  static String get libraryHistorySub => AppCatalog.of('Last 30 days');
  static String libraryPlaylistCount(int count) {
    if (count == 1) return AppCatalog.of('1 playlist');
    return AppCatalog.of('{count} playlists').replaceAll('{count}', '$count');
  }

  static String libraryArtistCount(int count) {
    if (count == 1) return AppCatalog.of('1 artist');
    return AppCatalog.of('{count} artists').replaceAll('{count}', '$count');
  }

  static String get libraryEmptyTitle => AppCatalog.of('Your library is empty');
  static String get libraryEmptySub => AppCatalog.of(
    'Like songs, save albums and follow artists, and they land here.',
  );

  /// Llamada a la acción de un estado vacío de biblioteca.
  static String get libraryDiscover => AppCatalog.of('Discover music');
  static String get libraryLikedSongs => AppCatalog.of('Liked songs');
  static String get libraryHistory => AppCatalog.of('History');
  static String get libraryPlaylists => AppCatalog.of('Playlists');
  static String get libraryAlbums => AppCatalog.of('Albums');
  static String get libraryArtists => AppCatalog.of('Artists');
  static String get libraryRecentlyAdded => AppCatalog.of('Recently added');
  static String get libraryCountPending => AppCatalog.of('—');

  // ---------------------------------------------------------------------
  // 9b. Catálogo del servidor.
  // ---------------------------------------------------------------------

  /// `503 unavailable`: la base de datos del servidor no responde.
  /// Distinta a propósito de "no encontrado" -- una es transitoria y se
  /// puede reintentar, la otra no.
  static String get catalogServerUnavailable =>
      AppCatalog.of('The server is unavailable right now. Try again later');

  /// Andamiaje del cliente. El contrato no distingue "sin permiso" (se oculta) de "este
  /// servidor no sirve la acción todavía" (se enseña apagada).
  static String get catalogDownloadDisabledHint =>
      AppCatalog.of('Coming soon: downloads from the real catalogue');

  // ---------------------------------------------------------------------
  // 10-12. Índices de Playlists / Albums / Artists.
  // ---------------------------------------------------------------------

  static String get sortRecent => AppCatalog.of('Recent');
  static String get sortAlphabetical => AppCatalog.of('A–Z');
  static String get sortByArtist => AppCatalog.of('By artist');
  static String get sortRecentlyAdded => AppCatalog.of('Recently added');
  static String get playlistSortLabel => AppCatalog.of('Sort');
  static String get playlistSortTitle => AppCatalog.of('Sort this playlist');
  static String get playlistSortSubtitle =>
      AppCatalog.of('Only changes how you see it, not the saved order.');
  static String get playlistSortCustom => AppCatalog.of('Custom order');
  static String get playlistSortByTitle => AppCatalog.of('Title');
  static String get playlistSortByAlbum => AppCatalog.of('Album');
  static String get playlistSortByAddedAt => AppCatalog.of('Date added');
  static String get playlistSortByDuration => AppCatalog.of('Duration');
  static String get playlistSortReverse => AppCatalog.of('Reverse order');
  static String get createPlaylist => AppCatalog.of('Create playlist');
  static String get importPlaylist => AppCatalog.of('Import playlist');
  static String get playlistCreate => AppCatalog.of('New playlist');
  static String get playlistsEmpty =>
      AppCatalog.of('You have no playlists yet');
  static String get albumsEmpty =>
      AppCatalog.of('You have no saved albums yet');
  static String get albumsLoadFailed =>
      AppCatalog.of("Couldn't load your saved albums");
  static String get artistsEmpty =>
      AppCatalog.of('You have no followed artists yet');
  static String get artistsLoadFailed =>
      AppCatalog.of("Couldn't load your followed artists");

  // ---------------------------------------------------------------------
  // 13. Liked songs.
  // ---------------------------------------------------------------------

  static String get likedSongsPrivateBadge =>
      AppCatalog.of('Only you can see this');
  static String get likedSongsEmpty => AppCatalog.of('No liked songs yet');
  static String get likedSongsEmptySub =>
      AppCatalog.of('Tap the heart on any track and it lands here.');
  static String get likedSongsLoadError =>
      AppCatalog.of("Couldn't load your liked songs");
  static String get likedSortTitle => AppCatalog.of('Sort Liked Songs');
  static String get likedSortByDateLiked => AppCatalog.of('Date liked');
  static String get likedSortByTitle => AppCatalog.of('Title');
  static String get likedSortByArtist => AppCatalog.of('Artist');
  static String get likedSortByAlbum => AppCatalog.of('Album');

  // ---------------------------------------------------------------------
  // 14. History.
  // ---------------------------------------------------------------------

  static String get historyEmpty =>
      AppCatalog.of('Your listening history will show up here');
  static String get historyToday => AppCatalog.of('Today');
  static String get historyYesterday => AppCatalog.of('Yesterday');
  static String get historyEarlier => AppCatalog.of('Earlier this week');
  static String get historyLoadMore => AppCatalog.of('Load more');
  static String get historyLoadError =>
      AppCatalog.of("Couldn't load your history");

  /// Cabecera de un día concreto del historial, p. ej. «Mon, Oct 5» o, en
  /// español, «lun, 5 oct». La ventana es de 30 días, así que el año nunca
  /// hace falta. El orden de las piezas es parte de la traducción (el español
  /// pone el día antes que el mes), por eso la plantilla es una clave propia.
  static String historyDateLabel(DateTime day) {
    final List<String> weekdays = <String>[
      AppCatalog.of('Mon'),
      AppCatalog.of('Tue'),
      AppCatalog.of('Wed'),
      AppCatalog.of('Thu'),
      AppCatalog.of('Fri'),
      AppCatalog.of('Sat'),
      AppCatalog.of('Sun'),
    ];
    return AppCatalog.fill(AppCatalog.of('{weekday}, {month} {day}'), {
      'weekday': weekdays[day.weekday - 1],
      'month': shortMonth(day),
      'day': '${day.day}',
    });
  }

  /// Mes abreviado en el idioma activo («Nov» / «nov»). Única fuente de meses
  /// cortos: las claves son las de [historyDateLabel].
  static String shortMonth(DateTime date) => <String>[
    AppCatalog.of('Jan'),
    AppCatalog.of('Feb'),
    AppCatalog.of('Mar'),
    AppCatalog.of('Apr'),
    AppCatalog.of('May'),
    AppCatalog.of('Jun'),
    AppCatalog.of('Jul'),
    AppCatalog.of('Aug'),
    AppCatalog.of('Sep'),
    AppCatalog.of('Oct'),
    AppCatalog.of('Nov'),
    AppCatalog.of('Dec'),
  ][date.month - 1];

  /// «Nov 4» / «Nov 4, 2025» o, en español, «4 nov» / «4 nov 2025». El orden
  /// de las piezas es parte de la traducción, por eso son claves de plantilla.
  static String shortDayMonth(DateTime local, {bool withYear = false}) {
    final String template = withYear
        ? AppCatalog.of('{month} {day}, {year}')
        : AppCatalog.of('{month} {day}');
    return AppCatalog.fill(template, {
      'month': shortMonth(local),
      'day': '${local.day}',
      'year': '${local.year}',
    });
  }

  // ---------------------------------------------------------------------
  // 15-16. Create / Edit playlist.
  // ---------------------------------------------------------------------

  // Límites de `playlist.name` y `playlist.description`.
  static const int playlistNameMaxLength = 100;
  static const int playlistDescriptionMaxLength = 300;
  static String get playlistNameLabel => AppCatalog.of('Name');
  static String get playlistDescriptionLabel => AppCatalog.of('Description');
  static String get playlistNameRequired =>
      AppCatalog.of('Give your playlist a name');
  static String get playlistNameTooLong =>
      AppCatalog.of(
        'Names can be up to {max} characters',
      ).replaceAll('{max}', '$playlistNameMaxLength');
  static String get playlistDescriptionTooLong =>
      AppCatalog.of(
        'Descriptions can be up to {max} characters',
      ).replaceAll('{max}', '$playlistDescriptionMaxLength');
  static String get playlistCreateFailed =>
      AppCatalog.of("Couldn't create the playlist. Try again");
  static String get playlistLimitReached =>
      AppCatalog.of("You've reached the playlist limit");
  static String get playlistSaveFailed =>
      AppCatalog.of("Couldn't save the playlist. Try again");
  static String get playlistActionFailed =>
      AppCatalog.of("That change couldn't be saved. Try again");
  static String get playlistDeleteFailed =>
      AppCatalog.of("Couldn't delete the playlist. Try again");
  static String get playlistChangedElsewhere => AppCatalog.of(
    'This playlist changed somewhere else. It has been reloaded',
  );
  // Texto propio (no está en el prototipo) y revisable. Un solo aviso
  // para cualquier cambio de la biblioteca que se revierte.
  static String get libraryUpdateFailed =>
      AppCatalog.of("Couldn't update your library. Try again.");
  static String get albumImportCapReached =>
      AppCatalog.of("You've reached today's limit for adding albums.");
  static String get albumNotImportable =>
      AppCatalog.of("This album can't be added.");
  static String get playlistCreated => AppCatalog.of('Playlist created');
  static String get playlistSaved => AppCatalog.of('Playlist saved');
  static String get playlistDeleted => AppCatalog.of('Playlist deleted');
  static String get playlistDelete => AppCatalog.of('Delete playlist');
  static String get playlistDeleteConfirmTitle =>
      AppCatalog.of('Delete this playlist?');
  static String playlistDeleteConfirmBody(String name) =>
      AppCatalog.of(
        '“{name}” will be removed from your library. This cannot be undone.',
      ).replaceAll('{name}', name);

  /// Reordenar a mano está disponible. El asa arrastra de verdad.
  static String get playlistReorderHint => AppCatalog.of('Drag to reorder');
  static String get save => AppCatalog.of('Save');

  // ---------------------------------------------------------------------
  // 17. Downloads.
  // ---------------------------------------------------------------------

  static String get downloadsTitle => AppCatalog.of('Downloads');
  static String get pauseAll => AppCatalog.of('Pause all');
  static String get resumeAll => AppCatalog.of('Resume all');
  static String get downloadsEmpty => AppCatalog.of('Nothing downloading');
  static String get downloadsEmptySub => AppCatalog.of(
    'Search for a track that is not on your server and Melora will fetch it.',
  );
  static String get downloadsFindMusic => AppCatalog.of('Find music');
  static String get downloadsServerNote =>
      AppCatalog.of('Downloads live on your server');
  static String get downloadsServerNoteSub => AppCatalog.of(
    'Every device signed into your server plays them straight away. No '
    're-downloading.',
  );
  static String get downloadsCancelRequest => AppCatalog.of('Cancel request');

  /// Fila del servidor sin `display_snapshot`: no hay título que enseñar.
  static String get downloadsUnknownTrack => AppCatalog.of('Unknown track');

  /// Textos de espera de una fila en cola. Son una propuesta revisable;
  /// no vienen de Spotify.
  static String downloadQueueWaitLabel(DownloadQueueWait wait) =>
      switch (wait) {
        DownloadQueueWait.pausedByYou => AppCatalog.of('Paused by you'),
        DownloadQueueWait.pausedByAdmin => AppCatalog.of(
          'Downloads are paused by the administrator',
        ),
        DownloadQueueWait.slowedDown => AppCatalog.of(
          "Downloads are paused for a few minutes so YouTube doesn't block "
          'this server',
        ),
        DownloadQueueWait.oneAtATime => AppCatalog.of(
          'Downloading one at a time for a while',
        ),
        DownloadQueueWait.yourLimit => AppCatalog.of(
          'You already have the maximum downloads running at once',
        ),
        DownloadQueueWait.waitingTurn => AppCatalog.of(
          'Waiting for other downloads on this server',
        ),
        DownloadQueueWait.deferred => AppCatalog.of(
          'Will be requested as yours finish',
        ),
        DownloadQueueWait.waitingToStart => AppCatalog.of('Waiting to start'),
      };

  /// Avisos de «Pause all / Resume all». Propuesta, revisable.
  static String get downloadsResumed => AppCatalog.of('Downloads resumed');

  /// Aviso al subir una pista en cola desde una lista.
  static String get downloadsNext => AppCatalog.of('Downloads next');

  /// El servidor rechazo rotar con 409 (`not_queued` o `not_in_bulk`): la cola
  /// cambio entretanto. Para quien toca es lo mismo, asi que un solo texto.
  static String get downloadQueueChanged =>
      AppCatalog.of("Can't move this track right now");
  static String get downloadsPaused => AppCatalog.of('Downloads paused');

  static String get liveUpdatesPaused => AppCatalog.of('Live updates paused');

  /// La última lectura de Descargas falló; la lista de abajo es la anterior.
  static String get downloadsRefreshError =>
      AppCatalog.of('Couldn’t refresh. Showing the last list.');

  // ---------------------------------------------------------------------
  // 18. Needs your pick.
  // ---------------------------------------------------------------------

  static String get needsPickTitle => AppCatalog.of('Needs your pick');
  static String get needsPickChoose => AppCatalog.of('Choose this version');

  /// Hoja de seleccion de version.
  ///
  /// El prototipo solo tiene este texto, y asume que siempre hay varias. En la
  /// practica lo normal es que haya **una**: la mayoria de las preguntas no son
  /// un empate entre dos grabaciones, son una sola candidata con algo flojo --
  /// la duracion, que sea un video. Si no, saldria
  /// "We found several versions" encima de una unica fila.
  static String get needsPickSheetTitle =>
      AppCatalog.of('We found several versions');

  /// El mismo sitio cuando solo hay una. No es una variante cosmetica: decir
  /// "varias" delante de una es exactamente el tipo de frase que no sostiene lo
  /// que enseña, y de eso lleva este proyecto dieciocho hallazgos.
  static String get needsPickSheetTitleOne =>
      AppCatalog.of("We're not sure about this one");
  static String get needsPickSheetSubtitleOne => AppCatalog.of(
    'Melora found this version but it has something off. Confirm it, or say '
    'none of these.',
  );
  static String get needsPickSheetSubtitle => AppCatalog.of(
    'Pick the one you want on your server. Melora downloads only that one.',
  );
  static String get needsPickCancel => AppCatalog.of('Cancel');
  static String get needsPickNoCandidates =>
      AppCatalog.of('No versions to choose from right now');

  /// La confianza se enseña en banda (Alta/Media/Baja), **nunca**
  /// como un porcentaje exacto. Una cadena por banda y no un marcador con la
  /// etiqueta de la banda: en espa\u00F1ol el adjetivo va detr\u00E1s y en min\u00FAscula
  /// (\u00ABCoincidencia alta\u00BB), y \u00ABAlta\u00BB sola no se puede recolocar.
  static String needsPickConfidenceLabel(MatchBand band) => switch (band) {
    MatchBand.high => AppCatalog.of('High match'),
    MatchBand.medium => AppCatalog.of('Medium match'),
    MatchBand.low => AppCatalog.of('Low match'),
  };

  /// Las comillas van como car\u00E1cter literal en la clave, no como escape
  /// `\u201C`: la prueba de claves no resuelve escapes `\u` al leer el c\u00F3digo.
  static String needsPickExplanation(String trackTitle) => AppCatalog.of(
    'Melora found several versions of “{title}” and is not '
    'confident enough to pick one. Choose the right one.',
  ).replaceAll('{title}', trackTitle);

  // -- Lo que el prototipo no tenia ----------------------

  /// Seccion del subtitulo de cada fila. El prototipo ponia el bitrate, que no
  /// se sabe hasta descargar; esto es lo que si se sabe al identificar.
  static String get needsPickOfficialAudio => AppCatalog.of('Official Audio');
  static String get needsPickVideo => AppCatalog.of('Video');

  /// 13.3 punto 4: el usuario elige, **o marca "ninguno de estos"**. Sin esta
  /// salida, cuando ninguna de las versiones ofrecidas es la buena no queda
  /// mas que cerrar la hoja y dejar la pista sin resolver para siempre.
  static String get needsPickNoneOfThese => AppCatalog.of('None of these');
  static String get needsPickDismissed =>
      AppCatalog.of("Marked as none of these. Melora won't download any of them.");

  /// El desplegable de descartadas (13.3 punto 3). Nace cerrado: es
  /// informacion para cuando ninguna de las ofrecidas sirve, no lo primero que
  /// hay que leer.
  static String needsPickDiscardedToggle(int count, {required bool expanded}) {
    final bool isSingular = count == 1;
    // Una cadena por caso y no «verbo + número + sustantivo» pegados: el
    // español concuerda el participio con el número («1 versión rechazada»).
    if (expanded) {
      return isSingular
          ? AppCatalog.of('Hide 1 rejected version')
          : AppCatalog.of(
              'Hide {count} rejected versions',
            ).replaceAll('{count}', '$count');
    }
    return isSingular
        ? AppCatalog.of('Show 1 rejected version')
        : AppCatalog.of(
            'Show {count} rejected versions',
          ).replaceAll('{count}', '$count');
  }

  /// Por que Melora no esta segura de un candidato, traducido del codigo que
  /// manda el servidor.
  ///
  /// El servidor manda codigos y **no** frases porque una ventana en ingles
  /// mostraba texto en español: `duracion desconocida en algun lado`. El servidor no decide el idioma de la interfaz, y ademas un codigo
  /// es mejor evidencia -- reescribir una frase no debe cambiar lo que
  /// significa una fila guardada hace seis meses.
  static String needsPickDegradation(String code) => switch (code) {
    'duration_unknown' => AppCatalog.of("its length isn't known"),
    'duration_not_exact' => AppCatalog.of("the length doesn't match exactly"),
    'artist_unverified' => AppCatalog.of("the artist couldn't be verified"),
    'not_official_audio' => AppCatalog.of(
      "it's a video, not the official audio",
    ),
    'explicitness_conflict' => AppCatalog.of('explicit/clean mismatch'),
    'version_tags_conflict' => AppCatalog.of(
      'it looks like a different version',
    ),
    'album_rescue_unverified' => AppCatalog.of(
      'found through the album, artist unchecked',
    ),
    _ => AppCatalog.of('Melora is not fully sure about this one'),
  };

  /// Las de un candidato, en una linea.
  static String needsPickDegradations(List<String> codes) =>
      codes.map(needsPickDegradation).join(' · ');

  /// Motivo de descarte de una version ya asignada a otra cancion del
  /// servidor: no es un filtro, y esa fila no se puede elegir.
  static const String needsPickTakenByOtherTrack = 'taken_by_other_track';

  /// Por que se descarto, traducido del codigo que manda el servidor.
  ///
  /// Se traduce aqui y no se enseña el codigo crudo porque "title_mismatch" no
  /// le dice nada a nadie. Un motivo que este cliente no conozca todavia sale
  /// como texto generico en vez de como un identificador tecnico: la pantalla
  /// no debe inventarse una explicacion, pero tampoco escupir jerga.
  static String needsPickDiscardReason(String code) => switch (code) {
    'title_mismatch' => AppCatalog.of('Rejected: the title is different'),
    'artist_mismatch' => AppCatalog.of('Rejected: the artist is different'),
    'duration_out_of_range' => AppCatalog.of(
      'Rejected: the length is too different',
    ),
    'negative_keyword' => AppCatalog.of(
      'Rejected: looks like a karaoke or cover',
    ),
    'unavailable' => AppCatalog.of('Rejected: not available on this server'),
    'no_video_id' => AppCatalog.of('Rejected: incomplete result'),
    needsPickTakenByOtherTrack => AppCatalog.of(
      'Already used by another song on this server',
    ),
    _ => AppCatalog.of("Rejected by Melora's filters"),
  };

  /// `dismissed`: se descartaron las versiones propuestas; no hay nada que
  /// elegir y tampoco se identificó sola.
  static String get needsPickAlreadyDismissed =>
      AppCatalog.of('The suggested versions were dismissed.');

  /// `resolved_manual`: ya se eligió una versión (desde otro dispositivo, por
  /// ejemplo).
  static String get needsPickAlreadyChosen =>
      AppCatalog.of('A version has already been chosen for this track.');

  /// Elección aceptada en un expediente de importación o en el enlace de una
  /// canción: el servidor hace el resto y el cliente no pide descarga.
  static String get needsPickChosenByServer => AppCatalog.of('Version chosen.');

  /// Se identifico sola: no hay nada que elegir, y decirlo es mejor que abrir
  /// una hoja vacia.
  static String get needsPickResolvedOnItsOwn =>
      AppCatalog.of('Melora identified this track on its own.');

  /// Alguien eligio desde otro dispositivo mientras esta hoja estaba abierta.
  /// No es un error: la decision esta tomada.
  static String get needsPickAlreadyDecided =>
      AppCatalog.of('Someone already picked a version for this track.');

  /// `downloads.request` retirado. No es un fallo de red y reintentar no va a
  /// funcionar, asi que se dice lo que es.
  static String get needsPickNotAllowed => AppCatalog.of(
    "You don't have permission to request downloads on this server.",
  );

  /// `no_candidates`: Melora no encontro ninguna version. No es un fallo ni
  /// algo que reintentar vaya a arreglar hoy, asi que se dice tal cual.
  static String get needsPickNothingFound =>
      AppCatalog.of("Melora couldn't find any version of this track.");

  /// `transient_failure`: fallo del proveedor. Aqui reintentar **si** sirve, y
  /// decir "no se encontro" habria escondido justo eso.
  static String get needsPickTryAgain => AppCatalog.of(
    'Your server had trouble reaching the music service. Try again.',
  );

  /// `insufficient_metadata`: la pista no tiene bastante informacion para
  /// buscarla. Lo que hay que arreglar son los datos, no la busqueda.
  static String get needsPickNotEnoughInfo => AppCatalog.of(
    "This track doesn't have enough information to search for it.",
  );

  /// `version_taken_by_other_track`: la versión elegida ya es de otra canción.
  static String get needsPickVersionTaken => AppCatalog.of(
    'That version already belongs to another song. Pick a different one.',
  );

  /// `expired`: el expediente caducó (todas las versiones quedaron ocupadas).
  /// El siguiente Download abre una resolución nueva.
  static String get needsPickExpired => AppCatalog.of(
    'The versions found for this track are no longer available. Tap '
    'Download again to search anew.',
  );

  static String get needsPickServerUnreachable => AppCatalog.of(
    "Couldn't reach your server. Check your connection and try again.",
  );
  static String get needsPickFailed =>
      AppCatalog.of("Melora couldn't identify this track right now.");

  // ---------------------------------------------------------------------
  // 19. Player completo.
  // ---------------------------------------------------------------------

  static String get playerQueue => AppCatalog.of('Queue');
  static String get playerAddToPlaylist => actionAddToPlaylist;
  static String get playerNowPlaying => AppCatalog.of('Now playing');
  static String get playerPrevious => AppCatalog.of('Previous');
  static String get playerNext => AppCatalog.of('Next');
  static String get playerPause => AppCatalog.of('Pause');
  static String get playerRepeat => AppCatalog.of('Repeat');
  static String get playerNothingPlaying =>
      AppCatalog.of('Nothing is playing right now');
  static String get playerFormatInfoTitle => AppCatalog.of('File info');

  /// Ficha técnica real del asset. Se componen los datos que el
  /// asset trae de verdad; Melora nunca promete un formato que la fuente no
  /// entrega.
  static String playerFormatInfoLine({
    required String codec,
    required int bitrateKbps,
    required int sampleRateHz,
    required int channels,
    required String container,
  }) {
    final String kHz = formatDecimal(sampleRateHz / 1000);
    final String channelLabel = channels == 2
        ? AppCatalog.of('Stereo')
        : AppCatalog.of('{count} ch').replaceAll('{count}', '$channels');
    return '${codec.toUpperCase()} · $bitrateKbps kbps · $kHz kHz · '
        '$channelLabel · ${container.toUpperCase()}';
  }

  // ---------------------------------------------------------------------
  // 20. Queue.
  // ---------------------------------------------------------------------

  static String get queueNowPlaying => AppCatalog.of('Now playing');
  static String get queueNextUp => AppCatalog.of('Next up');
  static String get queueClear => AppCatalog.of('Clear');
  static String get queuePlayingFrom => AppCatalog.of('Playing from');
  static String get queueOpen => AppCatalog.of('Open');
  static String get queueEmpty => AppCatalog.of('Your queue is empty');
  static String get queueNothingNext => AppCatalog.of('Nothing queued');
  static String get queueNothingNextSub =>
      AppCatalog.of('Use Add to queue on any song to line it up here.');
  static String get queueRemove => AppCatalog.of('Remove');

  /// Contador de "Next up": "3 · Rock Classics". Sin origen es sólo
  /// el número, que no es texto y no pasa por el catálogo.
  static String queueMeta(int count, String? source) => source == null
      ? '$count'
      : AppCatalog.fill(AppCatalog.of('{count} · {source}'), {
          'count': '$count',
          'source': source,
        });

  // ---------------------------------------------------------------------
  // 21-22. Profile.
  // ---------------------------------------------------------------------

  static String get profileTitle => AppCatalog.of('Profile');
  static String get profileServerCardTitle => AppCatalog.of('Your server');
  static String profileServerVersion(String version) =>
      AppCatalog.of('Version {version}').replaceAll('{version}', version);
  static String get profileEditProfile => AppCatalog.of('Edit profile');
  static String get profileAccount => AppCatalog.of('Your account');
  static String get profileAppearance => AppCatalog.of('Appearance');
  static String get profileNotifications => AppCatalog.of('Notifications');
  static String get profilePrivacy => AppCatalog.of('Privacy');
  static String get profilePrivacyAttributionNotice => AppCatalog.of(
    'Your listening data may be sent to Last.fm if you link your account',
  );
  static String get profileDevices => AppCatalog.of('Devices');
  static String get profileDevicesSignOutOne =>
      AppCatalog.of('Sign out of this device');
  static String get profileDevicesSignOutOthers =>
      AppCatalog.of('Sign out of other devices');
  static String get profileDevicesSignOutAll =>
      AppCatalog.of('Sign out of all devices');
  static String get profileHelp => AppCatalog.of('Help and about');

  /// Línea bajo el nombre. Cuenta lo **del usuario**, no las pistas de la
  /// instancia.
  /// **Desviación consciente del diseño aprobado.**
  ///
  /// El prototipo pone "Listener since 2023" como texto fijo. Pero "Listener"
  /// es el nombre de un **rol real**, así que un Owner leería "Listener since
  /// 2026" en su propio perfil y lo entendería como su rol: la palabra no
  /// describe nada del usuario y sugiere algo falso.
  ///
  /// "Member" no colisiona con ningún rol del catálogo y dice lo mismo que el
  /// diseño quería decir. Es una palabra, no un rediseño: la fila, su sitio y
  /// su forma no cambian.
  static String profileMeta(int year, int? likedCount) {
    if (likedCount == null) {
      return AppCatalog.of('Member since {year}').replaceAll('{year}', '$year');
    }
    if (likedCount == 1) {
      return AppCatalog.of(
        'Member since {year} · 1 liked song',
      ).replaceAll('{year}', '$year');
    }
    return AppCatalog.fill(
      AppCatalog.of('Member since {year} · {count} liked songs'),
      {'year': '$year', 'count': '$likedCount'},
    );
  }

  static String get profileOnline => AppCatalog.of('Online');
  static String get profileStatTracks => AppCatalog.of('tracks');
  static String get profileStatAlbums => AppCatalog.of('albums');
  static String get profileStatOnDisk => AppCatalog.of('on disk');
  static String get serverCardNoMusic => AppCatalog.of('No music yet');
  static String get serverCardNoMusicMobileHint =>
      AppCatalog.of('0 tracks · 0 albums');
  static String get serverCardNoMusicDesktopHint =>
      AppCatalog.of('search for something to download');
  static String get serverCardFailedMobile =>
      AppCatalog.of("Couldn't load the server figures");
  static String get serverCardRetryMobile => AppCatalog.of('Tap to retry');
  static String get serverCardFailedDesktop =>
      AppCatalog.of("Couldn't load server details");
  static String get serverCardRetryDesktop => AppCatalog.of('Try again');
  static String get serverCardLoading =>
      AppCatalog.of('Loading server figures');
  static const String serverCardUnknown = '—';
  static String serverCardVersion(String version) =>
      version.startsWith('v') ? version : 'v$version';
  static String serverCardUsedOf(String total) =>
      AppCatalog.of('used of {total}').replaceAll('{total}', total);

  /// Tamaño de disco para la tarjeta: «1.2 TB», «48 GB» o «512 MB», sin el
  /// «.0» sobrante («2 TB»).
  static String serverCardDiskBytes(int bytes) {
    const int megabyte = 1000 * 1000;
    const int gigabyte = 1000 * megabyte;
    const int terabyte = 1000 * gigabyte;
    if (bytes >= terabyte) {
      return '${formatDecimal(bytes / terabyte, trimZero: true)} TB';
    }
    if (bytes >= gigabyte) {
      return '${(bytes / gigabyte).round()} GB';
    }
    return '${(bytes / megabyte).round()} MB';
  }
  static String get profileServer => AppCatalog.of('Server');
  static String get profileChangeServer => AppCatalog.of('Change server');
  static String get profileChangingServer =>
      AppCatalog.of('Signing out and changing server…');
  static String get settingsSigningOut => AppCatalog.of('Signing out…');
  static String get accountSigningOutAll =>
      AppCatalog.of('Signing out everywhere…');
  static String get accountSignOutAllFailed => AppCatalog.of(
    "Couldn't sign out everywhere. Your other devices are still signed in. "
    'Try again.',
  );
  static String get profileChangeServerSub =>
      AppCatalog.of('Signs you out of this server on this device.');
  static String get profileLastFmConnected => AppCatalog.of('Connected');
  static String get profileLastFmNotConnected =>
      AppCatalog.of('Not connected');
  static String get recommendationsTitle => AppCatalog.of('Recommendations');
  static String get recommendationsSub =>
      AppCatalog.of('Services that learn from what you play');
  static String get recommendationsEmpty => AppCatalog.of(
    'No recommendation services are set up on this server yet.',
  );
  static String get recommendationsPausedPro =>
      AppCatalog.of('Paused: Pro required');
  static String get recommendationsStateActive => AppCatalog.of('Active');
  static String get recommendationsStatePaused => AppCatalog.of('Paused');
  static String get recommendationsStatus => AppCatalog.of('Status');
  static String get listenBrainzIntro => AppCatalog.of(
    'A service run by this server. There is nothing to link and no account to sign in to.',
  );
  static String get listenBrainzAttribution => AppCatalog.of(
    'Data from ListenBrainz and MusicBrainz (MetaBrainz Foundation); tags CC BY-NC-SA 3.0',
  );
  static String get listenBrainzLinkNotOpened =>
      AppCatalog.of("Couldn't open the link. Try again in a moment.");
  static String get profileAdminTitle =>
      AppCatalog.of('Server administration');
  static String get profileAdminSub =>
      AppCatalog.of('These controls affect every account on your server.');

  /// "12480" → "12,480" en inglés y «12.480» en español.
  static String compactCount(int value) => formatGroupedInt(value);

  // Subvistas de perfil.
  static String get editProfileLead =>
      AppCatalog.of('Display name and avatar for this server.');
  static String get editProfileAvatarHint =>
      AppCatalog.of('PNG or JPG, up to 2 MB');
  static String get editProfileChange => AppCatalog.of('Change');
  static String get editProfileDisplayName => AppCatalog.of('Display name');
  static String get editProfileEmail => AppCatalog.of('Email');
  static String get accountLead =>
      AppCatalog.of('Password and the devices signed in.');
  static String get accountSignIn => AppCatalog.of('Sign-in');
  static String get accountEditPill => AppCatalog.of('Edit');
  static String get accountSecurity => AppCatalog.of('Security');
  static String get accountTwoFactor =>
      AppCatalog.of('Two-factor authentication');
  static String get accountComingSoon => AppCatalog.of('Coming soon');
  static String get accountUseHistory => AppCatalog.of('Use my history');
  static String get accountUseHistorySub =>
      AppCatalog.of('Shape mixes and recommendations');
  static String get accountChangePassword => AppCatalog.of('Change password');
  static String get changePasswordCurrent => AppCatalog.of('Current password');
  static String get changePasswordNew => AppCatalog.of('New password');
  static String get changePasswordConfirm =>
      AppCatalog.of('Confirm new password');
  static String get changePasswordHint => AppCatalog.of('At least 10 characters.');
  static String get changePasswordSignedOutNote =>
      AppCatalog.of("You'll be signed out on your other devices.");
  static String get changePasswordSave => AppCatalog.of('Save password');
  static String get changePasswordSaving => AppCatalog.of('Saving…');
  static String get changePasswordDone => AppCatalog.of('Password changed');
  static String get changePasswordMismatch =>
      AppCatalog.of("The passwords don't match.");
  static String get changePasswordCurrentRequired =>
      AppCatalog.of('Enter your current password.');
  static String get changePasswordWrongCurrent =>
      AppCatalog.of('Wrong password.');
  static String get changePasswordPolicy => AppCatalog.of(
    "Use 10–256 characters. Avoid common passwords and the server's name.",
  );
  static String get changePasswordRateLimited =>
      AppCatalog.of('Too many attempts. Wait a moment and try again.');
  static String get changePasswordFailed => AppCatalog.of(
    'Password not changed. Check your connection and try again.',
  );
  static String get accountChangeEmail => AppCatalog.of('Change email');
  static String get accountAddEmail => AppCatalog.of('Add email');
  static String get accountEmailChangePill => AppCatalog.of('Change');
  static String get changeEmailNew => AppCatalog.of('New email');
  static String get changeEmailHint =>
      AppCatalog.of('Leave empty to remove your email.');
  static String get changeEmailSave => AppCatalog.of('Save email');
  static String get changeEmailSaving => AppCatalog.of('Saving…');
  static String get changeEmailDone => AppCatalog.of('Email updated');
  static String get changeEmailRemoved => AppCatalog.of('Email removed');
  static String get changeEmailPasswordRequired =>
      AppCatalog.of('Enter your current password.');
  static String get changeEmailWrongPassword => AppCatalog.of('Wrong password.');
  static String get changeEmailNotChanged => AppCatalog.of(
    'Email not changed. Check your password and try again.',
  );
  static String get changeEmailInvalid =>
      AppCatalog.of('Enter a valid email address.');
  static String get changeEmailTaken =>
      AppCatalog.of('That email is already used by another account.');
  static String get changeEmailRateLimited =>
      AppCatalog.of('Too many attempts. Wait a moment and try again.');
  static String get changeEmailUnavailable => AppCatalog.of(
    'Email not changed. The server is busy; try again in a moment.',
  );
  static String get changeEmailFailed => AppCatalog.of(
    'Email not changed. Check your connection and try again.',
  );
  static String get reauthTitle => AppCatalog.of("Confirm it's you");
  static String get reauthHint =>
      AppCatalog.of('Enter your password to continue.');
  static String get reauthPassword => AppCatalog.of('Your password');
  static String get reauthContinue => AppCatalog.of('Continue');
  static String get reauthChecking => AppCatalog.of('Checking…');
  static String get reauthEmptyPassword =>
      AppCatalog.of('Enter your password.');
  static String get reauthWrongPassword =>
      AppCatalog.of("That password isn't right.");
  static String get reauthUnavailable =>
      AppCatalog.of('The server is busy. Try again in a moment.');
  static String get reauthFailed => AppCatalog.of(
    'Could not check your password. Check your connection and try again.',
  );
  static String reauthRateLimited(int seconds) =>
      AppCatalog.of('Too many attempts. Try again in {seconds} s.')
          .replaceAll('{seconds}', '$seconds');
  static String get editProfileTitle => AppCatalog.of('Edit profile');
  static String get editProfileChangePhoto => AppCatalog.of('Change photo');
  static String get editProfileRemovePhoto => AppCatalog.of('Remove photo');
  static String get editProfileName => AppCatalog.of('Display name');
  static String get editProfileNameHint =>
      AppCatalog.of('Leave empty to use your username.');
  static String get editProfileSave => AppCatalog.of('Save');
  static String get editProfileSaving => AppCatalog.of('Saving…');
  static String get editProfileDone => AppCatalog.of('Profile updated');
  static String get editProfilePhotoUpdated => AppCatalog.of('Photo updated');
  static String get editProfilePhotoRemoved => AppCatalog.of('Photo removed');
  static String get editProfileNameInvalid => AppCatalog.of(
    'Use 1 to 64 characters, without control or invisible characters.',
  );
  static String get editProfilePhotoTooLarge =>
      AppCatalog.of('That photo is too large. Choose one under 2 MB.');
  static String get editProfilePhotoUnsupported =>
      AppCatalog.of('Only PNG and JPEG photos are supported.');
  static String get editProfilePhotoTooManyPixels => AppCatalog.of(
    'That photo has too many pixels. Choose a smaller image.',
  );
  static String get editProfileRateLimited =>
      AppCatalog.of('Too many attempts. Wait a moment and try again.');
  static String get editProfileUnavailable => AppCatalog.of(
    'Not saved. The server is busy; try again in a moment.',
  );
  static String get editProfileFailed =>
      AppCatalog.of('Not saved. Check your connection and try again.');
  /// La foto se guardó pero el nombre no: «Not saved» a secas mentiría.
  static String get editProfilePhotoSavedNameNot =>
      AppCatalog.of('Photo saved. Name not saved; try again.');
  static String get accountSessions => AppCatalog.of('Active sessions');
  static String get accountCurrent => AppCatalog.of('Current');
  static String get accountSignOutAll => AppCatalog.of('Sign out everywhere');
  static String get accountSessionRevoked =>
      AppCatalog.of('Session signed out');

  /// Cuando el servidor no confirma la revocación. Antes se anunciaba el
  /// éxito pasara lo que pasara, así que sin red la sesión desaparecía de la
  /// pantalla y seguía abierta de verdad.
  static String get accountSessionRevokeFailed => AppCatalog.of(
    "Couldn't sign out that device. Check your connection and try again.",
  );

  /// Al entrar no se pudo borrar de este aparato la credencial
  /// de otro usuario, que puede volver a entrar al reabrir la app.
  static String get accountSavedSignInNotRemoved => AppCatalog.of(
    "Couldn't remove your saved sign-in from this device. Melora may sign "
    'you back in the next time it opens.',
  );

  /// El usuario marcó "Remember this device" pero el almacén seguro del
  /// sistema no estaba disponible al guardar el refresh token. Se muestra
  /// en el toast global -- el mismo hueco que `accountSessionRevoked` --,
  /// nunca una pantalla nueva.
  static String get accountRememberDeviceUnavailable => AppCatalog.of(
    "This device couldn't be remembered: secure storage isn't available "
    "here. You'll need to sign in again next time.",
  );

  /// Título de una sesión que no se identificó.
  ///
  /// Sustituye al `Unknown device` que guarda el servidor, que se lee como «un
  /// aparato cuyo nombre no sabemos» -- inofensivo -- cuando lo que significa
  /// es que quien entró no era la app.
  static String get accountSessionUnidentified =>
      AppCatalog.of('Unidentified sign-in');

  /// Y por qué importa, en una línea, porque es la fila que hay que mirar.
  ///
  /// Dice «no se identificó» y **no** «no fue la app»: un cliente de Melora en
  /// una plataforma sin nombre mandaría lo mismo, y con lo que se guarda hoy no
  /// se pueden distinguir. Afirmar lo segundo sería mentir en un caso que
  /// todavía no existe.
  static String accountSessionUnidentifiedSub(Duration sinceLastSeen) =>
      AppCatalog.of(
        "Didn't say what it was · {when}",
      ).replaceAll('{when}', accountSessionWhen(sinceLastSeen));

  /// "Android · 4 min ago". Plataforma y actividad, nunca ciudad ni IP.
  static String accountSessionSub(String platform, Duration sinceLastSeen) =>
      '$platform · ${accountSessionWhen(sinceLastSeen)}';

  /// Cuánto hace, en palabras. Extraído de `accountSessionSub` porque la fila
  /// de la sesión sin identificar necesita el mismo texto con otro sujeto, y duplicar la escalera
  /// habría dejado dos formas de decir «ayer».
  static String accountSessionWhen(Duration sinceLastSeen) {
    if (sinceLastSeen.inMinutes < 1) {
      return AppCatalog.of('now');
    }
    if (sinceLastSeen.inHours < 1) {
      return AppCatalog.of(
        '{minutes} min ago',
      ).replaceAll('{minutes}', '${sinceLastSeen.inMinutes}');
    }
    if (sinceLastSeen.inDays < 1) {
      return AppCatalog.of(
        '{hours} h ago',
      ).replaceAll('{hours}', '${sinceLastSeen.inHours}');
    }
    if (sinceLastSeen.inDays == 1) {
      return AppCatalog.of('yesterday');
    }
    return AppCatalog.of(
      '{days} days ago',
    ).replaceAll('{days}', '${sinceLastSeen.inDays}');
  }

  static String get appearanceLead =>
      AppCatalog.of('Theme, motion and language.');
  static String get appearanceTheme => AppCatalog.of('Theme');
  static String get appearanceThemeDark => AppCatalog.of('Dark');
  static String get appearanceThemeLight => AppCatalog.of('Light');
  static String get appearanceThemeSystem => AppCatalog.of('Auto');
  static String get appearanceReducedMotion => AppCatalog.of('Reduced motion');
  static String get appearanceReducedMotionSub => AppCatalog.of(
    'Tones down movement in the app: spinners, fades and sliding panels '
    'become still or appear instantly.',
  );
  static String get notificationsLead =>
      AppCatalog.of('Downloads and server alerts.');
  static String get notificationsDownloadFinished =>
      AppCatalog.of('Download finished');
  static String get notificationsDownloadFinishedSub =>
      AppCatalog.of('When the server finishes a track');
  static String get notificationsServerProblems =>
      AppCatalog.of('Server problems');
  static String get notificationsServerProblemsSub =>
      AppCatalog.of('Server offline or disk full');
  static String get privacyLead =>
      AppCatalog.of('What Melora keeps about your listening on this server.');
  static String get privacyPrivateSession => AppCatalog.of('Private session');
  static String get privacyPrivateSessionOffSub =>
      AppCatalog.of('Hide what you play on this device for 6 hours');
  static String privacyPrivateSessionOnSub(String time) =>
      AppCatalog.of('Ends at {time}').replaceAll('{time}', time);
  static String get privacyUseHistory =>
      AppCatalog.of('Use my history for recommendations');
  static String get privacyUseHistorySaveFailed =>
      AppCatalog.of("Couldn't save that setting. It was put back.");
  static String get privacyUseHistoryLoadFailed =>
      AppCatalog.of("Couldn't load this setting from the server.");
  static String get privacyUseHistoryOutcomeUnknown => AppCatalog.of(
    "Couldn't confirm that setting was saved. Check it again later.",
  );
  static String get privacyUseHistoryLoading => AppCatalog.of('Loading…');
  static String get privacyUseHistoryRetry => AppCatalog.of('Try again');
  static String privacyUseHistoryAnnouncement({required bool isOn}) =>
      '$privacyUseHistory, ${isOn ? AppCatalog.of('on') : AppCatalog.of('off')}';
  // Frase completa por estado: «activada» concuerda con «sesión» (femenino).
  static String privacyPrivateSessionAnnouncement({required bool isOn}) =>
      isOn
      ? AppCatalog.of('Private session, on')
      : AppCatalog.of('Private session, off');
  static String get accountSignOutAllSub =>
      AppCatalog.of('Ends your session on every device');
  static String get privacyAdminNotice => AppCatalog.of(
    'Server administrators can see who requested each download.',
  );
  static String get helpLead =>
      AppCatalog.of('Version, guides and diagnostics.');
  static String get helpServerVersion => AppCatalog.of('Server version');
  static String get helpLicenses => AppCatalog.of('Open source licenses');

  // ---------------------------------------------------------------------
  // 23. Settings.
  // ---------------------------------------------------------------------

  static String get settingsPlayback => AppCatalog.of('Playback');
  static String get settingsStreamingQuality =>
      AppCatalog.of('Streaming quality');
  static String get settingsStreamingQualityAuto => AppCatalog.of('Automatic');
  static String get settingsGaplessPlayback =>
      AppCatalog.of('Gapless playback');
  static String get settingsSectionPlaceholderBody => AppCatalog.of(
    'This section will be completed alongside the feature it configures.',
  );
  static String get devicesCurrentDevice => AppCatalog.of('This device');

  // Panel de demostración. Es andamiaje y se retira con el backend real.
  static String get demoRoleTitle => AppCatalog.of('Force effective role');
  static String get demoHomeTitle => AppCatalog.of('Force Home state');
  static String get demoSearchTitle => AppCatalog.of('Force Search state');
  static String get demoLibraryTitle => AppCatalog.of('Force Library state');
  static String get demoActive => AppCatalog.of('Active');
  static String get demoReset => AppCatalog.of('Reset all demo states');
  static String get settingsDownloads => AppCatalog.of('Downloads');
  static String get settingsGeneral => AppCatalog.of('General');
  // Primeras cadenas resueltas contra el idioma activo. El resto
  // del catálogo sigue siendo `const` hasta la pieza de traducciones.
  static String get settingsLanguage => AppCatalog.of('Language');
  static String get settingsLanguageEnglish => AppCatalog.of('English');
  static const String settingsLanguageSpanish = 'Español';
  /// No avisa de traducción incompleta a propósito: todo el texto propio está
  /// traducido; de los mensajes del servidor que llegan en inglés tampoco se
  /// avisa en la app.
  static String get settingsLanguageHint =>
      AppCatalog.of('Auto follows your device language.');
  static String get settingsDemoStates => AppCatalog.of('Demo states');
  static String get settingsDemoStatesHint => AppCatalog.of(
    'Development tool: forces states that have no real backend yet. '
    'Removed once real data is available',
  );
  static String get settingsSignOut => AppCatalog.of('Sign out');

  // Aviso previo a borrar las escuchas sin enviar.
  static String get unsentListensSignOutTitle => AppCatalog.of('Sign out?');
  static String get unsentListensSignOutEverywhereTitle =>
      AppCatalog.of('Sign out everywhere?');
  static String get unsentListensChangeServerTitle =>
      AppCatalog.of('Change server?');
  static String get unsentListensSignOutAnyway =>
      AppCatalog.of('Sign out anyway');
  static String get unsentListensChangeServerAnyway =>
      AppCatalog.of('Change server anyway');
  static String unsentListensBody(int count) => count == 1
      ? AppCatalog.of('1 listen not sent yet will be deleted.')
      : AppCatalog.of(
          '{count} listens not sent yet will be deleted.',
        ).replaceAll('{count}', '$count');

  // ---------------------------------------------------------------------
  // 24. Linked accounts → Last.fm.
  // ---------------------------------------------------------------------

  static const String lastFmTitle = 'Last.fm';

  // Estados de la tarjeta.
  static String get lastFmConnectTitle =>
      AppCatalog.of('Connect your Last.fm');
  static String get lastFmConnectSub => AppCatalog.of(
    'Scrobble what you play and get personalised mixes and recommendations.',
  );
  static String get lastFmNotConfiguredTitle =>
      AppCatalog.of("Last.fm isn't set up on this server");
  static String get lastFmNotConfiguredUserSub =>
      AppCatalog.of('Ask your server admin to add a Last.fm API key.');
  static String lastFmNotConfiguredAdminSub(String settings) => AppCatalog.of(
    'Set {settings} on the server, then restart it.',
  ).replaceAll('{settings}', settings);
  static String get lastFmWaitingTitle =>
      AppCatalog.of('Waiting for you to authorize Melora on Last.fm…');
  static String get lastFmWaitingSub => AppCatalog.of(
    "Authorize Melora in your browser, then come back and tap I've "
    'authorized.',
  );
  static String lastFmExpiresAt(String time) =>
      AppCatalog.of('Expires at {time}').replaceAll('{time}', time);
  static String lastFmConnectedAs(String username) =>
      AppCatalog.of('Connected as {username}').replaceAll('{username}', username);
  static String get lastFmConnectedSub =>
      AppCatalog.of('Melora sends every play to your profile.');
  static String get lastFmAuthErrorTitle =>
      AppCatalog.of('Last.fm access was revoked or expired');
  static String get lastFmAuthErrorSub => AppCatalog.of(
    'Reconnect to keep using your Last.fm account with Melora.',
  );
  static String get lastFmLoadingTitle =>
      AppCatalog.of('Loading your Last.fm status…');
  static String get lastFmUnknownTitle =>
      AppCatalog.of("Couldn't load your Last.fm status");
  static String get lastFmUnknownSub =>
      AppCatalog.of('Check your connection and try again.');

  // Botones, con su forma «en curso».
  static String get lastFmConnect => AppCatalog.of('Connect');
  static String get lastFmConnecting => AppCatalog.of('Connecting…');
  static String get lastFmIAuthorized => AppCatalog.of("I've authorized");
  static String get lastFmChecking => AppCatalog.of('Checking…');
  static String get lastFmOpenAgain => AppCatalog.of('Open again');
  static String get lastFmOpening => AppCatalog.of('Opening…');
  static String get lastFmCancelLink => AppCatalog.of('Cancel');
  static String get lastFmCancelling => AppCatalog.of('Cancelling…');
  static String get lastFmReconnect => AppCatalog.of('Reconnect');
  static String get lastFmDisconnect => AppCatalog.of('Disconnect');
  static String get lastFmDisconnecting => AppCatalog.of('Disconnecting…');
  static String get lastFmDismiss => AppCatalog.of('OK');
  static String get lastFmTryAgain => AppCatalog.of('Try again');
  static String get lastFmLoading => AppCatalog.of('Loading…');

  // Avisos persistentes en la tarjeta.
  static String get lastFmNotAuthorizedYet => AppCatalog.of(
    'Not authorized yet on Last.fm. Finish authorizing Melora there, then '
    "tap I've authorized again.",
  );
  static String get lastFmFailureExpired =>
      AppCatalog.of('The link expired. Try again.');
  static String get lastFmFailureAlreadyLinked => AppCatalog.of(
    'That Last.fm account is already linked to another user on this server.',
  );
  static String get lastFmFailureRejected =>
      AppCatalog.of("Last.fm didn't authorize Melora.");
  static String get lastFmFailureProvider =>
      AppCatalog.of("Last.fm couldn't be reached.");
  static String get lastFmFailureUnknown =>
      AppCatalog.of("Last.fm couldn't link your account. Try again.");
  static String get lastFmUrlRejected => AppCatalog.of(
    "Melora didn't open that link because it isn't a Last.fm address.",
  );
  static String get lastFmNotOpened => AppCatalog.of(
    "Couldn't open your browser. Copy the link and open it yourself.",
  );
  static String get lastFmCopyLink => AppCatalog.of('Copy link');
  static String get lastFmLinkCopied => AppCatalog.of('Link copied');
  static String get lastFmDisconnectedNotice => AppCatalog.of(
    'Last.fm disconnected. To revoke Melora on Last.fm too, manage your '
    'apps there.',
  );
  static String get lastFmManageApps =>
      AppCatalog.of('Manage apps on Last.fm');

  // Errores de las acciones, por código del servidor.
  static String get lastFmErrorNotConfigured =>
      AppCatalog.of("Last.fm isn't set up on this server.");
  static String get lastFmErrorAlreadyLinked =>
      AppCatalog.of('A Last.fm account is already linked.');
  static String get lastFmErrorNoPending => AppCatalog.of(
    'That authorization is no longer pending. Try connecting again.',
  );
  static String get lastFmErrorUnavailable =>
      AppCatalog.of("Last.fm couldn't be reached. Try again in a moment.");
  static String get lastFmErrorInstanceRejected =>
      AppCatalog.of("Last.fm rejected this server's API key.");
  static String get lastFmErrorRateLimited =>
      AppCatalog.of('Too many attempts. Wait a moment and try again.');
  static String get lastFmErrorNetwork =>
      AppCatalog.of("Couldn't reach the server. Check your connection.");
  static String get lastFmErrorUnexpected =>
      AppCatalog.of('Something went wrong. Try again.');

  // Desvincular.
  static String get lastFmDisconnectConfirmTitle =>
      AppCatalog.of('Disconnect Last.fm from Melora?');
  static String get lastFmDisconnectConfirmBody => AppCatalog.of(
    "Melora will delete its copy of your Last.fm access. To revoke Melora's "
    'access on Last.fm too, manage your apps there.',
  );

  /// El texto base y, sólo con escuchas sin confirmar, una frase
  /// más. `null` es «no sé cuántas» (lectura caída y sin valor previo): se
  /// avisa en genérico, porque callar sería prometer que no se pierde nada.
  /// Habla sólo de escuchas, nunca de loves.
  static String lastFmDisconnectConfirmBodyFor(int? undelivered) {
    if (undelivered == 0) {
      return lastFmDisconnectConfirmBody;
    }
    final String discarded = switch (undelivered) {
      null => AppCatalog.of(
        'Any scrobbles not yet confirmed by Last.fm will be discarded.',
      ),
      1 => AppCatalog.of(
        '1 scrobble not yet confirmed by Last.fm will be discarded.',
      ),
      _ => AppCatalog.of(
        '{count} scrobbles not yet confirmed by Last.fm will be discarded.',
      ).replaceAll('{count}', '$undelivered'),
    };
    return '$lastFmDisconnectConfirmBody $discarded';
  }

  // Ventajas de vincular la cuenta.
  static String get lastFmPerkScrobbling =>
      AppCatalog.of('Automatic scrobbling');
  static String get lastFmPerkRecommendations =>
      AppCatalog.of('Recommendations on Home');
  static String get lastFmPerkLovedTracks =>
      AppCatalog.of('Your loved tracks in sync');
  static String get lastFmComingSoon => AppCatalog.of('Coming soon');
  // Sólo para lectores de pantalla: el estado de una ventaja no se dice con el
  // color únicamente.
  static String get lastFmPerkOn => AppCatalog.of('on');
  static String get lastFmPerkOff => AppCatalog.of('off');

  static String get lastFmPoweredBy => AppCatalog.of('Powered by Last.fm');

  // Fila «Your loved tracks in sync». Textos propios, revisables.
  static String get lastFmLovedImportingUnknownTotal =>
      AppCatalog.of('Importing your loved tracks');
  static String get lastFmLovedSyncing => AppCatalog.of('Syncing…');
  static String get lastFmLovedPaused => AppCatalog.of('Paused');
  static String get lastFmLovedPausedUnreachable =>
      AppCatalog.of("Paused · Last.fm isn't responding");
  static String get lastFmLovedPausedIncomplete => AppCatalog.of(
    'Paused · Last.fm sent an incomplete list, retrying',
  );
  static String get lastFmLovedPausedProRequired =>
      AppCatalog.of('Paused · Last.fm requires Pro on this server');

  /// Aviso de la tarjeta: es un problema de la clave del servidor, no de la
  /// cuenta del usuario, así que no pide volver a vincular.
  static String get lastFmProRequiredNotice => AppCatalog.of(
    "Last.fm recommendations and loved sync are paused for this server: its Last.fm key needs Last.fm Pro. Your scrobbles still arrive, and your likes will be sent when it's back.",
  );
  static String lastFmLovedImporting(int done, int total) =>
      AppCatalog.fill(
        AppCatalog.of('Importing your loved tracks · {done} of {total}'),
        {'done': '$done', 'total': '$total'},
      );
  static String lastFmLovedUpToDate(int total) => total == 1
      ? AppCatalog.of('Up to date · 1 loved track')
      : AppCatalog.of(
          'Up to date · {total} loved tracks',
        ).replaceAll('{total}', '$total');
  static String lastFmLovedNeedPick(int count) => count == 1
      ? AppCatalog.of('1 needs your pick')
      : AppCatalog.of('{count} need your pick').replaceAll('{count}', '$count');
  static String lastFmLovedNotAdded(int count) => count == 1
      ? AppCatalog.of("1 couldn't be added")
      : AppCatalog.of(
          "{count} couldn't be added",
        ).replaceAll('{count}', '$count');
  static String get lastFmLovedSyncNow => AppCatalog.of('Sync now');
  static String get lastFmLovedSyncFailed =>
      AppCatalog.of("Couldn't start the sync. Try again.");
  static String lastFmLovedSyncAvailableIn(int minutes) => AppCatalog.of(
    'Available in {minutes} min',
  ).replaceAll('{minutes}', '$minutes');

  // Línea de estado de scrobbling y reintento.
  static String lastFmUnconfirmed(int count) => count == 1
      ? AppCatalog.of('1 scrobble unconfirmed')
      : AppCatalog.of(
          '{count} scrobbles unconfirmed',
        ).replaceAll('{count}', '$count');
  static String lastFmDiscarded(int count) => count == 1
      ? AppCatalog.of('1 discarded')
      : AppCatalog.of('{count} discarded').replaceAll('{count}', '$count');
  static String lastFmDiscardedLabel(int count) => count == 1
      ? AppCatalog.of('1 scrobble discarded')
      : AppCatalog.of(
          '{count} scrobbles discarded',
        ).replaceAll('{count}', '$count');
  static String get lastFmRetry => AppCatalog.of('Retry');
  static String get lastFmRetrying => AppCatalog.of('Retrying…');
  static String lastFmRetryTitle(int count) => count == 1
      ? AppCatalog.of('Retry 1 scrobble?')
      : AppCatalog.of(
          'Retry {count} scrobbles?',
        ).replaceAll('{count}', '$count');
  static String get lastFmRetryBody => AppCatalog.of(
    'They may already be on Last.fm. Retrying could duplicate them, and '
    "Melora can't remove duplicates.",
  );
  static String get lastFmRetryAnyway => AppCatalog.of('Retry anyway');
  static String get lastFmRecentTitle => AppCatalog.of('Recently scrobbled');
  static String get lastFmRetryFailed =>
      AppCatalog.of("Couldn't retry. Try again.");
  static String get lastFmStatusReadFailed =>
      AppCatalog.of("Couldn't load scrobbling status");
  static String lastFmRetryQueued(int count) => count == 1
      ? AppCatalog.of('1 scrobble queued to retry')
      : AppCatalog.of(
          '{count} scrobbles queued to retry',
        ).replaceAll('{count}', '$count');

  // ---------------------------------------------------------------------
  // 25. Spotify import.
  // ---------------------------------------------------------------------

  static String get spotifyImportTitle => AppCatalog.of('Import from Spotify');
  static String get spotifyImportUrlLabel => AppCatalog.of('Spotify link');
  // Ejemplo de URL: no es texto traducible.
  static const String spotifyImportUrlHint = 'open.spotify.com/playlist/…';
  static String get spotifyImportUrlInvalid =>
      AppCatalog.of('That does not look like a Spotify link');
  static String get spotifyImportLead => AppCatalog.of(
    'Melora copies the playlist into your library and fetches any songs '
    'that are not on your server yet. It is a one-off copy, not a sync.',
  );
  static String get spotifyImportDownloadMissing =>
      AppCatalog.of('Download missing songs');
  static String get spotifyImportDownloadForbidden => AppCatalog.of(
    'Your account cannot download songs. The playlist will still be '
    'imported.',
  );
  static String get spotifyImportFetch => AppCatalog.of('Look up playlist');
  static String get spotifyImportConfirm => AppCatalog.of('Import playlist');
  static String get spotifyImportStarting => AppCatalog.of('Starting…');
  static String get spotifyImportTryAgain => AppCatalog.of('Try again');
  static String get spotifyImportReading =>
      AppCatalog.of('Reading from Spotify…');
  static String spotifyImportFindingSongs(int done, int total) =>
      AppCatalog.fill(AppCatalog.of('Finding songs · {done} of {total}'), {
        'done': '$done',
        'total': '$total',
      });
  static String get spotifyImportContinueInBackground =>
      AppCatalog.of('Continue in background');
  static String get spotifyImportBackgroundHint =>
      AppCatalog.of('The import keeps running on your server if you leave.');
  static String get spotifyImportOpenPlaylist =>
      AppCatalog.of('Open playlist');
  static String spotifyImportReviewPicks(int count) => count == 1
      ? AppCatalog.of('Review 1 pick')
      : AppCatalog.of('Review {count} picks').replaceAll('{count}', '$count');
  static String get spotifyImportDone => AppCatalog.of('Import finished');
  static String get spotifyImportConnectionLost => AppCatalog.of(
    'Lost contact with your server. The import keeps running there.',
  );
  static String get spotifyImportCheckAgain => AppCatalog.of('Check again');
  static String get spotifyImportByOwner => AppCatalog.of('by');

  // Avisos de la vista previa.
  static String get spotifyImportMixTitle => AppCatalog.of('Personalized mix');
  static String get spotifyImportMixMessage => AppCatalog.of(
    'Spotify makes this mix for each listener. You\'ll get the generic '
    'version, not yours.',
  );
  static String get spotifyImportTruncatedTitle =>
      AppCatalog.of('Name or description cut');
  static String get spotifyImportTruncatedMessage => AppCatalog.of(
    'Long names and descriptions are shortened when imported.',
  );
  static String get spotifyImportSkippedTitle =>
      AppCatalog.of('Some items are skipped');
  static String get spotifyImportSkippedMessage =>
      AppCatalog.of('Local files and podcast episodes aren\'t imported.');

  /// Una frase entera por caso: el español concuerda el verbo con lo que se
  /// omite, así que no se pegan trozos.
  static String spotifyImportSkippedCounts(int local, int episodes) {
    final String localCount = '$local';
    final String episodeCount = '$episodes';
    if (local > 0 && episodes > 0) {
      if (local == 1) {
        return episodes == 1
            ? AppCatalog.of(
                'At least 1 local file and 1 episode will be left out.',
              )
            : AppCatalog.of(
                'At least 1 local file and {episodes} episodes will be left out.',
              ).replaceAll('{episodes}', episodeCount);
      }
      return episodes == 1
          ? AppCatalog.of(
              'At least {local} local files and 1 episode will be left out.',
            ).replaceAll('{local}', localCount)
          : AppCatalog.fill(
              AppCatalog.of(
                'At least {local} local files and {episodes} episodes will be left out.',
              ),
              {'local': localCount, 'episodes': episodeCount},
            );
    }
    if (local > 0) {
      return local == 1
          ? AppCatalog.of('At least 1 local file will be left out.')
          : AppCatalog.of(
              'At least {local} local files will be left out.',
            ).replaceAll('{local}', localCount);
    }
    // La pantalla sólo lo muestra si se omite algo, así que aquí hay episodios.
    return episodes == 1
        ? AppCatalog.of('At least 1 episode will be left out.')
        : AppCatalog.of(
            'At least {episodes} episodes will be left out.',
          ).replaceAll('{episodes}', episodeCount);
  }

  static String get spotifyImportAlreadyTitle =>
      AppCatalog.of('You already imported this');
  static String get spotifyImportAlreadyMessage =>
      AppCatalog.of('Pick what to do when you import.');
  static String get spotifyImportAlreadySheetTitle =>
      AppCatalog.of('Already imported');
  static String get spotifyImportAlreadySheetSubtitle =>
      AppCatalog.of('This Spotify playlist is already in your library.');
  static String get spotifyImportOpenIt => AppCatalog.of('Open it');
  static String get spotifyImportAnotherCopy =>
      AppCatalog.of('Import another copy');

  // Enlace de canción.
  static String get spotifyImportFindingTrack =>
      AppCatalog.of('Looking for the song…');
  static String get spotifyImportTrackFoundTitle => AppCatalog.of('Found it');
  static String get spotifyImportTrackFoundMessage => AppCatalog.of(
    'Nothing was downloaded. Use the song\'s actions below when you want to.',
  );
  static String get spotifyImportPickTrackTitle =>
      AppCatalog.of('Which version is it?');
  static String get spotifyImportPickTrackMessage => AppCatalog.of(
    'We found more than one match. Choose the right version to open the '
    'song.',
  );
  static String get spotifyImportChooseVersion =>
      AppCatalog.of('Choose a version');
  static String get spotifyImportTrackNotFound =>
      AppCatalog.of('We couldn\'t find that song on YouTube Music.');

  // Enlace de álbum.
  static String get spotifyImportFindingAlbum =>
      AppCatalog.of('Looking for the album…');
  static String get spotifyImportAlbumSaved =>
      AppCatalog.of('Saved to your library');
  static String get spotifyImportChooseAlbumTitle =>
      AppCatalog.of('Which album is it?');
  static String get spotifyImportChooseAlbumMessage => AppCatalog.of(
    'We couldn\'t tell for sure. Pick the right one to save it to your '
    'library.',
  );
  static String get spotifyImportSavingAlbum => AppCatalog.of('Saving…');
  static String get spotifyImportAlbumNotFound =>
      AppCatalog.of('We couldn\'t find that album on YouTube Music.');
  static String get spotifyImportProviderRateLimited => AppCatalog.of(
    'YouTube Music is busy right now. Try again in a moment.',
  );
  static String get spotifyImportProviderUnavailable => AppCatalog.of(
    'YouTube Music isn\'t answering. Try again in a moment.',
  );

  // Resumen.
  // Rótulos bajo un recuento: contexto 'count' (plural en español).
  static String get spotifyImportFound =>
      AppCatalog.of('Found', context: 'count');
  static String get spotifyImportDownloaded =>
      AppCatalog.of('Downloaded', context: 'count');
  static String get spotifyImportAlreadyPresent =>
      AppCatalog.of('Already on your server', context: 'count');
  static String get spotifyImportPending =>
      AppCatalog.of('Pending', context: 'count');
  static String get spotifyImportNeedsPick =>
      AppCatalog.of('Needs your pick', context: 'count');
  static String get spotifyImportNotFound =>
      AppCatalog.of('Not found', context: 'count');
  static String get spotifyImportFailed =>
      AppCatalog.of('Failed', context: 'count');

  // Errores.
  static String get spotifyImportErrorTitle => AppCatalog.of('Import failed');
  static String get spotifyImportNotFoundMessage =>
      AppCatalog.of('We couldn\'t find that playlist, or it isn\'t public.');
  static String get spotifyImportUnavailable =>
      AppCatalog.of('Importing from Spotify is temporarily unavailable.');
  static String get spotifyImportIncomplete => AppCatalog.of(
    'Spotify stopped answering halfway. Nothing was imported — try again.',
  );
  static String get spotifyImportRateLimited => AppCatalog.of(
    'Spotify is limiting requests. Try again in a few minutes.',
  );
  static String get spotifyImportUpstreamTimeout =>
      AppCatalog.of('Spotify isn\'t responding. Try again.');
  static String get spotifyImportTooLarge =>
      AppCatalog.of('This playlist has more than 10,000 songs.');
  static String get spotifyImportInterrupted =>
      AppCatalog.of('The import was interrupted. Try again.');
  static String get spotifyImportTooManyRequests =>
      AppCatalog.of('Too many requests. Wait a moment and try again.');
  static String get spotifyImportTooManyActive => AppCatalog.of(
    'You already have imports running. Wait for one to finish.',
  );
  static String get spotifyImportDailyLimit =>
      AppCatalog.of('Daily limit reached. Try again tomorrow.');
  static String get spotifyImportForbidden => AppCatalog.of(
    'Your account cannot download songs. Turn off the download option '
    'and try again.',
  );
  static String get spotifyImportPlaylistLimit =>
      AppCatalog.of('You have reached the maximum number of playlists.');
  static String get spotifyImportNetwork => AppCatalog.of(
    'Couldn\'t reach your Melora server. Check the connection and try again.',
  );
  static String get spotifyImportUnexpected =>
      AppCatalog.of('Something went wrong. Try again.');

  // ---------------------------------------------------------------------
  // 26. Administración.
  // ---------------------------------------------------------------------

  static String get adminUsers => AppCatalog.of('Users');
  static String get adminUsersInvite => AppCatalog.of('Invite user');
  static String get adminUsersDisable => AppCatalog.of('Disable');
  static String get adminUsersRemove => AppCatalog.of('Remove');
  static String get adminUsersChangeRole => AppCatalog.of('Change role');
  static String get adminUsersTransferOwner =>
      AppCatalog.of('Transfer ownership');
  static String get adminInvitations => AppCatalog.of('Invitations');
  static String get adminDownloadQueueGlobal =>
      AppCatalog.of('Download queue');
  static String get adminRequestedBy => AppCatalog.of('Requested by');
  static String get adminStorage => AppCatalog.of('Storage');
  static String get adminProviders => AppCatalog.of('Sources');
  static String get adminIndexHint => AppCatalog.of(
    'Pick a section from Profile to manage this instance.',
  );
  static String get adminBadge => AppCatalog.of('Admin');
  static String roleLabel(Role role) => switch (role) {
    Role.owner => AppCatalog.of('Owner'),
    Role.admin => AppCatalog.of('Admin'),
    Role.listener => AppCatalog.of('Listener'),
  };
  static String get adminUsersTitle => AppCatalog.of('Users and access');
  static String get adminUsersLead =>
      AppCatalog.of('Accounts that can sign in to your server.');
  /// Subtítulo de la fila «Users and access» del perfil. Sin la parte de
  /// invitaciones, que las trae del servidor.
  static String adminUsersSub(int accounts) => accounts == 1
      ? AppCatalog.of('1 account')
      : AppCatalog.of('{count} accounts').replaceAll('{count}', '$accounts');
  static String get adminUsersSubUnknown =>
      AppCatalog.of('Accounts and roles');
  static String get adminUsersLoading => AppCatalog.of('Loading accounts…');
  static String get adminUsersUnavailable =>
      AppCatalog.of('The server is busy right now. Try again in a moment.');
  static String get adminUsersLoadFailed =>
      AppCatalog.of('Could not load the accounts.');
  static String get adminUsersForbidden =>
      AppCatalog.of('You no longer have access to the accounts.');
  static String get adminUsersRetry => AppCatalog.of('Try again');
  static String get adminUsersYou => AppCatalog.of('(you)');
  static String get adminUsersNeverSignedIn =>
      AppCatalog.of('never signed in');
  static String get adminUsersColumnUser => AppCatalog.of('User');
  static String get adminUsersColumnRole => AppCatalog.of('Role');
  static String get adminUsersColumnLastSeen => AppCatalog.of('Last seen');

  // Registro de auditoría.
  static String get auditTitle => AppCatalog.of('Audit log');
  static String get auditSub => AppCatalog.of('Who did what, and when');
  static String get auditLead =>
      AppCatalog.of('Who did what, and when. Read-only.');
  static String get auditFilterAll => AppCatalog.of('All');
  static String get auditFilterInvites => AppCatalog.of('Invites');
  static String get auditFilterAccounts => AppCatalog.of('Accounts');
  static String get auditFilterSignIns => AppCatalog.of('Sign-ins');
  static String get auditFilterLastSevenDays => AppCatalog.of('Last 7 days');
  static String get auditLoading => AppCatalog.of('Loading the audit log…');
  static String get auditEmpty => AppCatalog.of('No events to show.');
  static String get auditLoadFailed =>
      AppCatalog.of('Could not load the audit log.');
  static String get auditUnavailable =>
      AppCatalog.of('The server is busy right now. Try again in a moment.');
  static String get auditForbidden =>
      AppCatalog.of('You no longer have access to the audit log.');
  static String get auditRetry => AppCatalog.of('Try again');
  static String get auditLoadMore => AppCatalog.of('Load more');
  static String get auditLoadingMore => AppCatalog.of('Loading more…');
  static String get auditLoadMoreFailed =>
      AppCatalog.of('Could not load more events.');
  static String get auditColumnWhen => AppCatalog.of('When');
  static String get auditColumnEvent => AppCatalog.of('Event');
  static String get auditColumnActor => AppCatalog.of('Actor');
  static String get auditColumnTarget => AppCatalog.of('Target');
  static String get auditUnknownPerson => AppCatalog.of('Unknown user');
  static String get auditSystem => AppCatalog.of('The system');
  static String auditPseudonymized(String pseudonym) => AppCatalog.of(
    '{pseudonym} (pseudonymized)',
  ).replaceAll('{pseudonym}', pseudonym);
  static List<String> get auditMonths => <String>[
    AppCatalog.of('Jan'),
    AppCatalog.of('Feb'),
    AppCatalog.of('Mar'),
    AppCatalog.of('Apr'),
    AppCatalog.of('May'),
    AppCatalog.of('Jun'),
    AppCatalog.of('Jul'),
    AppCatalog.of('Aug'),
    AppCatalog.of('Sep'),
    AppCatalog.of('Oct'),
    AppCatalog.of('Nov'),
    AppCatalog.of('Dec'),
  ];
  static String auditDisabled(String actor, String target) =>
      AppCatalog.fill(AppCatalog.of('{actor} disabled account {target}'), {
        'actor': actor,
        'target': target,
      });
  static String auditEnabled(String actor, String target) =>
      AppCatalog.fill(AppCatalog.of('{actor} enabled account {target}'), {
        'actor': actor,
        'target': target,
      });
  static String auditRoleChanged(
    String actor,
    String target,
    String? before,
    String? after,
  ) => before != null && after != null
      ? AppCatalog.fill(
          AppCatalog.of(
            '{actor} changed the role of {target} from {before} to {after}',
          ),
          {
            'actor': actor,
            'target': target,
            'before': before,
            'after': after,
          },
        )
      : AppCatalog.fill(AppCatalog.of('{actor} changed the role of {target}'), {
          'actor': actor,
          'target': target,
        });
  static String auditPermissionsChanged(
    String actor,
    String target,
    int? revoked,
    int? restored,
  ) => revoked != null && restored != null
      ? AppCatalog.fill(
          AppCatalog.of(
            '{actor} changed the permissions of {target} '
            '({revoked} removed, {restored} restored)',
          ),
          {
            'actor': actor,
            'target': target,
            'revoked': '$revoked',
            'restored': '$restored',
          },
        )
      : AppCatalog.fill(
          AppCatalog.of('{actor} changed the permissions of {target}'),
          {'actor': actor, 'target': target},
        );
  // `what` es uno de los `auditOwn…` de abajo: códigos internos, no texto
  // mostrado. Cada frase completa lleva su propia clave porque en español el
  // posesivo y el sustantivo no se pueden pegar trozo a trozo.
  static String auditChangedOwn(String actor, String what) =>
      switch (what) {
        auditOwnEmail => AppCatalog.of('{actor} changed their email'),
        auditOwnPassword => AppCatalog.of('{actor} changed their password'),
        auditOwnDisplayName => AppCatalog.of(
          '{actor} changed their display name',
        ),
        auditOwnAvatar => AppCatalog.of('{actor} changed their profile photo'),
        _ => AppCatalog.of('{actor} changed their profile'),
      }.replaceAll('{actor}', actor);
  static const String auditOwnEmail = 'email';
  static const String auditOwnPassword = 'password';
  static const String auditOwnDisplayName = 'display name';
  static const String auditOwnAvatar = 'profile photo';
  static const String auditOwnProfile = 'profile';
  static String auditCreated(String actor, String? target) => target == null
      ? AppCatalog.of('{actor} created an account').replaceAll('{actor}', actor)
      : AppCatalog.fill(AppCatalog.of('{actor} created account {target}'), {
          'actor': actor,
          'target': target,
        });
  static String auditDeleted(String actor, String? target) => target == null
      ? AppCatalog.of('{actor} deleted an account').replaceAll('{actor}', actor)
      : AppCatalog.fill(AppCatalog.of('{actor} deleted account {target}'), {
          'actor': actor,
          'target': target,
        });
  static String auditSessionsRevoked(String actor, int? count) =>
      AppCatalog.fill(switch (count) {
        null => AppCatalog.of('{actor} had a session revoked'),
        1 => AppCatalog.of('{actor} signed out 1 session'),
        _ => AppCatalog.of('{actor} signed out {count} sessions'),
      }, {'actor': actor, 'count': '$count'});
  // Invitaciones. `listener` se muestra como «User», como en la maqueta;
  // sin rol conocido no se inventa uno. Una clave por frase completa
  // (rol × caso): el sustantivo inglés lleva «a»/«an» y el español no se arma
  // pegando trozos.
  static String auditInviteCreated(String actor, Object? role) =>
      (switch (role) {
        'listener' => AppCatalog.of('{actor} created a User invite'),
        'admin' => AppCatalog.of('{actor} created an Admin invite'),
        _ => AppCatalog.of('{actor} created an invite'),
      }).replaceAll('{actor}', actor);
  static String auditInviteRevoked(String actor, Object? role, Object? cause) =>
      (switch (cause) {
        'issuer_lost_authority' => switch (role) {
          'listener' => AppCatalog.of(
            '{actor} revoked a User invite when its creator lost access',
          ),
          'admin' => AppCatalog.of(
            '{actor} revoked an Admin invite when its creator lost access',
          ),
          _ => AppCatalog.of(
            '{actor} revoked an invite when its creator lost access',
          ),
        },
        'failed_attempts' => switch (role) {
          'listener' => AppCatalog.of(
            'A User invite was revoked after too many failed attempts',
          ),
          'admin' => AppCatalog.of(
            'An Admin invite was revoked after too many failed attempts',
          ),
          _ => AppCatalog.of(
            'An invite was revoked after too many failed attempts',
          ),
        },
        _ => switch (role) {
          'listener' => AppCatalog.of('{actor} revoked a User invite'),
          'admin' => AppCatalog.of('{actor} revoked an Admin invite'),
          _ => AppCatalog.of('{actor} revoked an invite'),
        },
      }).replaceAll('{actor}', actor);
  static String auditInviteRedeemed(String actor) =>
      AppCatalog.of('{actor} accepted an invite').replaceAll('{actor}', actor);
  // `action` es el código de la acción tal como lo manda el servidor.
  static String auditGeneric(String actor, String action) =>
      '$actor · $action';
  static String auditSubtitle(String when, String actor, String? target) =>
      target == null
      ? AppCatalog.fill(AppCatalog.of('{when} · actor {actor}'), {
          'when': when,
          'actor': actor,
        })
      : AppCatalog.fill(
          AppCatalog.of('{when} · actor {actor} · target {target}'),
          {'when': when, 'actor': actor, 'target': target},
        );

  // Detalle de cuenta.
  static String get adminUserRole => AppCatalog.of('Role');
  static String get adminUserAccountActive => AppCatalog.of('Account active');
  static String get adminUserAccountActiveSub =>
      AppCatalog.of('Disabled accounts cannot sign in');
  static String get adminUserPermissions => AppCatalog.of('Permissions');
  static String get adminUserResetPassword => AppCatalog.of('Reset password');
  static String get adminUserResetPasswordSub =>
      AppCatalog.of('Creates a one-time link');
  // Texto de la maqueta con «they'll» en lugar de «he'll»: el nombre
  // visible no dice el género.
  static String resetLinkNote(String name) => AppCatalog.of(
    "When {name} uses this link, they'll be signed out of every device. "
    'This link is shown only once.',
  ).replaceAll('{name}', name);
  static String resetLinkLead(String name, Duration validFor) {
    final int hours = (validFor.inMinutes / 60).round();
    final String span = hours <= 48
        ? (hours <= 1
              ? AppCatalog.of('1 hour')
              : AppCatalog.of('{hours} hours').replaceAll('{hours}', '$hours'))
        : AppCatalog.of(
            '{days} days',
          ).replaceAll('{days}', '${(hours / 24).round()}');
    return AppCatalog.fill(
      AppCatalog.of(
        'Single use. It expires in {span}. Send it to {name} over a channel '
        'you trust.',
      ),
      {'span': span, 'name': name},
    );
  }

  static String get adminUserMakeOwner => AppCatalog.of('Make owner');
  static String adminUserMakeOwnerSub(String name) =>
      AppCatalog.of('Transfers ownership to {name}').replaceAll('{name}', name);
  static String get adminUserDelete => AppCatalog.of('Delete user…');
  static String deleteUserTitle(String name) =>
      AppCatalog.of('Delete {name}?').replaceAll('{name}', name);
  static String deleteUserAction(String name) =>
      AppCatalog.of('Delete {name}').replaceAll('{name}', name);
  static String get deleteUserDeleting => AppCatalog.of('Deleting…');
  static String deleteUserDoneToast(String name) =>
      AppCatalog.of('{name} was deleted').replaceAll('{name}', name);
  static String get deleteUserReauthCancelled =>
      AppCatalog.of('Password not confirmed. Nothing was deleted.');
  static String get deleteUserLastOwner => AppCatalog.of(
    'This is the last Owner. Make another account Owner before deleting it.',
  );
  static String get deleteUserNotFound =>
      AppCatalog.of('This account no longer exists. Nothing was deleted.');
  static String get deleteUserUnavailable => AppCatalog.of(
    "The server can't record this right now. Nothing was deleted. Try again.",
  );
  static String get deleteUserWillBeDeleted => AppCatalog.of('Will be deleted');
  static String get deleteUserWillBeKept => AppCatalog.of('Will be kept');
  static String get deleteUserDeletedLibrary => AppCatalog.of(
    'Library: liked songs, saved albums, followed artists',
  );
  static String deleteUserDeletedPlaylists(String name) => AppCatalog.of(
    'All playlists created by {name}',
  ).replaceAll('{name}', name);
  static String get deleteUserDeletedHistory =>
      AppCatalog.of('Listening history and Last.fm link');
  static String get deleteUserKeptAudio => AppCatalog.of(
    'Shared audio files on the server (other users may have them)',
  );
  static String get deleteUserKeptAudit =>
      AppCatalog.of('Audit log entries, with the name pseudonymized');
  static String get deleteUserIrreversible =>
      AppCatalog.of('This cannot be undone.');
  static String get deleteUserFailed =>
      AppCatalog.of("Couldn't delete the account. Try again.");
  static String makeOwnerTitle(String name) =>
      AppCatalog.of('Make {name} the owner?').replaceAll('{name}', name);
  static String makeOwnerBody(String name) => AppCatalog.of(
    '{name} becomes the only Owner. You will become an Admin and lose the '
    'ability to change other admins or transfer ownership.',
  ).replaceAll('{name}', name);
  static String get makeOwnerPassword => AppCatalog.of('Your password');
  static String get makeOwnerAction => AppCatalog.of('Make owner');
  static String get makeOwnerTransferring => AppCatalog.of('Transferring…');
  static String makeOwnerDoneToast(String name) =>
      AppCatalog.of('{name} is now the owner').replaceAll('{name}', name);
  static String get makeOwnerEmptyPassword =>
      AppCatalog.of('Enter your password');
  static String get makeOwnerWrongPassword =>
      AppCatalog.of("That password isn't right");
  static String get makeOwnerNotActiveAdmin =>
      AppCatalog.of('Only an active admin can become the owner');
  static String get makeOwnerRateLimited =>
      AppCatalog.of('Too many attempts. Wait a moment and try again.');
  static String get makeOwnerNotFound =>
      AppCatalog.of('This account no longer exists. Nothing changed.');
  static String get makeOwnerUnavailable => AppCatalog.of(
    "The server can't record this right now. Nothing changed. Try again.",
  );
  static String get makeOwnerFailed =>
      AppCatalog.of("Couldn't transfer ownership. Try again.");
  static String get adminUserMoreActions => AppCatalog.of('More');
  static String get adminUserSaving => AppCatalog.of('Saving…');
  static String get adminUserLoading => AppCatalog.of('Loading account…');
  static String get adminUserNeverSignedIn => AppCatalog.of('Never signed in');
  static String adminUserJoined(String date) =>
      AppCatalog.of('joined {date}').replaceAll('{date}', date);
  static String get adminUserNoEmail => AppCatalog.of('no email');
  static String adminUserLastSeenLine(String when) =>
      AppCatalog.of('Last seen {when}').replaceAll('{when}', when);
  static String get adminUserNotFound =>
      AppCatalog.of('This account no longer exists.');
  static String get adminUserNotAvailableYet =>
      AppCatalog.of('Not available yet');
  static String get adminUserDisabledToast => AppCatalog.of('Account disabled');
  static String get adminUserEnabledToast => AppCatalog.of('Account enabled');
  static String adminUserRoleToast(Role role) => AppCatalog.of(
    'Role changed to {role}',
  ).replaceAll('{role}', roleLabel(role));
  static String get adminUserPermissionsToast =>
      AppCatalog.of('Permissions updated');
  static String get adminUserChangedElsewhere => AppCatalog.of(
    'This account was changed somewhere else. Showing its current state.',
  );
  static String get adminUserActionFailed =>
      AppCatalog.of('Could not complete that. Try again.');

  // Invitaciones pendientes.
  static String get adminPendingInvites => AppCatalog.of('Pending invites');
  static String get adminInviteTitleUser => AppCatalog.of('User invite');
  static String get adminInviteTitleAdmin => AppCatalog.of('Admin invite');
  // El marco enseña «User» para `listener`; el resto de la app dice «Listener».
  static String get adminInviteTagUser =>
      AppCatalog.of('User', context: 'role');
  static String get adminInviteTagAdmin => AppCatalog.of('Admin');
  static String get adminInviteColumnInvite =>
      AppCatalog.of('Invite', context: 'column');
  static String get adminInviteColumnRole => AppCatalog.of('Role');
  static String get adminInviteColumnCreatedBy =>
      AppCatalog.of('Created by / expires');
  static String get adminInviteLoadFailed =>
      AppCatalog.of('Could not load the pending invites.');
  static String get adminInviteForbidden =>
      AppCatalog.of('You no longer have permission to see invites.');
  static String adminInviteSubtitle(String createdBy, String expiresIn) =>
      AppCatalog.fill(AppCatalog.of('Created by {createdBy} · expires {expiresIn}'), {
        'createdBy': createdBy,
        'expiresIn': expiresIn,
      });
  static String adminInviteTableDetail(String createdBy, String expiresIn) =>
      AppCatalog.fill(AppCatalog.of('{createdBy} · expires {expiresIn}'), {
        'createdBy': createdBy,
        'expiresIn': expiresIn,
      });
  static String get adminInviteDetailTitle => AppCatalog.of('Pending invite');
  static String get adminInviteCreatedBy => AppCatalog.of('Created by');
  static String get adminInviteCreatedRow => AppCatalog.of('Created');
  static String get adminInviteExpires => AppCatalog.of('Expires');
  static String get adminInviteLinkNote => AppCatalog.of(
    'For security the link cannot be shown again. If it was lost, revoke this invite and create a new one.',
  );
  static String get adminInviteRevoke => AppCatalog.of('Revoke invite');
  static String get adminInviteRevoking => AppCatalog.of('Revoking…');
  static String get adminInviteRevokeConfirmTitle =>
      AppCatalog.of('Revoke this invite?');
  static String get adminInviteRevokeConfirmBody => AppCatalog.of(
    'The link stops working right away. This cannot be undone.',
  );
  static String get adminInviteRevokedToast => AppCatalog.of('Invite revoked');
  static String get adminInviteGone => AppCatalog.of(
    'This invite is no longer pending, or it is not yours to revoke. The list has been refreshed.',
  );
  static String get adminInviteRevokeFailed =>
      AppCatalog.of('Could not revoke the invite. Try again.');

  // Crear una invitación.
  static String get inviteCreateButton => AppCatalog.of('Invite a user');
  static String get inviteFormLead => AppCatalog.of(
    'Creates a single-use link. The person picks their own username and password.',
  );
  static String get inviteRoleLabel => AppCatalog.of('Role');
  static String get inviteRoleUser => AppCatalog.of('User', context: 'role');
  static String get inviteRoleAdmin => AppCatalog.of('Admin');
  static String get inviteRoleUserHint => AppCatalog.of(
    'Users can listen, build a library and request downloads.',
  );
  // Propia: el marco no tiene estado con «Admin» elegido.
  static String get inviteRoleAdminHint =>
      AppCatalog.of('Admins can also manage users and invites.');
  static String get inviteExpiryLabel => AppCatalog.of('Link expires after');
  static String get inviteExpiry24Hours => AppCatalog.of('24 hours');
  static String get inviteExpiry7Days => AppCatalog.of('7 days');
  static String get inviteExpiry30Days => AppCatalog.of('30 days');
  static String get inviteSubmit => AppCatalog.of('Create invite');
  static String get inviteSubmitting => AppCatalog.of('Creating…');
  static String get inviteCancel => AppCatalog.of('Cancel');
  static String get inviteCreatedTitle => AppCatalog.of('Invite created');
  static String get inviteShownOnce => AppCatalog.of(
    'This link is shown only once. Copy it now: you will not be able to see it again.',
  );
  static String get inviteCodeLabel => AppCatalog.of('Code');
  static String get inviteCopyCode => AppCatalog.of('Copy code');
  static String get inviteCopyLink => AppCatalog.of('Copy link');
  static String get inviteCopyShort => AppCatalog.of('Copy');
  static String get inviteShare => AppCatalog.of('Share');
  static String get inviteShareFailed => AppCatalog.of(
    'Could not open the share sheet. The link is still here: copy it instead.',
  );
  static String get inviteDone => AppCatalog.of('Done');
  static String get inviteLinkCopied => AppCatalog.of('Link copied');
  static String get inviteCodeCopied => AppCatalog.of('Code copied');
  static String get inviteRevokeHint => AppCatalog.of(
    'You can revoke the invite at any time from Pending invites.',
  );
  static String inviteLocalAddressHint(String address) =>
      AppCatalog.of('Link uses this server address: {address}')
          .replaceAll('{address}', address);
  // Sale de la opción elegida y no de `expires_at`: contar lo que falta desde
  // ahora redondearía una caducidad de 7 días a «in 6 days».
  static String inviteExpiresSingleUse(int days) => days == 1
      ? AppCatalog.of('in 24 h · single use')
      : AppCatalog.of('in {days} days · single use')
            .replaceAll('{days}', '$days');
  static String get inviteErrorBaseUrl => AppCatalog.of(
    'The server address is not valid for invite links, so no invite was created. Check the server address and try again.',
  );
  static String get inviteErrorRoleNotOfferable => AppCatalog.of(
    'You cannot invite someone with that role. No invite was created.',
  );
  static String get inviteErrorUnavailable => AppCatalog.of(
    'The server cannot record invites right now, so no invite was created. Try again in a moment.',
  );
  static String get inviteErrorFailed =>
      AppCatalog.of('Could not create the invite. Try again.');

  /// «in 6 days» / «in 23 h» / «in 12 min»: lo que falta hasta [expiresAt].
  /// Por debajo de un minuto, o con el reloj adelantado, «in under a minute».
  static String adminInviteExpiresIn(DateTime expiresAt, DateTime now) {
    final Duration left = expiresAt.difference(now);
    if (left.inMinutes < 1) {
      return AppCatalog.of('in under a minute');
    }
    if (left.inHours < 1) {
      return AppCatalog.of(
        'in {minutes} min',
      ).replaceAll('{minutes}', '${left.inMinutes}');
    }
    if (left.inDays < 1) {
      return AppCatalog.of(
        'in {hours} h',
      ).replaceAll('{hours}', '${left.inHours}');
    }
    return left.inDays == 1
        ? AppCatalog.of('in 1 day')
        : AppCatalog.of('in {days} days').replaceAll('{days}', '${left.inDays}');
  }

  /// «Nov 4, 18:12», en hora local.
  static String adminInviteCreatedAt(DateTime createdAt) {
    final DateTime local = createdAt.toLocal();
    final String hour = local.hour.toString().padLeft(2, '0');
    final String minute = local.minute.toString().padLeft(2, '0');
    return '${shortDayMonth(local)}, $hour:$minute';
  }

  /// Etiqueta legible de un permiso revocable; uno desconocido se enseña tal
  /// cual para no esconderlo.
  static String adminPermissionLabel(String code) => switch (code) {
    'downloads.request' => AppCatalog.of('Request downloads'),
    _ => code,
  };

  /// Texto en inglés de un código de motivo o de error del servidor.
  static String adminUserReason(String? code) => switch (code) {
    'users.target_is_self' => AppCatalog.of("That's you"),
    'users.target_is_owner' => AppCatalog.of("The owner can't be changed"),
    'users.target_is_peer_admin' => AppCatalog.of(
      'Only the owner can change another admin',
    ),
    'users.role_not_assignable' => AppCatalog.of(
      "That role can't be assigned here",
    ),
    'users.permission_not_revocable' => AppCatalog.of(
      "That permission can't be revoked",
    ),
    'users.permission_not_held' => AppCatalog.of(
      "This person doesn't have that permission",
    ),
    'users.target_disabled' => AppCatalog.of('This account is disabled'),
    'users.target_not_disabled' => AppCatalog.of(
      'This account is already active',
    ),
    'users.not_available_yet' => adminUserNotAvailableYet,
    'users.target_not_active_admin' => makeOwnerNotActiveAdmin,
    'auth.permission_denied' => AppCatalog.of(
      "You don't have permission to do this",
    ),
    'users.not_found' => adminUserNotFound,
    'journal.unavailable' => AppCatalog.of(
      'The audit log is unavailable, so nothing was changed. Try again in a moment.',
    ),
    'unavailable' => adminUsersUnavailable,
    'credential_reset.base_url_invalid' => adminResetBaseUrlInvalid,
    _ => adminUserActionFailed,
  };
  // Reintentar no arregla nada: la dirección la fija el dueño del servidor.
  static String get adminResetBaseUrlInvalid => AppCatalog.of(
    "This server's address can't be used in a reset link. Ask the owner to set the server's public address.",
  );
  static String adminUsersLastSeen(Duration since) => AppCatalog.of(
    'last seen {when}',
  ).replaceAll('{when}', accountSessionWhen(since));
  static String get adminAccounts => AppCatalog.of('Accounts');
  static String get adminInvited => AppCatalog.of('Invited');
  static String adminInviteSub(String email, String state) => '$email · $state';
  static String get adminInviteCreated => AppCatalog.of('Invitation created');
  static String get adminQueueTitle =>
      AppCatalog.of('Server download queue');
  static String get adminQueueLead => AppCatalog.of(
    'Every job the server is working on, across all accounts.',
  );
  static String get adminQueueIdle => AppCatalog.of('The server queue is empty');
  static String get adminQueueIdleSub => AppCatalog.of(
    'Nothing is downloading for any account right now.',
  );
  static String adminQueueSub(int jobs) => jobs == 1
      ? AppCatalog.of('All users · 1 job')
      : AppCatalog.of('All users · {jobs} jobs').replaceAll('{jobs}', '$jobs');
  static String get adminJobsByAccount => AppCatalog.of('Jobs by account');
  static String get adminQueueColumnAccount => AppCatalog.of('Account');
  static String get adminQueueColumnJobs => AppCatalog.of('Jobs');
  static String get adminQueueColumnState => AppCatalog.of('State');
  static String adminJobCount(int jobs) => jobs == 1
      ? AppCatalog.of('1 job')
      : AppCatalog.of('{jobs} jobs').replaceAll('{jobs}', '$jobs');
  static String get adminJobActive => AppCatalog.of('active');
  static String get adminJobQueued => AppCatalog.of('queued');
  static String get adminQueueSettings => AppCatalog.of('Queue settings');
  static String get adminPauseQueue => AppCatalog.of('Pause the whole queue');
  static String get adminPauseQueueSub => AppCatalog.of('Affects every account');

  /// Estado de la cola en pausa. [time] ya va en hora local; [authorName] es `null`
  /// cuando no se conoce a quien pausó.
  static String adminPauseQueueSubPausedBy(String time, String? authorName) =>
      AppCatalog.fill(
        AppCatalog.of('Affects every account · paused by {name} at {time}'),
        {'name': authorName ?? AppCatalog.of('a deleted account'), 'time': time},
      );
  // Texto propio (no está en las maquetas): pausa anterior a la 0067, sin
  // autor registrado.
  static String adminPauseQueueSubPausedAt(String time) =>
      AppCatalog.of('Affects every account · paused at {time}')
          .replaceAll('{time}', time);
  static String get adminQueuePausedNoteTitle =>
      AppCatalog.of('Downloads are paused for every account.');
  static String get adminQueuePausedNoteBody =>
      AppCatalog.of('Turn off «Pause the whole queue» to resume.');
  static String get adminPauseConfirmTitle =>
      AppCatalog.of('Pause downloads for every account?');
  static String get adminPauseConfirmBody => AppCatalog.of(
    'No account will start new downloads until you turn the queue back on. '
    'Downloads already running will finish. Each account will see '
    '«Downloads are paused by the administrator».',
  );
  static String get adminPauseConfirmAction =>
      AppCatalog.of('Pause downloads');
  static String get adminPausedAnnouncement =>
      AppCatalog.of('Downloads paused for every account');
  static String get adminResumedAnnouncement =>
      AppCatalog.of('Downloads resumed for every account');
  static String get adminPauseFailed =>
      AppCatalog.of('Couldn’t change the pause. Try again.');
  // Rótulo bajo un número (SubPageStats): «Fallidas», no el estado «Falló».
  static String get adminQueueFailedStat =>
      AppCatalog.of('Failed', context: 'count');

  /// Ficha de una cuenta.
  static String get adminAccountQueueTitleFallback => AppCatalog.of('Account');
  static String get adminAccountQueueLead => AppCatalog.of(
    'Downloads this account has waiting or running on the server.',
  );
  static String get adminAccountQueueDownloading =>
      AppCatalog.of('Downloading');
  static String get adminAccountQueueQueued => AppCatalog.of('Queued');
  static String get adminAccountQueueLoading =>
      AppCatalog.of('Loading this account…');
  static String get adminAccountQueueLoadFailed =>
      AppCatalog.of('Could not load this account’s downloads.');

  /// Nombre de dispositivo que el cliente manda al iniciar sesión o
  /// registrarse; se ve en Perfil, Tu cuenta, Sesiones activas.
  static String get defaultDeviceNameAndroid => AppCatalog.of('Android device');
  static String get defaultDeviceNameIos => AppCatalog.of('iPhone or iPad');
  static String get defaultDeviceNameWindows => AppCatalog.of('Windows PC');
  static String get defaultDeviceNameMac => AppCatalog.of('Mac');
  static String get defaultDeviceNameLinux => AppCatalog.of('Linux PC');
  static String get adminAccountQueueNotFound =>
      AppCatalog.of('This account no longer exists.');
  static String get adminAccountQueueBack =>
      AppCatalog.of('Back to the queue');
  // Texto propio (no está en las maquetas): aviso al volver a la lista porque
  // la cuenta se quedó sin descargas.
  static String adminAccountQueueEmptied(String name) =>
      AppCatalog.of('{name} has no downloads left.').replaceAll('{name}', name);
  static String adminAccountQueueJobsChanged(int count) => count == 1
      ? AppCatalog.of('1 download appeared or moved to another group.')
      : AppCatalog.of(
          '{count} downloads appeared or moved to another group.',
        ).replaceAll('{count}', '$count');
  static String adminAccountJobMovedToNext(String title) =>
      AppCatalog.of('{title} moved to next.').replaceAll('{title}', title);
  static String adminAccountJobBackInPlace(String title) => AppCatalog.of(
    '{title} is back in its place.',
  ).replaceAll('{title}', title);
  static String adminAccountJobProgress(int percent) => '$percent%';
  static String get adminAccountJobProgressUnknown =>
      AppCatalog.of('Progress not known yet');
  static String get adminAccountDownloadNext =>
      AppCatalog.of('Download next');
  static String get adminAccountRemovePriority =>
      AppCatalog.of('Remove priority');
  static String get adminAccountNextTag => AppCatalog.of('Next');
  static String get adminAccountDownloadNextNeedsMore =>
      AppCatalog.of('Needs more than one download at a time');
  static String get adminAccountPriorityWaits =>
      AppCatalog.of('Waits until more than one download at a time');
  static String get adminAccountPriorityHint => AppCatalog.of(
    '«Download next» moves a track ahead of the rest of the server queue.',
  );
  static String get adminAccountPriorityBusy => AppCatalog.of('Working…');
  static String get adminAccountPriorityAlreadyStarted =>
      AppCatalog.of('It already started downloading.');
  static String get adminAccountPriorityGone =>
      AppCatalog.of('This download no longer exists.');
  static String get adminAccountPriorityForbidden =>
      AppCatalog.of('You can no longer manage the queue.');
  static String get adminAccountPriorityFailed =>
      AppCatalog.of("Couldn't change the priority. Try again.");
  static String get adminMaxParallelJobs =>
      AppCatalog.of('Maximum parallel jobs');
  static String get adminParallelBody => AppCatalog.of(
    'How many downloads the server runs at the same time, for all accounts '
    'together.',
  );
  static String get adminParallelWarning => AppCatalog.of(
    'More downloads at once make it more likely that YouTube blocks this '
    'server for a while. If that happens, the server slows down on its own.',
  );
  static String get adminParallelSave => AppCatalog.of('Save');
  static String get adminParallelFailed => AppCatalog.of(
    'Couldn’t change the number of parallel jobs. Try again.',
  );
  static String adminParallelAnnouncement(int value) =>
      AppCatalog.of('Maximum parallel jobs set to {value}')
          .replaceAll('{value}', '$value');
  static String get adminRetryFailedJobs => AppCatalog.of('Retry failed jobs');
  static String adminRetryableCount(int jobs) =>
      (jobs == 1
              ? AppCatalog.of('{jobs} can be retried', context: 'one')
              : AppCatalog.of('{jobs} can be retried'))
          .replaceAll('{jobs}', '$jobs');
  static String get adminNoFailedDownloads =>
      AppCatalog.of('No failed downloads');
  static String get adminNothingToRetry => AppCatalog.of('Nothing to retry');
  static String adminRetryConfirmTitle(int retryable) => retryable == 1
      ? AppCatalog.of('Retry 1 failed download?')
      : AppCatalog.of(
          'Retry {count} failed downloads?',
        ).replaceAll('{count}', '$retryable');
  static String get adminRetryTooMany =>
      AppCatalog.of('Too many failed downloads to retry in one go.');
  static String get adminRetryFailed =>
      AppCatalog.of('Couldn’t retry the failed downloads. Try again.');
  static String adminRetryAnnouncement(int jobs) => jobs == 1
      ? AppCatalog.of('Retrying 1 failed download')
      : AppCatalog.of(
          'Retrying {count} failed downloads',
        ).replaceAll('{count}', '$jobs');
  static String get adminRetryConfirmBody => AppCatalog.of(
    'They go back to the queue of the accounts that asked for them.',
  );
  static String adminRetryConfirmPermanent(int permanent) =>
      (permanent == 1
              ? AppCatalog.of(
                  "{count} more failed for good (for example, the track isn't "
                  "available) and won't be retried.",
                  context: 'one',
                )
              : AppCatalog.of(
                  "{count} more failed for good (for example, the track isn't "
                  "available) and won't be retried.",
                ))
          .replaceAll('{count}', '$permanent');
  static String adminRetryConfirmAction(int retryable) =>
      AppCatalog.of('Retry {count}').replaceAll('{count}', '$retryable');
  static String get adminRetryInFlight => AppCatalog.of('Retrying…');
  static String get adminRetryNothingLeft => AppCatalog.of(
    "The failed downloads changed. There's nothing left to retry.",
  );
  static String get adminRetryCountChanged =>
      AppCatalog.of('The number of failed downloads changed.');
  static String get adminQueueEntryUnknown => AppCatalog.of('All users');
  static String get adminQueueLoading =>
      AppCatalog.of('Loading the server queue…');
  static String get adminQueueLoadFailed =>
      AppCatalog.of('Could not load the server queue.');
  static String get adminQueueUnavailable =>
      AppCatalog.of('The server is busy right now. Try again in a moment.');
  static String get adminQueueForbidden =>
      AppCatalog.of('You no longer have access to the server queue.');

  /// Cola ralentizada. [time] ya va en hora local; [reason] puede faltar.
  static String adminQueueSlowedDown(String time, String? reason) =>
      AppCatalog.fill(
        reason == null
            ? AppCatalog.of('Slowed down until {time}')
            : AppCatalog.of('Slowed down until {time} — {reason}'),
        {'time': time, 'reason': reason ?? ''},
      );
  static String get adminQueueSlowedDownSub => AppCatalog.of(
    'The server did this on its own and will resume by itself.',
  );
  static String adminQueueRecovering(String? reason) => reason == null
      ? AppCatalog.of('Downloading one at a time for a while')
      : AppCatalog.of(
          'Downloading one at a time for a while — {reason}',
        ).replaceAll('{reason}', reason);

  /// `null` si el motivo no es uno de los tres que conoce el servidor.
  static String? adminQueueBrakeReason(String? code) => switch (code) {
    'rate_limited' => AppCatalog.of('YouTube rate limit'),
    'bot_check' => AppCatalog.of('YouTube bot check'),
    'unavailable_streak' => AppCatalog.of(
      'Several tracks in a row were unavailable',
    ),
    _ => null,
  };
  static String get adminServerTitle => AppCatalog.of('Server');
  static String get adminServerLead => AppCatalog.of(
    'Disk, music providers and settings of this Melora server.',
  );
  static String get adminServerBreadcrumb => AppCatalog.of('Server ›');
  static String get adminProvidersTitle => AppCatalog.of('Providers');
  static String get adminStorageTitle => AppCatalog.of('Storage');
  static String get adminStorageLead =>
      AppCatalog.of('Disk usage on the machine running Melora.');

  // Pantalla Storage. Tres bloques independientes.
  static String get storageDiskLabel => AppCatalog.of('Disk');
  static String get storageLibraryLabel => AppCatalog.of('Library');
  static String get storageLastfmLabel => AppCatalog.of('Last.fm cache');
  static String get storageMeasuring => AppCatalog.of('Measuring…');
  static String get storageTryAgain => AppCatalog.of('Try again');

  // Bloque de copias de seguridad de Storage (solo lectura).
  static String get backupGroupLabel => AppCatalog.of('Backups');
  static String get backupLoadFailed =>
      AppCatalog.of("Couldn't load the backup status");
  static String get backupLoadUnavailable =>
      AppCatalog.of("The server couldn't read its backups folder");
  static String get backupNotConfiguredTitle =>
      AppCatalog.of('Backups are off');
  static String get backupNotConfiguredDetail => AppCatalog.of(
    'No backup password is set, so nothing has run and nothing can. It is '
    'set in the server environment.',
  );
  static String get backupNeverRunTitle => AppCatalog.of('No backup yet');
  static String get backupNeverRunDetail =>
      AppCatalog.of('Backups are set up, but none has finished.');
  static String get backupInProgressTitle => AppCatalog.of('Backing up…');
  static String get backupInProgressDetail =>
      AppCatalog.of('A backup is running now.');
  static String get backupFailedTitle =>
      AppCatalog.of('The last backup failed');
  static String get backupFailedDetail => AppCatalog.of(
    'The last attempt did not finish and left no new backup.',
  );
  static String get backupUnreadableTitle =>
      AppCatalog.of('Backup status unknown');
  static String get backupUnreadableDetail => AppCatalog.of(
    "The server can't read when the last attempt ran. The next backup "
    'fixes that.',
  );
  static String get backupInFutureTitle =>
      AppCatalog.of('Backup status unclear');
  static String get backupInFutureDetail => AppCatalog.of(
    "The server's record of the last attempt is dated in the future, so "
    "it can't tell whether it worked. The next backup fixes that.",
  );
  static String get backupUnknownDetail => AppCatalog.of(
    "This server reports a backup state this app doesn't know. Updating the "
    'app should fix it.',
  );
  static String get backupLastGoodUnknownTime =>
      AppCatalog.of('Last backup: time unknown');
  static String backupUnknownTitle(String rawState) =>
      AppCatalog.of('Backup status: {state}').replaceAll('{state}', rawState);
  static String backupLastGood(Duration age) =>
      AppCatalog.of('Last backup {ago}').replaceAll('{ago}', backupAgo(age));
  static String backupRetained(int count, int? limit) {
    if (limit != null) {
      return AppCatalog.fill(AppCatalog.of('{count} of {limit} backups kept'), {
        'count': '$count',
        'limit': '$limit',
      });
    }
    return count == 1
        ? AppCatalog.of('1 backup kept')
        : AppCatalog.of('{count} backups kept').replaceAll('{count}', '$count');
  }
  static String backupAgo(Duration age) {
    if (age.inMinutes < 1) {
      return AppCatalog.of('just now');
    }
    if (age.inHours < 1) {
      return AppCatalog.of(
        '{minutes} min ago',
      ).replaceAll('{minutes}', '${age.inMinutes}');
    }
    if (age.inDays < 1) {
      return AppCatalog.of(
        '{hours} h ago',
      ).replaceAll('{hours}', '${age.inHours}');
    }
    return AppCatalog.of('{days} d ago').replaceAll('{days}', '${age.inDays}');
  }

  static String get backupNightlyLabel => AppCatalog.of('Nightly backup');
  static String get backupNightlyHint =>
      AppCatalog.of('Changed in the server environment, not here.');
  static String get backupNightlyOff => AppCatalog.of('Off');
  static String backupNightlyOn(int? hour, String? timezone) =>
      hour == null || timezone == null
      ? AppCatalog.of('On')
      : AppCatalog.fill(AppCatalog.of('On · {time} {timezone}'), {
          'time': '${hour.toString().padLeft(2, '0')}:00',
          'timezone': timezone,
        });

  static String get backupPurgePendingTitle =>
      AppCatalog.of('Last.fm data deletion pending');
  static String get backupPurgePendingDetail => AppCatalog.of(
    "Last.fm's terms require some of the Last.fm data Melora keeps to be "
    'deleted. That deletion is still pending.',
  );
  static String get backupPurgeUnverifiableTitle =>
      AppCatalog.of("Couldn't check for a pending Last.fm deletion");
  static String get backupPurgeUnverifiableDetail => AppCatalog.of(
    "Last.fm's terms can require deleting some of its data. The server "
    "couldn't tell whether a deletion is pending, so it is not confirmed "
    'either way.',
  );
  static String backupNotCountedTitle(int total) => total == 1
      ? AppCatalog.of("1 folder doesn't count as a backup")
      : AppCatalog.of(
          "{total} folders don't count as backups",
        ).replaceAll('{total}', '$total');
  static String get backupNotCountedDetail => AppCatalog.of(
    'These folders in the backups location are not counted as a good '
    'backup. Until they are fixed or removed, old backups may not be '
    'cleaned up.',
  );
  static String backupNotCountedMore(int hidden) =>
      AppCatalog.of('and {hidden} more').replaceAll('{hidden}', '$hidden');
  static String restoreNoticeText(DateTime? backupMark) => backupMark == null
      ? AppCatalog.of(
          'Restored on a new instance. Account deletions made after the '
          'restored backup are not known, and those accounts may have come '
          'back.',
        )
      : AppCatalog.of(
          'Restored on a new instance. Account deletions made after the '
          'backup of {date} are not known, and those accounts may have come '
          'back.',
        ).replaceAll(
          '{date}',
          shortDayMonth(backupMark.toLocal(), withYear: true),
        );
  static String get restoreNoticeDismiss => AppCatalog.of('Dismiss');
  static String get restoreNoticeDismissing => AppCatalog.of('Dismissing…');
  static String get restoreNoticeDismissed => AppCatalog.of('Notice dismissed');
  static String get restoreNoticeForbidden =>
      AppCatalog.of('Only the Owner can dismiss this notice.');
  static String get restoreNoticeUnremovable => AppCatalog.of(
    "The server couldn't remove this notice, and trying again won't help. "
    'Check the server.',
  );
  static String get restoreNoticeRetryable =>
      AppCatalog.of("Couldn't reach the server to dismiss this notice.");
  static String get restoreNoticeServerUnavailable => AppCatalog.of(
    "The server can't dismiss this notice right now. Try again in a moment.",
  );
  static String get restoreNoticeServerUnreadable => AppCatalog.of(
    "The server couldn't read this notice, so it can't be dismissed from "
    'here. Check the server.',
  );
  static String get restoreNoticeFailed =>
      AppCatalog.of("The notice wasn't dismissed. Something went wrong.");
  static String get restoreNoticeUnverifiable => AppCatalog.of(
    'A restore notice exists but could not be read. Check the server.',
  );
  static String get backupVolumeWarningTitle => AppCatalog.of(
    "Backups can't be saved: the backups folder isn't writable.",
  );
  static String get backupVolumeWarningRestart => AppCatalog.of(
    'After fixing it, restart the server so this warning goes away.',
  );
  static String get backupNowLabel => AppCatalog.of('Back up now');
  static String get backupNowStarting => AppCatalog.of('Starting…');
  static String get backupRefusedBusyTitle =>
      AppCatalog.of('Another backup is running');
  static String get backupRefusedBusyDetail => AppCatalog.of(
    'Only one backup can run at a time. Try again when it finishes.',
  );
  static String get backupRefusedRestorePendingTitle =>
      AppCatalog.of('A restore is waiting to run');
  static String get backupRefusedRestorePendingDetail => AppCatalog.of(
    'Backups are held back until the restore is done. Try again after that.',
  );
  static String get backupRefusedNotConfiguredTitle =>
      AppCatalog.of("Backups can't start: no backup password");
  static String get backupRefusedNotConfiguredDetail => AppCatalog.of(
    'Waiting will not fix this. The server owner has to set the backup '
    'password in the server environment.',
  );
  static String get backupRefusedTooRecentTitle =>
      AppCatalog.of('A backup ran too recently');
  static String get backupRefusedTooRecentDetail => AppCatalog.of(
    'Backups are spaced at least an hour apart. The last attempt may not '
    'have left a backup.',
  );
  static String backupRefusedTooRecentWhen(DateTime? allowedAt, int? seconds) {
    if (allowedAt != null) {
      final DateTime local = allowedAt.toLocal();
      final String hh = local.hour.toString().padLeft(2, '0');
      final String mm = local.minute.toString().padLeft(2, '0');
      return AppCatalog.of(
        'You can back up again at {time}.',
      ).replaceAll('{time}', '$hh:$mm');
    }
    if (seconds != null) {
      final int minutes = (seconds / 60).ceil();
      return AppCatalog.of(
        'You can back up again in {minutes} min.',
      ).replaceAll('{minutes}', '$minutes');
    }
    return AppCatalog.of('Try again later.');
  }

  static String get backupRefusedRestoreUnverifiableTitle =>
      AppCatalog.of("Can't check for a pending restore");
  static String get backupRefusedRestoreUnverifiableDetail => AppCatalog.of(
    "The server couldn't read its restore marker. Its storage has to be "
    'fixed; trying again will not help.',
  );
  static String get backupRefusedIntervalUnverifiableTitle =>
      AppCatalog.of("Can't check when the last backup ran");
  static String get backupRefusedIntervalUnverifiableDetail => AppCatalog.of(
    "The server couldn't read its backup records. Its storage has to be "
    'fixed; trying again will not help.',
  );
  static String get backupRefusedAttemptMarkUnwritableTitle =>
      AppCatalog.of("Can't record the backup attempt");
  static String get backupRefusedAttemptMarkUnwritableDetail => AppCatalog.of(
    "The server's instance storage doesn't accept writes. It has to be "
    'fixed before a backup can start.',
  );
  static String get backupRefusedUnavailableTitle =>
      AppCatalog.of("The server couldn't start the backup");
  static String get backupRefusedUnavailableDetail => AppCatalog.of(
    'It is temporarily unavailable. Try again in a moment.',
  );
  static String get backupRefusedFailedTitle =>
      AppCatalog.of('The backup failed');
  static String get backupRefusedFailedDetail => AppCatalog.of(
    'It started but did not finish. Find out why before backing up again.',
  );
  // Resultado de la pasada manual que ya había respondido 202: se
  // intentó y no se hizo. Los motivos son los de las negativas de arriba.
  static String get backupPassSkippedTitle =>
      AppCatalog.of("The backup didn't run");
  static String get backupPassSkippedLockBusyDetail => AppCatalog.of(
    'Another backup was running, so this one was skipped. Try again when it '
    'finishes.',
  );
  static String get backupPassSkippedRestorePendingDetail => AppCatalog.of(
    'A restore is waiting to run and backups are held back until it is '
    'done. Try again after that.',
  );
  static String get backupPassSkippedRestoreUnverifiableDetail =>
      AppCatalog.of(
        "The server couldn't read its restore marker. Its storage has to be "
        'fixed; trying again will not help.',
      );
  static String get backupPassSkippedAttemptMarkUnwritableDetail =>
      AppCatalog.of(
        "The server's instance storage doesn't accept writes, so the attempt "
        "couldn't be recorded. It has to be fixed before a backup can run.",
      );
  static String get backupPassUnknownTitle =>
      AppCatalog.of('Backup result not recognised');
  static String backupPassUnknownDetail(String rawStatus) => AppCatalog.of(
    'The server reported a result this app does not know: {status}.',
  ).replaceAll('{status}', rawStatus);
  static String backupPassTechnicalDetail(String errors) =>
      AppCatalog.of('Technical detail: {errors}').replaceAll('{errors}', errors);
  static String get backupStartNoConnectionTitle =>
      AppCatalog.of("Couldn't reach the server");
  static String get backupStartNoConnectionDetail =>
      AppCatalog.of('The backup was not started.');
  static String get backupStartUnknownTitle =>
      AppCatalog.of("The backup didn't start");
  static String backupStartUnknownDetail(int? statusCode, String? rawCode) {
    final String status = statusCode == null ? '' : 'HTTP $statusCode';
    final String code = rawCode == null ? '' : ' ($rawCode)';
    return AppCatalog.of(
      'The server answered something this app does not know: {detail}.',
    ).replaceAll('{detail}', '$status$code');
  }
  static String backupNotCountedReason(String label, String rawReason) =>
      switch (label) {
        'unreadable' => AppCatalog.of("can't be read"),
        'future_name' => AppCatalog.of('is dated in the future'),
        'manifest_unreadable' => AppCatalog.of("its manifest can't be read"),
        'manifest_instant_format' => AppCatalog.of(
          'its manifest has a bad date',
        ),
        'instance_id_mismatch' => AppCatalog.of(
          'belongs to another Melora instance',
        ),
        'started_at_not_name' => AppCatalog.of(
          "its manifest doesn't match its name",
        ),
        'dump_missing_or_wrong_size' => AppCatalog.of(
          'its database dump is missing or the wrong size',
        ),
        'finished_at_incoherent' => AppCatalog.of(
          "its manifest times don't add up",
        ),
        _ => AppCatalog.of(
          'unrecognised reason: {reason}',
        ).replaceAll('{reason}', rawReason),
      };
  static String get storageDiskHint =>
      AppCatalog.of('Whole disk, including other files');
  static String get storageDiskFailed =>
      AppCatalog.of("Couldn't measure the disk");
  static String get storageLibraryFailed =>
      AppCatalog.of("Couldn't load the library counts");
  static String get storageCacheFailed =>
      AppCatalog.of("Couldn't load the Last.fm cache");
  static String get storageCacheNotMeasured =>
      AppCatalog.of('Not measured yet');
  static String get storageCacheNotMeasuredHint =>
      AppCatalog.of('The server measures it every hour.');
  static String get storageCacheNotConfigured =>
      AppCatalog.of("Last.fm isn't configured");
  static String get storageCacheNotConfiguredHint =>
      AppCatalog.of('There is nothing to cache until it is.');
  static String get storageCacheFrozen => AppCatalog.of('Frozen');
  static String get storageCachePersonal =>
      AppCatalog.of('Personal data (all users)');
  static String storageDiskFree(int freeBytes) => AppCatalog.of(
    '{size} free',
  ).replaceAll('{size}', serverFreeSpaceBytes(freeBytes));
  static String storageDiskOf(int totalBytes) => AppCatalog.of(
    'of {size}',
  ).replaceAll('{size}', storageDiskTotal(totalBytes));

  /// Subtítulo de la fila «Storage» de los hubs de administración. `—` cuando
  /// el disco no se pudo medir; la fila sigue siendo pulsable.
  static String adminStorageSub(int freeBytes, int? totalBytes) => totalBytes ==
          null
      ? storageDiskFree(freeBytes)
      : '${storageDiskFree(freeBytes)} ${storageDiskOf(totalBytes)}';
  static const String adminStorageSubUnknown = '—';
  static String get adminStorageSubLoading => AppCatalog.of('Measuring…');

  // Pantalla Server settings.
  static String get settingsTitle => AppCatalog.of('Server settings');
  static String get settingsServerGroup => AppCatalog.of('Server');
  static String get settingsSecurityGroup => AppCatalog.of('Security');
  static String get settingsServerName => AppCatalog.of('Server name');
  static String get settingsServerNameHelp =>
      AppCatalog.of('Set MELORA_SERVER_NAME on the server to change it');
  static String get settingsRetention => AppCatalog.of('Audit log retention');
  static String get settingsRetentionFailed => AppCatalog.of("Couldn't load");
  static String get settingsTryAgain => AppCatalog.of('Try again');
  static String get settingsChange => AppCatalog.of('Change');
  static String get settingsJournal => AppCatalog.of('Security journal');
  static String get settingsJournalFailed => AppCatalog.of("Couldn't load");
  static String get settingsJournalHealthy => AppCatalog.of('Healthy');
  static String get settingsJournalNotWritable => AppCatalog.of('Not writable');
  static String settingsDays(int days) => days == 1
      ? AppCatalog.of('1 day')
      : AppCatalog.of('{count} days').replaceAll('{count}', '$days');
  static String settingsJournalAttention(int lines, String? oldest) =>
      oldest == null
      ? AppCatalog.of(
          'Needs attention: {lines} lines pending',
        ).replaceAll('{lines}', '$lines')
      : AppCatalog.fill(
          AppCatalog.of(
            'Needs attention: {lines} lines pending, oldest {oldest}',
          ),
          {'lines': '$lines', 'oldest': oldest},
        );
  static String settingsAge(int seconds) {
    if (seconds < 3600) {
      return '${seconds < 60 ? 1 : seconds ~/ 60} min';
    }
    return seconds < 86400 ? '${seconds ~/ 3600} h' : '${seconds ~/ 86400} d';
  }

  /// Subtítulo de la fila «Server settings» de los hubs.
  static String settingsEntrySub(int days) => AppCatalog.of(
    'Audit log kept {days} days',
  ).replaceAll('{days}', '$days');
  static String get settingsEntrySubLoading => AppCatalog.of('Loading…');
  static const String settingsEntrySubUnknown = '—';
  static String get settingsEntryAttention =>
      AppCatalog.of('Security journal needs attention');

  /// Textos de ayuda bajo la retención y el diario (escritorio).
  static String get settingsRetentionHelp =>
      AppCatalog.of('How long the server keeps the audit log');
  static String get settingsJournalHelp => AppCatalog.of(
    'Where the server writes security events before the audit log',
  );
  static String get settingsJournalNotWritableHelp =>
      AppCatalog.of("The server can't write security events");
  static String get settingsJournalNeedsAttentionChip =>
      AppCatalog.of('Needs attention');
  static String get retentionDaysSuffix => AppCatalog.of('days');
  static String get retentionSheetHint => AppCatalog.of(
    'How long the server keeps the record of sign-ins and admin actions. '
    'Older entries are deleted.',
  );
  static String get retentionField => AppCatalog.of('Days');
  static String get retentionSave => AppCatalog.of('Save');
  static String get retentionSaving => AppCatalog.of('Saving…');
  static String get retentionRetry => AppCatalog.of('Try again');
  static String get retentionEmpty => AppCatalog.of('Enter a number of days.');
  static String get retentionBelowMinimum =>
      AppCatalog.of('Keep it for at least 180 days.');
  static String get retentionAboveMaximum =>
      AppCatalog.of('Keep it for at most 36,500 days.');
  static String get retentionInvalid =>
      AppCatalog.of('Enter a whole number of days.');
  static String get retentionPermissionDenied => AppCatalog.of(
    "Your account can't change this setting. Nothing was changed.",
  );
  static String get retentionServerError => AppCatalog.of(
    'Melora had a problem saving this. Nothing was changed. Your value is still here.',
  );
  static String get retentionUnconfirmed =>
      AppCatalog.of("Couldn't confirm the change. Check the value below.");
  static String get retentionNetworkError => AppCatalog.of(
    "Couldn't reach Melora. Nothing was changed. Your value is still here.",
  );
  static String retentionChanged(int days) => AppCatalog.of(
    'Audit log retention is now {duration}.',
  ).replaceAll('{duration}', settingsDays(days));

  static String storageDiskTotal(int bytes) {
    final double terabytes = bytes / (1000 * 1000 * 1000 * 1000);
    if (terabytes >= 1) {
      return '${_trimmedDecimal(terabytes)} TB';
    }
    return '${(bytes / (1000 * 1000 * 1000)).round()} GB';
  }

  /// La caché usa potencias de 1024 (sus topes son 50, 40 y 20 MiB), y se
  /// escribe «MB» como en las maquetas.
  static String storageCacheBytes(int bytes) {
    const int kibibyte = 1024;
    const int mebibyte = 1024 * 1024;
    if (bytes >= mebibyte) {
      return '${_trimmedDecimal(bytes / mebibyte)} MB';
    }
    if (bytes >= kibibyte) {
      return '${_trimmedDecimal(bytes / kibibyte)} KB';
    }
    return '$bytes B';
  }

  static String _trimmedDecimal(double value) =>
      formatDecimal(value, trimZero: true);

  static String storageCacheCleanup(int thresholdBytes) => AppCatalog.of(
    'Old entries are removed from {size}',
  ).replaceAll('{size}', storageCacheBytes(thresholdBytes));
  static String storageCacheLimit(int quotaBytes) => AppCatalog.of(
    'of {size}',
  ).replaceAll('{size}', storageCacheBytes(quotaBytes));
  static String storageCacheShare(int bytes, int quotaBytes) =>
      AppCatalog.fill(AppCatalog.of('{size} of {quota}'), {
        'size': storageCacheBytes(bytes),
        'quota': storageCacheBytes(quotaBytes),
      });

  /// Las categorías compartidas conocidas tienen nombre de producto; una
  /// nueva se enseña tal cual llega en vez de esconderla.
  static String storageCacheCategory(String category) => switch (category) {
    'graph' => AppCatalog.of('Similar artists and tracks'),
    'charts' => AppCatalog.of('Charts'),
    _ => category,
  };

  static String storageMeasuredAgo(Duration age) {
    if (age.inMinutes < 1) {
      return AppCatalog.of('Measured just now');
    }
    if (age.inHours < 1) {
      return AppCatalog.of(
        'Measured {minutes} min ago',
      ).replaceAll('{minutes}', '${age.inMinutes}');
    }
    if (age.inDays < 1) {
      return AppCatalog.of(
        'Measured {hours} h ago',
      ).replaceAll('{hours}', '${age.inHours}');
    }
    return AppCatalog.of(
      'Measured {days} d ago',
    ).replaceAll('{days}', '${age.inDays}');
  }

  static String get adminProvidersLead =>
      AppCatalog.of('Services the server relies on.');
  static String get adminProvidersLeadDesktop => AppCatalog.of(
    'The services this server uses to find and download music. Their '
    'settings live on the server.',
  );
  static String get adminProvidersLastfmHint => AppCatalog.of(
    "Last.fm keys are set on the server and can't be changed here.",
  );
  static String get providersSpotifyImportName =>
      AppCatalog.of('Spotify import');
  static String get providersAllWorking => AppCatalog.of('All working');
  static const String providersUnknown = '—';
  static String providersNeedAttention(int count) => count == 1
      ? AppCatalog.of('⚠ 1 needs attention')
      : AppCatalog.of(
          '⚠ {count} need attention',
        ).replaceAll('{count}', '$count');
  static String get providersLoadFailed =>
      AppCatalog.of("Couldn't load the providers");
  static String get providersLoadFailedHint =>
      AppCatalog.of('Check your connection to the server and try again.');
  static String get providersRefreshFailed =>
      AppCatalog.of("Couldn't refresh. Showing the last known state.");
  static String get providersTryAgain => AppCatalog.of('Try again');
  static String get providersTest => AppCatalog.of('Test');
  static String get providersNoCredentials =>
      AppCatalog.of('No credentials needed');
  static String get providersConfiguredOnServer =>
      AppCatalog.of('Configured on the server');
  static String get providersNotConfigured => AppCatalog.of('Not configured');
  static String get providersLastfmSetup => AppCatalog.of(
    'Set MELORA_LASTFM_API_KEY and MELORA_LASTFM_SHARED_SECRET on the '
    'server and restart it',
  );
  static String get providersAuthErrorDetail =>
      AppCatalog.of('Check the key and secret, then restart the server');
  static String get providersSuspendedDetail =>
      AppCatalog.of('Lifted only from the server console');
  static String get providersNoProblems => AppCatalog.of('No problems recorded');
  static String get providersUpdateYoutube =>
      AppCatalog.of('Update the server to restore downloads.');
  static String get providersUpdateSpotify =>
      AppCatalog.of('Update the server to restore playlist imports.');
  static String get providersCantTestSlowed =>
      AppCatalog.of("Can't test while slowed down");
  static String get providersCantTestNotConfigured =>
      AppCatalog.of("Can't test until it's configured");
  static String get providersCantTestSuspended =>
      AppCatalog.of("Can't test while suspended");
  static String get providersCantTestRateLimited =>
      AppCatalog.of("Can't test while rate limited");
  static String get providersCantTestSlowedDesktop =>
      AppCatalog.of("Can't test while downloads are slowed down");
  static String get providersLoadFailedDesktop => AppCatalog.of(
    "⚠ Couldn't load the providers. Check your connection and try again.",
  );
  static String providersRateLimitedUntil(String time) => AppCatalog.of(
    'Rate limited until {time}',
  ).replaceAll('{time}', time);
  static String providersResumeAround(String time) => AppCatalog.of(
    'Downloads resume around {time}',
  ).replaceAll('{time}', time);
  static String get providersRetryingSoon => AppCatalog.of('Retrying soon');
  static String providersPausedUntil(String time) =>
      AppCatalog.of('Paused until {time}').replaceAll('{time}', time);
  static String providersLastProblem(String problem, String? ago) =>
      ago == null
      ? AppCatalog.of(
          'Last problem: {problem}',
        ).replaceAll('{problem}', problem)
      : AppCatalog.fill(AppCatalog.of('Last problem: {problem} · {ago}'), {
          'problem': problem,
          'ago': ago,
        });
  static String providersReconnect(int count) => count == 1
      ? AppCatalog.of('1 account needs to reconnect Last.fm')
      : AppCatalog.of(
          '{count} accounts need to reconnect Last.fm',
        ).replaceAll('{count}', '$count');

  static String providerChipLabel(ProviderChip chip) => switch (chip) {
    ProviderChip.working => AppCatalog.of('Working'),
    ProviderChip.slowedDown => AppCatalog.of('Slowed down'),
    ProviderChip.requiresUpdate => AppCatalog.of('Requires update'),
    ProviderChip.havingProblems => AppCatalog.of('Having problems'),
    ProviderChip.notConfigured => AppCatalog.of('Not configured'),
    ProviderChip.authError => AppCatalog.of('Auth error'),
    ProviderChip.suspended => AppCatalog.of('Suspended'),
    ProviderChip.rateLimited => AppCatalog.of('Rate limited'),
    ProviderChip.proRequired => AppCatalog.of('Pro required'),
    ProviderChip.configured => AppCatalog.of('Configured'),
    ProviderChip.noData => AppCatalog.of('No data yet'),
  };

  static String providersListenbrainzToken({required bool isConfigured}) =>
      isConfigured
      ? AppCatalog.of('Token configured: yes')
      : AppCatalog.of('Token configured: no');
  static String get providersListenbrainzSetup => AppCatalog.of(
    'Set MELORA_LISTENBRAINZ_TOKEN on the server and restart it',
  );
  static String get providersListenbrainzSlowTest =>
      AppCatalog.of('This can take a few minutes');

  /// Clase de fallo legible (maquetas 04). Las que la maqueta no enseña se
  /// redactan en el mismo tono.
  static String providerFailureClass(String failureClass) =>
      switch (failureClass) {
        'rate_limited' => AppCatalog.of('YouTube rate limit'),
        'upstream_changed' => AppCatalog.of('YouTube changed something'),
        'forbidden' => AppCatalog.of('YouTube refused the request'),
        'provider_changed' => AppCatalog.of('Spotify changed something'),
        'upstream_timeout' => AppCatalog.of('Connection timed out'),
        'unavailable' => AppCatalog.of('Service unavailable'),
        _ => AppCatalog.of('Unknown problem'),
      };

  static String providerSpotifyFailureClass(String failureClass) =>
      switch (failureClass) {
        'rate_limited' => AppCatalog.of('Spotify rate limit'),
        _ => providerFailureClass(failureClass),
      };

  static String lastfmStopProblem(String stopReason) => switch (stopReason) {
    'invalid_key' => AppCatalog.of('Last.fm rejected the key'),
    'bad_signature' => AppCatalog.of('Last.fm rejected the signature'),
    'suspended' => AppCatalog.of('Last.fm suspended this server'),
    _ => AppCatalog.of('Last.fm stopped this server'),
  };
  static String get providersProRequiredDetail =>
      AppCatalog.of('Needs Last.fm Pro');
  static String providersProRequiredBanner(DateTime since) =>
      AppCatalog.of(
        'Last.fm needs Last.fm Pro. Since {date} this server\'s Last.fm key gets "Pro Required". Scrobbling and Now Playing keep working; Last.fm recommendations and loved sync are paused, and likes are held until the key has Pro. Use Test to check again.',
      ).replaceAll('{date}', mergeShortDate(since));
  static String get lastfmRateLimitedProblem =>
      AppCatalog.of('Too many requests');

  static String providerAgo(Duration age) {
    if (age.inMinutes < 1) {
      return age.inSeconds < 1
          ? AppCatalog.of('just now')
          : AppCatalog.of(
              '{seconds} s ago',
            ).replaceAll('{seconds}', '${age.inSeconds}');
    }
    if (age.inHours < 1) {
      return AppCatalog.of(
        '{minutes} min ago',
      ).replaceAll('{minutes}', '${age.inMinutes}');
    }
    if (age.inDays < 1) {
      return AppCatalog.of(
        '{hours} h ago',
      ).replaceAll('{hours}', '${age.inHours}');
    }
    return age.inDays == 1
        ? AppCatalog.of('1 day ago')
        : AppCatalog.of(
            '{days} days ago',
          ).replaceAll('{days}', '${age.inDays}');
  }

  // Botón «Test».
  static String get providersTesting => AppCatalog.of('Testing…');
  static String providersTestWorking(int? latencyMs) => latencyMs == null
      ? AppCatalog.of('✓ Working')
      : AppCatalog.of(
          '✓ Working · {latency} ms',
        ).replaceAll('{latency}', '$latencyMs');
  static String providersTestFailed(String reason) =>
      AppCatalog.of('✕ Failed: {reason}').replaceAll('{reason}', reason);
  static String providersTestNotRun(String reason) =>
      AppCatalog.of('– Not run: {reason}').replaceAll('{reason}', reason);
  static String providersTestUnreachable({required bool isDesktop}) =>
      AppCatalog.of(
        "{symbol} Couldn't reach Melora",
      ).replaceAll('{symbol}', isDesktop ? '⚠' : '✕');
  static String providersTestForbidden({required bool isDesktop}) =>
      AppCatalog.of(
        "{symbol} Your account can't run tests",
      ).replaceAll('{symbol}', isDesktop ? '⚠' : '✕');
  static String providersLastChecked(String ago) =>
      AppCatalog.of('Last checked {ago}').replaceAll('{ago}', ago);
  static String get providersTestOncePerMinute =>
      AppCatalog.of('tested at most once a minute for the whole server');
  static String providersTestAgainMobile(int seconds) => AppCatalog.of(
    'Test again in {time}',
  ).replaceAll(
    '{time}',
    '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}',
  );
  static String providersTestAgainDesktop(int seconds) => AppCatalog.of(
    'Test again in {seconds} s',
  ).replaceAll('{seconds}', '$seconds');

  /// Motivo legible de un Test fallido (`reason` del servidor); `name` es el
  /// proveedor («Spotify», «YouTube», «Last.fm»).
  static String providerTestFailedReason(String? reason, String name) =>
      switch (reason) {
        'invalid_key' => AppCatalog.of('Last.fm rejected the key'),
        'bad_signature' => AppCatalog.of('Last.fm rejected the signature'),
        'suspended' => AppCatalog.of('Last.fm suspended this server'),
        'pro_required' => AppCatalog.of('Last.fm needs Last.fm Pro'),
        'labs_unavailable' => AppCatalog.of('ListenBrainz Labs is not responding'),
        'token_rejected' => AppCatalog.of('ListenBrainz rejected the token'),
        'rate_limited' => AppCatalog.of(
          '{name} rate limit',
        ).replaceAll('{name}', name),
        'timeout' => AppCatalog.of(
          "{name} didn't answer in time",
        ).replaceAll('{name}', name),
        'unreachable' => AppCatalog.of(
          "{name} couldn't be reached",
        ).replaceAll('{name}', name),
        'provider_changed' => AppCatalog.of(
          '{name} changed its page',
        ).replaceAll('{name}', name),
        'unexpected_response' => AppCatalog.of(
          '{name} sent an unexpected answer',
        ).replaceAll('{name}', name),
        _ => AppCatalog.of('Unknown problem'),
      };

  /// Motivo legible de un Test no ejecutado: el servidor no llamó al
  /// proveedor.
  static String providerTestNotRunReason(String? reason, String name) =>
      switch (reason) {
        'not_configured' => AppCatalog.of(
          "{name} isn't configured",
        ).replaceAll('{name}', name),
        'stopped' => AppCatalog.of(
          '{name} is stopped on this server',
        ).replaceAll('{name}', name),
        'breaker_open' => AppCatalog.of(
          '{name} is paused for this server',
        ).replaceAll('{name}', name),
        'brake_active' => AppCatalog.of('downloads are slowed down'),
        _ => AppCatalog.of(
          '{name} is not available right now',
        ).replaceAll('{name}', name),
      };

  static String get adminUserDisabled => AppCatalog.of('Disabled');
  static String get adminActionApplied => AppCatalog.of('Done');

  /// Cuando una operación no está permitida, se dice por qué. No se
  /// aplica a medias ni se calla.
  static String get adminActionForbidden => AppCatalog.of(
    'You do not have permission to do that to this user',
  );
  static String get adminActionNeedsOwner =>
      AppCatalog.of('An instance must always have exactly one active Owner');
  static String get adminActionNotFound =>
      AppCatalog.of('That user no longer exists');
  static String get adminInvitationValid => AppCatalog.of('Valid');
  static String get adminInvitationUsed => AppCatalog.of('Used');
  static String get adminInvitationRevoked => AppCatalog.of('Revoked');
  static String get adminInvitationExpired => AppCatalog.of('Expired');
  static String get adminStorageTracks => AppCatalog.of('Tracks');
  static String get adminStorageAlbums => AppCatalog.of('Albums');

  static String adminStorageBytes(int bytes) {
    final double gigabytes = bytes / (1000 * 1000 * 1000);
    if (gigabytes >= 1000) {
      return '${formatDecimal(gigabytes / 1000)} TB';
    }
    return '${gigabytes.round()} GB';
  }

  /// Espacio libre del servidor: por debajo de 1 GB se da en MB para no
  /// mostrar «0 GB» con espacio todavía disponible.
  static String serverFreeSpaceBytes(int bytes) {
    if (bytes >= 1000 * 1000 * 1000) {
      return adminStorageBytes(bytes);
    }
    return '${(bytes / (1000 * 1000)).round()} MB';
  }

  // ---------------------------------------------------------------------
  // 27-28. Track actions / Add to playlist.
  // ---------------------------------------------------------------------

  static String get trackActionsSheetTitle => AppCatalog.of('Track options');
  static String get addToPlaylistSheetTitle => AppCatalog.of('Add to playlist');
  static String get addToPlaylistCreateNew => AppCatalog.of('New playlist');

  /// Las playlists son privadas, y la hoja lo dice.
  static String get addToPlaylistSheetSubtitle => AppCatalog.of(
    'Your playlists are private. Nobody else on the server sees them.',
  );
  static String addToPlaylistRowSubtitle(int count) =>
      AppCatalog.of('{count} · private').replaceAll('{count}', '$count');
  static String addedToPlaylist(String name) =>
      AppCatalog.of('Added to {name}').replaceAll('{name}', name);
  static String get addToPlaylistFailed =>
      AppCatalog.of("Couldn't add the track to the playlist. Try again");

  /// Diálogo de duplicado. Textos de foros de Spotify, revisables.
  static String get addToPlaylistDuplicateTitle =>
      AppCatalog.of('Already added');
  static String addToPlaylistDuplicateBody(String name) =>
      AppCatalog.of(
        'This track is already in “{name}”.',
      ).replaceAll('{name}', name);
  static String get addToPlaylistAddAnyway => AppCatalog.of('Add anyway');
  static String get addToPlaylistDontAdd => AppCatalog.of("Don't add");

  // Confirmaciones y avisos del flujo de descarga.
  static String get downloadConfirmTitle =>
      AppCatalog.of('Download this track?');
  static String downloadConfirmMessage(String title) =>
      AppCatalog.of(
        '“{title}” is not on your server yet. Melora will download it so you '
        'can play it.',
      ).replaceAll('{title}', title);
  static String get downloadConfirmAction => AppCatalog.of('Download');

  /// Misma hoja cuando la acción de la fila es Try again (fila `failed`).
  static String get retryConfirmTitle =>
      AppCatalog.of('Try downloading again?');
  static String retryConfirmMessage(String title) =>
      AppCatalog.of(
        '“{title}” failed to download before. Melora will try to download it '
        'again.',
      ).replaceAll('{title}', title);
  static String get retryConfirmAction => actionRetryDownload;
  static String get downloadRequested =>
      AppCatalog.of('Added to your downloads');

  /// Toast al pedir una descarga, con el formato del prototipo
  /// ("Downloading · Thunderstruck"). Se dice "Requested" porque la
  /// pista puede quedar en cola y no empezar todavía.
  ///
  /// Solo es la verdad cuando `POST /me/downloads` respondió `created`. Las
  /// otras tres respuestas del servidor (`already_in_pool`, `joined`,
  /// `previous_failure_skipped`) tienen cada una su propio texto, más abajo,
  /// porque significan cosas distintas y decir "Requested" en las cuatro
  /// afirmaría una solicitud que no se hizo.
  static String downloadRequestedFor(String title) =>
      AppCatalog.of('Requested · {title}').replaceAll('{title}', title);

  /// Download externo: no dice si se creó o se unió.
  static String downloadStartedFor(String title) =>
      AppCatalog.of('Download started · {title}').replaceAll('{title}', title);

  /// `already_in_pool`: no hubo ninguna solicitud, la pista ya estaba.
  static String downloadAlreadyOnServer(String title) =>
      AppCatalog.of(
        '“{title}” is already on your server',
      ).replaceAll('{title}', title);

  /// `previous_failure_skipped`: el servidor no reintenta solo una descarga
  /// que ya le falló a este usuario. Sale cuando un Download sin reintento
  /// explícito se topa con ese fallo previo; el remedio es el Try again de la
  /// fila ([actionRetryDownload]), que este aviso no dispara por sí mismo.
  static String downloadPreviousFailureSkipped(String title) =>
      AppCatalog.of(
        '“{title}” failed before. Use “Try again” to retry it.',
      ).replaceAll('{title}', title);

  /// `403` de `POST /me/downloads`: mismo permiso que `downloads.request`
  /// retirado, mismo texto que [needsPickNotAllowed].
  static String get downloadNotAllowed => needsPickNotAllowed;

  // `404`: el servidor no reconoce ese `track_id` ahora mismo. No es lo
  // mismo que decir que la pista "ya no está" -- eso afirmaría un pasado
  // (existió y desapareció) que el cliente no conoce; el 404 solo dice que
  // este servidor no la reconoce (por ejemplo, un servidor al que
  // le faltan tablas).
  static String get downloadTrackNotFound =>
      AppCatalog.of("This server doesn't recognize that track.");

  /// `404` con `code: "api.route_not_found"`: la ruta no existe en este
  /// servidor. No es la pista -- es el servidor el que le falta algo --, así
  /// que el texto apunta ahí y no a "intenta de nuevo" ni a nada sobre la
  /// pista, para no repetir el malentendido de `downloadTrackNotFound`.
  static String get downloadServerOutdated => AppCatalog.of(
    "This server doesn't support downloads yet. It may need an update.",
  );
  static String get downloadIdentityNotConfirmed => AppCatalog.of(
    "This track's identity isn't confirmed yet. Try again in a moment.",
  );
  static String get downloadRequestInvalid =>
      AppCatalog.of("Melora couldn't process that download request.");
  static String get downloadQuotaExceeded => AppCatalog.of(
    'Too many downloads are active right now. Try again shortly.',
  );
  static String get downloadRequestFailed => AppCatalog.of(
    "Melora couldn't reach the server to request this download.",
  );

  // Download de un resultado externo: un texto
  // por código estable. Solo `externalDownloadServerUnavailable` y
  // `externalDownloadNetwork` hablan del servidor de Melora.
  static String get externalDownloadClickInFlight => AppCatalog.of(
    'Another download from search is still being set up. Try again in a '
    'moment.',
  );
  static String get externalDownloadDailyCap => AppCatalog.of(
    "You've reached today's limit for downloads from search results. Try "
    'again tomorrow.',
  );
  static String get externalDownloadTooManyActive => AppCatalog.of(
    'You already have too many downloads in progress. Try again when some '
    'finish.',
  );
  static String get externalDownloadRateLimited => AppCatalog.of(
    "You're downloading from search too fast. Wait a few seconds.",
  );
  static String get externalDownloadNotOfficial => AppCatalog.of(
    'Only official songs can be downloaded from search results. This one '
    "isn't.",
  );
  static String get externalDownloadNotAudio => AppCatalog.of(
    'Only the audio version of a song can be downloaded. This one is a '
    'music video.',
  );
  static String get externalDownloadDurationMissing => AppCatalog.of(
    "This result has no duration, so it can't be downloaded.",
  );
  static String get externalDownloadDetailsIncomplete => AppCatalog.of(
    "This result is missing its title or artist, so it can't be "
    'downloaded.',
  );
  static String get externalDownloadProviderUnavailable => AppCatalog.of(
    'The music provider is not responding right now. Try again shortly.',
  );
  static String get externalDownloadServerUnavailable =>
      AppCatalog.of('Your server is busy right now. Try again shortly.');
  static String get externalDownloadInvalidRequest =>
      AppCatalog.of("Melora couldn't process that download request.");
  static String get externalDownloadUnexpected => AppCatalog.of(
    'The server answered with something Melora did not understand.',
  );

  /// Toasts del corazón.
  static String get favAdded => AppCatalog.of('Added to your Liked Songs');
  static String get favRemoved => AppCatalog.of('Removed from Liked Songs');

  /// Los mismos toasts en el prototipo de escritorio, en minúsculas.
  static String get favAddedDesktop =>
      AppCatalog.of('Added to your liked songs');
  static String get favRemovedDesktop =>
      AppCatalog.of('Removed from liked songs');

  /// Nota de la tarjeta de estado de una lista.
  static String get detailPriorityNote => AppCatalog.of(
    'Tracks download in the order you see them. '
    'Tap a queued track to download it next.',
  );
  static String get downloadAllRequested => AppCatalog.of(
    'Missing tracks added to your '
    'downloads',
  );

  /// Toast de `nothing_missing`.
  static String get downloadAllNothingMissing =>
      AppCatalog.of('Everything here is already on your server');
  static String get downloadCancelled =>
      AppCatalog.of('Download request cancelled');

  // Aviso del tope diario en el álbum externo.
  static String get bulkDeferralTitle =>
      AppCatalog.of('Daily download limit');
  static String bulkDeferralMessage(int fitsToday, int later) {
    // El inglés es el mismo en los cuatro casos (también dice «1 songs»); el
    // español concuerda con cada número, así que cada caso lleva su frase.
    final String text = switch ((fitsToday == 1, later == 1)) {
      (true, true) => AppCatalog.of(
        '{fitsToday} songs will download now. The other {later} will start '
        'automatically as your daily limit frees up.',
        context: 'one one',
      ),
      (true, false) => AppCatalog.of(
        '{fitsToday} songs will download now. The other {later} will start '
        'automatically as your daily limit frees up.',
        context: 'one many',
      ),
      (false, true) => AppCatalog.of(
        '{fitsToday} songs will download now. The other {later} will start '
        'automatically as your daily limit frees up.',
        context: 'many one',
      ),
      (false, false) => AppCatalog.of(
        '{fitsToday} songs will download now. The other {later} will start '
        'automatically as your daily limit frees up.',
      ),
    };
    return AppCatalog.fill(text, {
      'fitsToday': '$fitsToday',
      'later': '$later',
    });
  }
  static String get bulkDeferralConfirm => AppCatalog.of('Download');

  /// Cuando `GET /me/downloads` no lista ninguna solicitud propia para esta
  /// pista: no hay nada que cancelar (ya terminó, falló, se canceló antes, o
  /// esa solicitud nunca llegó a existir para este usuario). Decirlo así, en
  /// vez de "cancelado", es lo que evita un toast que
  /// afirma más de lo que el servidor confirmó.
  static String get downloadCancelNothingToCancel =>
      AppCatalog.of("There's no active download of yours to cancel.");

  /// `403` de `POST .../cancel`: falta `downloads.manage.own`.
  static String get downloadCancelNotAllowed =>
      AppCatalog.of("You don't have permission to cancel downloads.");

  /// `404` con `code: "api.route_not_found"`: igual que
  /// [downloadServerOutdated], pero para la ruta de cancelar.
  static String get downloadCancelServerOutdated => AppCatalog.of(
    "This server doesn't support cancelling downloads yet. It may need an "
    'update.',
  );

  /// Cualquier otro fallo al cancelar -- de red, de `GET /me/downloads` al
  /// buscar el `job_id`, o una respuesta que no encaja con el contrato.
  /// Nunca dice "cancelado": nada se confirmó.
  static String get downloadCancelFailed => AppCatalog.of(
    "Melora couldn't reach the server to cancel this download.",
  );

  /// Si la pista ya se está descargando para este usuario, no se crea
  /// otra solicitud; solo se le enseña el progreso que ya existe.
  static String get downloadAlreadyInProgress =>
      AppCatalog.of('This track is already downloading');
  static String get toastPlayingNext => AppCatalog.of('Playing next');
  static String get toastAddedToQueue => AppCatalog.of('Added to queue');

  /// Aviso al terminar una descarga o un lote: `stAvailable · ‹x›` del
  /// prototipo.
  static String toastOnYourServer(String subject) =>
      AppCatalog.of('On your server · {subject}').replaceAll('{subject}', subject);

  /// Lote con fallos: «2 of 3 on your server · ‹lista›» (propuesta propia).
  static String toastBatchPartial(int available, int total, String subject) =>
      AppCatalog.fill(
        AppCatalog.of('{available} of {total} on your server · {subject}'),
        {'available': '$available', 'total': '$total', 'subject': subject},
      );

  /// Nombre de reserva de un lote cuya lista no está cargada.
  static String toastSongsCount(int count) =>
      (count == 1
              ? AppCatalog.of('{count} songs', context: 'one')
              : AppCatalog.of('{count} songs'))
          .replaceAll('{count}', '$count');
  static String get nothingToPlayYet => AppCatalog.of(
    'Nothing here is on your server yet. Download something first.',
  );

  /// El ticket de audio no llegó, o el motor no pudo cargar/
  /// reproducir la fuente tras reintentarlo una vez. Un mensaje genérico a
  /// propósito: no se promete un motivo que el cliente no
  /// puede distinguir todavía (ticket caducado, asset retirado, corte de
  /// red real).
  static String get playbackFailed => AppCatalog.of(
    "Melora couldn't play this track. Try again in a moment.",
  );

  // ---------------------------------------------------------------------
  // Genéricos.
  // ---------------------------------------------------------------------

  static String get cancel => AppCatalog.of('Cancel');
  static String get confirm => AppCatalog.of('Confirm');
  static String get retry => AppCatalog.of('Retry');
  static String get close => AppCatalog.of('Close');

  // ---------------------------------------------------------------------
  // Arranque, shells y navegación. Títulos de pantallas que
  // todavía no tienen uno propio más arriba, y textos de las pantallas de
  // relleno.
  // ---------------------------------------------------------------------

  static const String appName = 'Melora';

  // ---------------------------------------------------------------------
  // Shell de escritorio.
  // ---------------------------------------------------------------------

  static String get desktopBack => AppCatalog.of('Back (Alt+Left)');
  static String get desktopForward => AppCatalog.of('Forward (Alt+Right)');
  static String get desktopSearchHint =>
      AppCatalog.of('Search songs, artists, albums');
  static String get desktopClearSearch => AppCatalog.of('Clear search');
  static const String desktopSearchShortcut = 'Ctrl K';
  static String desktopDownloadsChip(int count) =>
      AppCatalog.of('{count} · downloads').replaceAll('{count}', '$count');
  static String get desktopYourPlaylists => AppCatalog.of('Your playlists');
  static String get desktopSidebarAdministration =>
      AppCatalog.of('Administration');
  static String get desktopSidebarDownloadQueue =>
      AppCatalog.of('Download queue');
  static String get desktopServerSideline =>
      AppCatalog.of('Library, downloads and history live on your server.');
  static String get desktopHidePanel => AppCatalog.of('Hide panel');
  static String get desktopFactAlbum => AppCatalog.of('Album');
  static String get desktopFactLength => AppCatalog.of('Length');
  static String get desktopFactFormat => AppCatalog.of('Format');
  static String get desktopFactQuality => AppCatalog.of('Quality');
  static String get desktopMute => AppCatalog.of('Mute');
  static String get desktopSettingsAccount => AppCatalog.of('Account');

  /// Línea bajo la barra de la pantalla de descargas: tamaño, velocidad y
  /// ETA, solo los que traiga el progreso; si no hay ninguno, el porcentaje, y
  /// `null` si tampoco hay porcentaje (quien llama enseña entonces el estado).
  static String? desktopDownloadRowMeta(DownloadProgress progress) {
    // Descargando con tamaño conocido, un dato ausente es "parada".
    final bool isMeasurable =
        progress.downloadedBytes != null &&
        progress.totalBytes != null &&
        progress.determinateFraction != null;
    final List<String> parts = <String>[
      if (progress.downloadedBytes != null && progress.totalBytes != null)
        downloadBarSizeLabel(
          downloadedBytes: progress.downloadedBytes!,
          totalBytes: progress.totalBytes!,
        ),
      if (progress.bytesPerSecond != null)
        downloadBarSpeedLabel(progress.bytesPerSecond!)
      else if (isMeasurable)
        downloadBarSpeedUnknown,
      if (progress.etaSeconds != null)
        downloadBarEtaLabel(progress.etaSeconds!)
      else if (isMeasurable)
        downloadBarEtaUnknown,
    ];
    if (parts.isNotEmpty) {
      return parts.join(downloadBarSegmentSeparator);
    }
    final double? percent = progress.determinateFraction;
    return percent == null ? null : '${(percent * 100).round()}%';
  }

  /// Línea bajo la barra de una fila que descarga: "4.2 / 10.4 MB ·
  /// 42%". Solo con los datos que trae el progreso; sin tamaño, solo el %.
  static String desktopDownloadMeta(DownloadProgress progress) {
    final double? fraction = progress.determinateFraction;
    final String percentLabel = fraction == null
        ? ''
        : '${(fraction * 100).round()}%';
    final int? downloaded = progress.downloadedBytes;
    final int? total = progress.totalBytes;
    if (downloaded == null || total == null) {
      return percentLabel;
    }
    final String done = formatDecimal(downloaded / 1000000);
    final String all = formatDecimal(total / 1000000);
    return fraction == null
        ? '$done / $all MB'
        : '$done / $all MB · $percentLabel';
  }

  static String get screenTitleAlbum => AppCatalog.of('Album');
  static String get screenTitleArtist => AppCatalog.of('Artist');
  static String get screenTitlePlaylist => AppCatalog.of('Playlist');
  static String get screenTitleMix => AppCatalog.of('Mix');
  static String get screenTitlePlayer => AppCatalog.of('Player');
  static String get screenTitleQueue => AppCatalog.of('Queue');
  static String get screenTitleEditPlaylist => AppCatalog.of('Edit playlist');

  /// Aviso visible en cada pantalla de relleno, para que
  /// quede claro que es andamiaje temporal y no la UI final.
  static String get scaffoldPlaceholderNotice => AppCatalog.of(
    'Scaffold screen — replaced by the real UI',
  );

  /// Enlace del panel "Now playing" de escritorio hacia la página del
  /// artista de la pista actual.
  static String get nowPlayingGoToArtist => AppCatalog.of('Go to artist');

  // ---- Duplicates ----
  static String get duplicatesTitle => AppCatalog.of('Duplicates');
  static String get duplicatesEntryNone =>
      AppCatalog.of('No duplicates found');
  static const String duplicatesEntryUnknown = '—';
  static String duplicatesEntrySub(int count) => count == 1
      ? AppCatalog.of('1 possible duplicate')
      : AppCatalog.of(
          '{count} possible duplicates',
        ).replaceAll('{count}', '$count');
  static String duplicatesCount(int count) => duplicatesEntrySub(count);
  static String get duplicatesLead => AppCatalog.of(
    'Melora proposes pairs that look like the same track or artist. '
    'Nothing is merged unless you confirm it.',
  );
  static String get duplicatesTabTracks => AppCatalog.of('Tracks');
  static String get duplicatesTabArtists => AppCatalog.of('Artists');
  static String get duplicatesMergeHistory => AppCatalog.of('Merge history');
  static String get duplicatesCompare => AppCatalog.of('Compare');
  static String get duplicatesNotDuplicate => AppCatalog.of('Not a duplicate');
  static String get duplicatesMoreActions => AppCatalog.of('More actions');
  static String get duplicatesEmptyTitle =>
      AppCatalog.of('No possible duplicates');
  static String get duplicatesEmptyHint => AppCatalog.of(
    'Melora proposes pairs with the same title, artist and a similar length.',
  );
  static String get duplicatesLoadFailedTitle =>
      AppCatalog.of("Couldn't load the list.");
  static String get duplicatesLoadFailedBody => AppCatalog.of(
    ' Check your connection and try again. Nothing was changed.',
  );
  static String get duplicatesTryAgain => AppCatalog.of('Try again');
  static String get duplicatesLoading =>
      AppCatalog.of('Loading possible duplicates');
  static String get duplicatesDismissedToast =>
      AppCatalog.of('Marked as not a duplicate');
  static String get duplicatesUndo => AppCatalog.of('Undo');
  static String get duplicatesPairChangedTitle =>
      AppCatalog.of('This pair changed.');
  static String get duplicatesPairChangedBody =>
      AppCatalog.of(' Refresh the list.');
  static String get duplicatesRefresh => AppCatalog.of('Refresh');
  static String get duplicatesDismissFailed => AppCatalog.of(
    "Couldn't mark this pair as not a duplicate. Nothing was changed.",
  );
  static String get duplicatesUndoFailed => AppCatalog.of(
    "Couldn't undo. This pair is still marked as not a duplicate.",
  );
  static String get duplicatesPairChangedRow =>
      AppCatalog.of('This pair changed.');
  // Escritorio.
  static String get duplicatesPairUnavailable =>
      AppCatalog.of('Pair no longer available');
  static String get duplicatesRefreshTheList =>
      AppCatalog.of('Refresh the list');
  static String get duplicatesColumnTrackA => AppCatalog.of('Track A');
  static String get duplicatesColumnTrackB => AppCatalog.of('Track B');
  static String get duplicatesColumnWhy => AppCatalog.of('Why proposed');
  static String get duplicatesColumnPairs => AppCatalog.of('Pairs');
  static String get duplicatesLoadFailedDesktop =>
      AppCatalog.of("Couldn't load duplicates");
  static String get duplicatesLeaving => AppCatalog.of('leaving the list…');
  static String duplicatesSignal(int deltaMs) {
    final int seconds = (deltaMs.abs() / 1000).round();
    final String duration =
        '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}';
    return AppCatalog.of(
      'Same title · same artist · Δ {delta}',
    ).replaceAll('{delta}', duration);
  }

  // Pestaña Artists.
  static String get duplicatesArtistsSubtitle => AppCatalog.of('2 artists');
  // Escritorio: columnas y el recuento de cada lado.
  static String get duplicatesColumnArtistA => AppCatalog.of('Artist A');
  static String get duplicatesColumnArtistB => AppCatalog.of('Artist B');
  static String duplicatesArtistTrackCount(int count) => count == 1
      ? AppCatalog.of('1 track')
      : AppCatalog.of('{count} tracks').replaceAll('{count}', '$count');
  static String get duplicatesEmptyHintArtists => AppCatalog.of(
    'Melora proposes artists with the same name or the same MusicBrainz ID.',
  );
  // Maqueta 06e, literal.
  static String get duplicatesForbiddenTitle =>
      AppCatalog.of("You don't have permission to correct the catalog.");
  static String get duplicatesForbiddenBody =>
      AppCatalog.of(' Ask the Owner to give you access.');

  /// «Same name», «Same MusicBrainz ID» o las dos con « · », como la señal de
  /// pistas. Sin ninguna señal conocida devuelve vacío y no se pinta la píldora.
  /// Un caso por clave: el español no puede componerse capitalizando.
  static String duplicatesArtistSignal({
    required bool hasSameName,
    required bool hasSameMbid,
  }) {
    if (hasSameName && hasSameMbid) {
      return AppCatalog.of('Same name · same MusicBrainz ID');
    }
    if (hasSameName) {
      return AppCatalog.of('Same name');
    }
    if (hasSameMbid) {
      return AppCatalog.of('Same MusicBrainz ID');
    }
    return '';
  }

  // Merge: comparar, confirmar y errores.
  static String get mergeCompareTitle => AppCatalog.of('Compare');
  static String get mergeCompareLead => AppCatalog.of(
    'Catalog data only. Pick the one to keep; the other is merged into it.',
  );
  static String get mergeKeeps => AppCatalog.of('Keeps');
  static String get mergeWillBeMerged => AppCatalog.of('Will be merged');
  static String get mergeKeepThisOne => AppCatalog.of('Keep this one');
  static String get mergeAction => AppCatalog.of('Merge');
  static String get mergeMerging => AppCatalog.of('Merging…');
  static String get mergeCancel => AppCatalog.of('Cancel');
  static String get mergeLength => AppCatalog.of('Length');
  static String get mergeVersion => AppCatalog.of('Version');
  static String get mergeExplicitness => AppCatalog.of('Content');
  static String get mergeAlbum => AppCatalog.of('Album');
  static String get mergeRecording => AppCatalog.of('Recording');
  static String get mergeAudio => AppCatalog.of('Audio');
  static String get mergeAdded => AppCatalog.of('Added');
  static String get mergeNoAlbum => AppCatalog.of('No album');
  static String get mergeNoRecording => AppCatalog.of('No recording');
  static String get mergeAudioAvailable => AppCatalog.of('Audio available');
  static String get mergeAudioNone => AppCatalog.of('No audio');
  static String get mergeAudioDownloading => AppCatalog.of('Downloading…');
  static String get mergeExplicit => AppCatalog.of('Explicit');
  static String get mergeClean => AppCatalog.of('Clean');
  static String get mergeLoading => AppCatalog.of('Loading the comparison');
  static String get mergeLoadFailedTitle =>
      AppCatalog.of("Couldn't load the comparison.");
  static String get mergeLoadFailedBody =>
      AppCatalog.of(' Nothing was changed.');
  static String mergeDurationDiffers(String delta) =>
      AppCatalog.of('Length differs by {delta}.').replaceAll('{delta}', delta);
  static String get mergeDurationDiffersTail =>
      AppCatalog.of(' These may be different versions.');
  static String get mergeVariantDiffers =>
      AppCatalog.of('Different version tags.');
  static String mergeFeat(String artist, List<String> featured) =>
      featured.isEmpty ? artist : '$artist feat. ${featured.join(', ')}';
  static String mergeRecordingValue(String videoId) => 'YouTube · $videoId';

  // Comparar artistas.
  static const String mergeArtistYoutube = 'YouTube Music';
  static const String mergeArtistMusicBrainz = 'MusicBrainz';
  static String get mergeArtistInCatalog => AppCatalog.of('In the catalog');
  static String get mergeArtistNoYoutube =>
      AppCatalog.of('No YouTube Music link');
  static String get mergeArtistNoMusicBrainz =>
      AppCatalog.of('No MusicBrainz ID');
  static String get mergeArtistBlockedBanner => AppCatalog.of(
    'These artists have different MusicBrainz IDs, so they are different '
    'artists.',
  );
  static String _trackCountPhrase(int tracks) => tracks == 1
      ? AppCatalog.of('1 track')
      : AppCatalog.of('{count} tracks').replaceAll('{count}', '$tracks');
  static String mergeArtistCounts(int tracks, int albums) {
    final String albumsPhrase = albums == 1
        ? AppCatalog.of('1 album')
        : AppCatalog.of('{count} albums').replaceAll('{count}', '$albums');
    return '${_trackCountPhrase(tracks)} · $albumsPhrase';
  }
  static String mergeArtistDate(DateTime at) =>
      '${at.day} ${shortMonth(at)} ${at.year}';

  // Confirmar el merge de artistas.
  static String get mergeArtistSheetTitle =>
      AppCatalog.of('Merge these artists?');
  static String get mergeArtistSheetBodyTail => AppCatalog.of(
    ' Likes, follows and other listener data move to the one that stays.'
    " Nobody's data is shown to you.",
  );
  static String mergeArtistSideSummary({
    required bool hasMusicBrainz,
    required bool hasYoutube,
    required int tracks,
  }) {
    final String links = switch ((hasMusicBrainz, hasYoutube)) {
      (true, true) => AppCatalog.of('MusicBrainz and YouTube Music links'),
      (true, false) => AppCatalog.of('MusicBrainz link'),
      (false, true) => AppCatalog.of('YouTube Music link'),
      (false, false) => AppCatalog.of('no links'),
    };
    return '$links, ${_trackCountPhrase(tracks)}';
  }

  static String get mergeArtistBusyTitle =>
      AppCatalog.of('Melora is busy with these artists.');
  static String mergeArtistDoneToast(String name) =>
      AppCatalog.of('Merged into «{name}»').replaceAll('{name}', name);

  static String get mergeSheetTitle => AppCatalog.of('Merge these tracks?');
  static String get mergeSheetBodyTail => AppCatalog.of(
    ' Likes, playlists and other listener data move to the one that stays.'
    " Nobody's data is shown to you.",
  );
  static String get mergeWithAudio => AppCatalog.of('with audio');
  static String get mergeWithoutAudio => AppCatalog.of('no audio');
  static String get mergeDownloadingAudio => AppCatalog.of('downloading');
  static String get mergeKeepsAudio =>
      AppCatalog.of('The kept track keeps its audio.');
  static String get mergeTakesAudio =>
      AppCatalog.of('The kept track takes the audio of the other one.');
  static String get mergeNeitherAudio =>
      AppCatalog.of('Neither track has audio.');
  static String get mergeDownloadCancelledHead =>
      AppCatalog.of('The download of ');
  static String get mergeDownloadCancelledTail =>
      AppCatalog.of(' will be cancelled.');
  static String get mergeUndoNote => AppCatalog.of(
    'You can undo this from Merge history. Changes listeners make after the '
    'merge are kept.',
  );
  static String get mergeUndoNoteCancelled => AppCatalog.of(
    'You can undo this from Merge history. A cancelled download is not '
    'restarted, and changes listeners make after the merge are kept.',
  );
  static String get mergeReasonLabel => AppCatalog.of('Reason (optional)');
  static String get mergeReasonHint =>
      AppCatalog.of('Why are you merging these?');
  static String get mergeReasonPrivacy =>
      AppCatalog.of("Please don't write personal data.");
  static String get mergeReasonTooLong =>
      AppCatalog.of("The reason can't be longer than 500 characters.");
  static String mergeReasonCount(int length) => '$length / 500';
  static String get mergeStaleTitle =>
      AppCatalog.of('This pair changed while you were looking.');
  static String get mergeStaleBody => AppCatalog.of(' Refresh.');
  static String get mergeBusyTitle =>
      AppCatalog.of('Melora is busy with these tracks.');
  static String get mergeBusyBody => AppCatalog.of(' Try again in a moment.');
  static String get mergeFailedTitle => AppCatalog.of("Couldn't merge.");
  static String get mergeFailedBody => AppCatalog.of(' Nothing was changed.');
  static String mergeDoneToast(String title) =>
      AppCatalog.of('Merged into {title}').replaceAll('{title}', title);
  static String get mergeToastUndo => AppCatalog.of('Undo');
  static String get mergeToastUndoing => AppCatalog.of('Undoing the merge…');
  static String get mergeToastUndone => AppCatalog.of('Merge undone');

  // Registro de merges.
  static String get mergeHistoryTitle => AppCatalog.of('Merge history');
  static String get mergeHistoryLoading =>
      AppCatalog.of('Loading the merge history');
  static String get mergeHistoryEmptyTitle => AppCatalog.of('No merges yet');
  static String get mergeHistoryEmptyHint => AppCatalog.of(
    'Merges you confirm will be listed here so you can undo them.',
  );
  static String get mergeHistoryLoadFailedTitle =>
      AppCatalog.of("Couldn't load the merge history.");
  static String get mergeHistoryLoadFailedBody =>
      AppCatalog.of(' Nothing was changed.');
  static String get mergeHistoryMerged => AppCatalog.of('Merged');
  static String get mergeHistoryUndoMerge => AppCatalog.of('Undo merge');
  static String get mergeHistoryUndoing => AppCatalog.of('Undoing…');
  static String get mergeHistoryPairBack =>
      AppCatalog.of('The pair is back in Duplicates.');
  static String mergeHistoryRowTitle(String absorbed, String survivor) =>
      '$absorbed → $survivor';
  static String mergeHistoryMeta(DateTime mergedAt, String actor) =>
      '${_historyDate(mergedAt)} · $actor';
  static String mergeHistoryUndone(DateTime undoneAt, DateTime now) {
    final DateTime local = undoneAt.toLocal();
    final DateTime today = now.toLocal();
    final bool isToday =
        local.year == today.year &&
        local.month == today.month &&
        local.day == today.day;
    return isToday
        ? AppCatalog.of('Undone today')
        : AppCatalog.fill(AppCatalog.of('Undone {day} {month}'), {
            'day': '${local.day}',
            'month': shortMonth(local),
          });
  }

  static String _historyDate(DateTime date) {
    final DateTime local = date.toLocal();
    final String hour = local.hour.toString().padLeft(2, '0');
    final String minute = local.minute.toString().padLeft(2, '0');
    return '${local.day} ${shortMonth(local)} ${local.year}, $hour:$minute';
  }

  /// La razón de un registro que ya no se puede deshacer, a partir de lo que
  /// dice el servidor (`undo_blocked_by` del listado o `reason` del `409`).
  static String mergeUndoBlockedReason(MergeUndoBlock reason, String title) =>
      switch (reason) {
        MergeUndoBlock.laterMerge =>
          AppCatalog.of(
            'Undo the later merge into «{title}» first',
          ).replaceAll('{title}', title),
        MergeUndoBlock.audioChanged =>
          AppCatalog.of(
            '«{title}» has new audio since the merge',
          ).replaceAll('{title}', title),
        MergeUndoBlock.alreadyUndone => AppCatalog.of(
          'This merge was already undone',
        ),
        MergeUndoBlock.unknown => AppCatalog.of(
          "This merge can't be undone right now",
        ),
      };

  /// El `409` de «Undo merge»: la razón que acaba de dar el servidor.
  static String mergeUndoBlockedNow(MergeUndoBlock reason, String title) =>
      AppCatalog.of(
        "Couldn't undo: {reason}.",
      ).replaceAll('{reason}', mergeUndoBlockedReason(reason, title));
  static String get mergeUndoBusy =>
      AppCatalog.of('Melora is busy with these tracks.') +
      AppCatalog.of(' Try again in a moment.');
  static String get mergeUndoGone =>
      AppCatalog.of("Couldn't undo: this merge no longer exists.");
  static String get mergeUndoFailed =>
      AppCatalog.of("Couldn't undo. Nothing was changed.");

  /// Historial de artistas: no hay audio que cambie, así que `audioChanged`
  /// no puede salir del servidor. Si llegara, cae en el texto genérico de
  /// «unknown» y nunca habla de audio.
  static String artistMergeUndoBlockedReason(
    MergeUndoBlock reason,
    String name,
  ) => switch (reason) {
    MergeUndoBlock.laterMerge =>
      AppCatalog.of(
        'Undo the later merge into «{name}» first',
      ).replaceAll('{name}', name),
    MergeUndoBlock.alreadyUndone => AppCatalog.of(
      'This merge was already undone',
    ),
    MergeUndoBlock.audioChanged ||
    MergeUndoBlock.unknown => AppCatalog.of(
      "This merge can't be undone right now",
    ),
  };
  static String artistMergeUndoBlockedNow(MergeUndoBlock reason, String name) =>
      AppCatalog.of(
        "Couldn't undo: {reason}.",
      ).replaceAll('{reason}', artistMergeUndoBlockedReason(reason, name));
  static String get artistMergeUndoBusy =>
      AppCatalog.of('Melora is busy with these artists.') +
      AppCatalog.of(' Try again in a moment.');

  // Escritorio: donde la
  // maqueta de escritorio dice otra cosa que la móvil, manda la de escritorio.
  static String mergeShortDate(DateTime date) {
    final DateTime local = date.toLocal();
    return '${local.day} ${shortMonth(local)} ${local.year}';
  }

  static String mergeHistoryWhen(DateTime date) => _historyDate(date);
  static String get mergeDuration => AppCatalog.of('Duration');
  static String get mergeVideo => AppCatalog.of('Video');
  static String mergeVideoValue(String videoId) =>
      AppCatalog.of('Video: {id}').replaceAll('{id}', videoId);
  static String mergeAddedOn(String date) =>
      AppCatalog.of('Added {date}').replaceAll('{date}', date);
  static String get mergeKeepsChip => AppCatalog.of('✓ Keeps');
  static String mergeDesktopDurationDiffers(String delta) => AppCatalog.of(
    '⚠ Duration differs by {delta}.',
  ).replaceAll('{delta}', delta);
  static String get mergeDesktopVariantDiffers =>
      AppCatalog.of('⚠ Different version tags');
  static String get mergeDesktopCheckRecording =>
      AppCatalog.of(' — check it is the same recording before merging.');
  static String mergeDialogSide(String title, String added, String audio) =>
      AppCatalog.fill(AppCatalog.of('«{title}» (added {added}, {audio})'), {
        'title': title,
        'added': added,
        'audio': audio,
      });
  static String get mergeDialogWillBeMergedInto =>
      AppCatalog.of(' will be merged into ');
  static String get mergeDesktopDownloadCancelled => AppCatalog.of(
    '⚠ The download of the track that is merged will be cancelled.',
  );
  static String get mergeDesktopReasonHint =>
      AppCatalog.of('Why are you merging these two?');
  static String get mergeDesktopReasonPrivacy =>
      AppCatalog.of("Up to 500 characters. Don't write personal data.");
  static String get mergeCouldntMerge => AppCatalog.of("Couldn't merge");
  static String get mergeStaleBanner =>
      AppCatalog.of('This pair changed while you were looking. Refresh.');
  static String get mergeHistoryBreadcrumbDuplicates =>
      AppCatalog.of('Duplicates ›');
  static String get mergeHistoryColMerge =>
      AppCatalog.of('Merge', context: 'column');
  static String get mergeHistoryColWhen => AppCatalog.of('When');
  static String get mergeHistoryColBy => AppCatalog.of('By');
  static String get mergeHistoryColStatus => AppCatalog.of('Status');
  static String get mergeHistoryMergedChip => AppCatalog.of('✓ Merged');
  static String mergeHistoryUndoneChip(DateTime undoneAt) =>
      AppCatalog.of(
        '↶ Undone {date}',
      ).replaceAll('{date}', mergeShortDate(undoneAt));
  static String mergeHistoryKindTrack(String artist) =>
      AppCatalog.of('Track · {artist}').replaceAll('{artist}', artist);
  static String get mergeHistoryKindArtist => AppCatalog.of('Artist');
  static String get mergeHistoryPairBackDesktop =>
      AppCatalog.of('The pair is back in the list');
  static String get mergeHistoryLoadFailedDesktop =>
      AppCatalog.of("Couldn't load the merge history");

  // Comparar artistas en escritorio.
  static const String mergeDesktopArtistMusicBrainz = 'MusicBrainz ID';
  static String get mergeDesktopArtistInCatalogue =>
      AppCatalog.of('In the catalogue');
  static String get mergeDesktopArtistBlockedBanner => AppCatalog.of(
    'These artists have different MusicBrainz IDs, so they are different '
    'artists',
  );
  static String mergeDesktopArtistSideSummary({
    required bool hasMusicBrainz,
    required bool hasYoutube,
    required int tracks,
  }) {
    final String links = switch ((hasMusicBrainz, hasYoutube)) {
      (true, true) => AppCatalog.of('MusicBrainz and YouTube Music links'),
      (true, false) => AppCatalog.of('MusicBrainz link'),
      (false, true) => AppCatalog.of('YouTube Music link'),
      (false, false) => AppCatalog.of('no links'),
    };
    return '${_trackCountPhrase(tracks)}, $links';
  }
}
