/// Controlador de sesión: conexión al servidor, autenticación y
/// dispositivos activos (`m0-client-architecture.md` §6, bloque B3a).
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico. Sin
/// `StateNotifier` ni `StateProvider` (legacy en 3.x).
library;

import 'dart:async';

import 'package:flutter/foundation.dart' show debugPrint;
import 'package:flutter/painting.dart' show PaintingBinding;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/layout_resolver.dart';
import '../app/routing/desktop_history.dart';
import '../data/api/auth_repository.dart';
import '../data/api/bootstrap_response.dart';
import '../data/api/bootstrap_result.dart';
import '../data/api/handshake_repository.dart';
import '../data/api/handshake_response.dart';
import '../data/api/handshake_result.dart';
import '../data/api/client_version.dart';
import '../data/api/login_result.dart';
import '../data/api/register_result.dart';
import '../data/api/refresh_response.dart';
import '../data/api/refresh_result.dart';
import '../data/api/session_interceptor.dart';
import '../data/api/session_list_response.dart';
import '../data/api/session_management_result.dart';
import '../data/auth/device_id.dart';
import '../data/auth/token_store.dart';
import '../domain/auth_tokens.dart';
import '../domain/semver.dart';
import '../domain/session.dart';
import '../domain/user.dart';
import '../mock/mock_users.dart' as mock_users;
import '../playback/media_session/media_session_providers.dart';
import 'listen_outbox.dart' show listenOutboxProvider;
import '../ui/strings/app_strings.dart';
import 'admin_audit.dart' show adminAuditProvider;
import 'admin_downloads_queue.dart'
    show adminDownloadsQueueLiveProvider, adminDownloadsQueueProvider;
import 'admin_users.dart'
    show
        adminInvitationsProvider,
        adminUserDetailProvider,
        adminUsersProvider,
        otherUserAvatarBytesProvider;
import 'own_avatar.dart' show ownAvatarBytesProvider;
import 'artwork_providers.dart';
import 'artwork_realtime_sync.dart';
import 'artwork_store.dart';
import 'artwork_ticket_renewer.dart';
import 'session_ending.dart';
import 'download_sync_store.dart';
import 'realtime_channel_controller.dart';
import 'server_downloads_controller.dart';
import 'external_download_controller.dart';
import 'followed_artists_controller.dart';
import 'followed_artists_view.dart';
import 'import_controller.dart';
import 'lastfm_controller.dart';
import 'library_saves_controller.dart';
import 'liked_songs_controller.dart';
import 'liked_view_sort.dart';
import 'needs_pick_controller.dart';
import 'playlists_controller.dart';
import 'playlist_view_sort.dart';
import 'playback_controller.dart';
import 'preferences_controller.dart';
import 'private_session_controller.dart';
import 'mixes_providers.dart';
import 'queue_controller.dart';
import 'real_audio_playback_provider.dart';
import 'saved_albums_controller.dart';
import 'saved_albums_view.dart';
import 'search_query_controller.dart';
import 'toast_controller.dart';
import 'ui_flags_controller.dart';

/// Estado inmutable de la sesión. Ninguna pantalla lo muta directamente:
/// solo [SessionController] reemplaza el estado entero.
class SessionState {
  const SessionState({
    required this.phase,
    this.server,
    this.user,
    required this.permissions,
    this.security,
    required this.rememberDevice,
    this.errorMessage,
    this.noticeMessage,
    required this.activeSessions,
    this.tokens,
    this.forgetFailed = false,
    this.storedSessionUnreadable = false,
  });

  /// Estado inicial: sin servidor, sin usuario, sin sesiones activas.
  const SessionState.initial()
    : phase = ConnectionPhase.disconnected,
      server = null,
      user = null,
      permissions = const <Permission>{},
      security = null,
      rememberDevice = false,
      errorMessage = null,
      noticeMessage = null,
      activeSessions = const <Session>[],
      tokens = null,
      forgetFailed = false,
      storedSessionUnreadable = false;

  final ConnectionPhase phase;
  final ServerInfo? server;
  final User? user;
  final Set<Permission> permissions;
  final ConnectionSecurity? security;
  final bool rememberDevice;
  final String? errorMessage;

  /// Aviso informativo para el login que no es un fallo (hoy: «cuenta creada,
  /// inicia sesión» tras registrar sin sesión). Va aparte de [errorMessage]
  /// para que el login no lo pinte con campos en rojo. Lo borra el siguiente
  /// `signIn` y cualquier estado reconstruido a mano.
  final String? noticeMessage;
  final List<Session> activeSessions;

  /// El access token de M3, **solo en memoria** (`docs/specifications/
  /// m3-login.md` §6.3): nadie fuera de este estado lo persiste. `null`
  /// mientras no haya sesión iniciada contra el servidor real.
  final AuthTokens? tokens;

  /// El almacén no pudo borrar la credencial guardada al salir (M29 F4,
  /// ADR-0017). Solo `signOut`, `revokeAllSessions` y `changeServer` lo ponen.
  /// `copyWith` no lo conserva a propósito: desaparece en el siguiente estado
  /// que no lo pida expresamente (connect o login).
  final bool forgetFailed;

  /// Al arrancar, el almacén seguro no contestó en todos los plazos: **no se
  /// sabe** si hay sesión guardada, y no se ha borrado nada. La pantalla de
  /// conexión lo dice y ofrece reintentar, en vez de presentarse como si el
  /// usuario no hubiera entrado nunca. Como [forgetFailed], `copyWith` no lo
  /// conserva: desaparece con el siguiente estado que no lo pida.
  final bool storedSessionUnreadable;

  /// Copia con reemplazo parcial. Como `phase`, `permissions`,
  /// `rememberDevice` y `activeSessions` no son nulos, `??` basta. Para
  /// limpiar `server`, `user`, `security` o `errorMessage` a `null` (por
  /// ejemplo en `signOut`), los métodos del controlador construyen un
  /// [SessionState] nuevo directamente en vez de usar este `copyWith`.
  SessionState copyWith({
    ConnectionPhase? phase,
    ServerInfo? server,
    User? user,
    Set<Permission>? permissions,
    ConnectionSecurity? security,
    bool? rememberDevice,
    String? errorMessage,
    String? noticeMessage,
    List<Session>? activeSessions,
    AuthTokens? tokens,
  }) {
    return SessionState(
      phase: phase ?? this.phase,
      server: server ?? this.server,
      user: user ?? this.user,
      permissions: permissions ?? this.permissions,
      security: security ?? this.security,
      rememberDevice: rememberDevice ?? this.rememberDevice,
      errorMessage: errorMessage ?? this.errorMessage,
      noticeMessage: noticeMessage ?? this.noticeMessage,
      activeSessions: activeSessions ?? this.activeSessions,
      tokens: tokens ?? this.tokens,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is SessionState &&
        other.phase == phase &&
        other.server == server &&
        other.user == user &&
        _setEquals(other.permissions, permissions) &&
        other.security == security &&
        other.rememberDevice == rememberDevice &&
        other.errorMessage == errorMessage &&
        other.noticeMessage == noticeMessage &&
        _listEquals(other.activeSessions, activeSessions) &&
        other.tokens == tokens &&
        other.forgetFailed == forgetFailed;
  }

  @override
  int get hashCode => Object.hash(
    phase,
    server,
    user,
    Object.hashAllUnordered(permissions),
    security,
    rememberDevice,
    errorMessage,
    noticeMessage,
    Object.hashAll(activeSessions),
    tokens,
    forgetFailed,
  );

  @override
  String toString() => 'SessionState(phase: $phase, user: ${user?.username})';
}

/// Versión de producto mostrada tras autenticar (`D-23`: no forma parte del
/// handshake público, solo se conoce ya con sesión). Coincide con
/// `m0-client-architecture.md` §7 ("Servidor: music.melora.io, v1.6.2").
///
/// Nota para el owner: `mock/mock_users.dart` documenta en su cabecera que
/// `ServerInfo` "no tiene campo propio" para esto, pero `domain/session.dart`
/// sí declara `ServerInfo.serverVersion` (nullable, para justo este caso).
/// Ese comentario del mock parece desactualizado respecto al dominio
/// actual; este controlador usa el campo que sí existe.
const String _demoServerProductVersion = '1.6.2';

/// Tope del `logout` de `signOut` y `changeServer` (D-297): el servidor puede
/// no responder, y salir no debe esperarlo más que esto.
const Duration _logoutTimeout = Duration(seconds: 2);

/// Controlador de conexión + autenticación.
///
/// [connect] habla de verdad con el servidor por el handshake público
/// (`GET /api/v1/server`, `docs/specifications/m2-handshake.md` §2) y mapea
/// la respuesta a la máquina de estados aprobada según la tabla de §3.2:
///
/// | Situación | Fase resultante |
/// |---|---|
/// | 200, `product_id == "melora"`, versión del cliente ≥ mínima, mayor de API soportada | `authRequired` (o `serverOk` si el servidor no exige autenticación) |
/// | 200 pero `product_id` distinto, o el cuerpo no es un handshake | `serverError` |
/// | 200 y versión del cliente < mínima, o `api_version` no soportada, o `426 client.too_old` | `incompatible` |
/// | No resuelve, no conecta, TLS inválido, tiempo de espera, 5xx, o `429` | `serverError` |
///
/// Si [detectSecurity] resuelve `httpRemoteRejected` (`D-48`), la conexión
/// **no se establece** en absoluto: la fase vuelve a `disconnected` con
/// `errorMessage`, sin llegar a hacer ninguna petición. No existe ninguna
/// opción de ignorar certificados ni de continuar de todos modos.
class SessionController extends Notifier<SessionState>
    implements SessionAuthenticator {
  /// El refresh token de la sesión viva, con o sin "Remember this device"
  /// (`docs/specifications/m4-sessions.md` §8.3): sin "recordar" vive solo aquí
  /// y se pierde al cerrar la app; con "recordar" también está en el almacén,
  /// pero la memoria manda (el almacén puede estar caído o con la escritura en
  /// vuelo). Nunca en `SessionState` -- para que ni `toString()` ni `==`
  /// puedan volcarlo.
  String? _inMemoryRefreshToken;

  /// Sube cada vez que se borra el estado de quien estaba dentro (cierre de
  /// sesión, muerte de sesión, cambio de servidor, `connect`) **y** cada vez
  /// que se instalan los tokens de una sesión nueva (`signIn`, `resume`). El
  /// interceptor la estampa en cada petición para que un `401` tardío de un
  /// usuario no actúe sobre la sesión del siguiente, ni una petición lanzada
  /// sin sesión sobre la que entra después. La rotación de tokens del mismo
  /// usuario (`onTokensRefreshed`) no la toca.
  int _sessionEpoch = 0;

  @override
  SessionState build() {
    _installSessionInterceptor();
    return const SessionState.initial();
  }

  /// M4 paso 8: conecta `SessionInterceptor` al `Dio` de sesión
  /// (`sessionDioProvider`, `data/api/auth_repository.dart`) -- **nunca** al
  /// de login (`loginDioProvider`), que es justo la separación que evita que
  /// un `401 auth.invalid_credentials` de una contraseña equivocada dispare
  /// `onSessionEnded()` (paso 7 lo dejó pendiente a propósito). Vive en
  /// `build()`, que Riverpod llama una sola vez por contenedor.
  SessionInterceptor? _interceptor;

  /// Renueva el par de tokens ahora, por el mismo camino compartido que los
  /// `401` (un solo `POST /auth/refresh` aunque coincidan). `true` si hay
  /// token nuevo; `false` si la sesion termino o el servidor no respondio.
  Future<bool> refreshAccessToken() async {
    final SessionInterceptor? interceptor = _interceptor;
    if (interceptor == null) {
      return false;
    }
    return await interceptor.refreshNow() is RefreshSuccess;
  }

  void _installSessionInterceptor() {
    final dio = ref.read(sessionDioProvider);
    final SessionInterceptor interceptor = SessionInterceptor(
      dio: dio,
      authenticator: this,
      authRepository: ref.read(authRepositoryProvider),
      currentServerUrl: () => state.server?.url ?? '',
      sessionEpoch: () => _sessionEpoch,
    );
    _interceptor = interceptor;
    dio.interceptors.add(interceptor);
    // El `Dio` sobrevive al notifier: si alguien invalida este provider, sin
    // esta retirada se acumularía un segundo interceptor sobre el mismo
    // cliente y cada `401` produciría dos refrescos -- exactamente lo que
    // R-C1 existe para impedir, saltándoselo por fuera. Hoy nadie lo
    // invalida; el día que alguien lo haga, no debería tener que acordarse
    // de esto.
    ref.onDispose(() {
      _interceptor = null;
      dio.interceptors.remove(interceptor);
    });
  }

  // ---------------------------------------------------------------------
  // SessionAuthenticator (`data/api/session_interceptor.dart`): lo que
  // `SessionInterceptor` necesita de quien posee la sesión.
  // ---------------------------------------------------------------------

  @override
  String? get accessToken => state.tokens?.accessToken;

  /// Usuario de la sesión, legible sin `ref` para quien ya no está montado.
  String? get signedInUserId => state.user?.id;

  @override
  Future<String?> currentRefreshToken() async {
    // La memoria manda: contiene el token más reciente aunque el almacén esté
    // caído o la escritura siga en vuelo, así que un refresco concurrente nunca
    // lee uno gastado.
    // Sin tokens no hay sesión que renovar: tras `connect` a otro servidor el
    // token del anterior no puede salir en un cuerpo hacia éste.
    if (state.tokens == null) {
      return null;
    }
    final String? inMemory = _inMemoryRefreshToken;
    if (inMemory != null) {
      return inMemory;
    }
    // Defensa: con tokens puestos la memoria ya suele tener el token; esta
    // rama solo se alcanza si se vació y el almacén conserva la credencial.
    if (state.rememberDevice) {
      return ref.read(tokenStoreProvider).readRefreshToken();
    }
    return null;
  }

  @override
  Future<void> onTokensRefreshed(RefreshResponse tokens) async {
    state = state.copyWith(
      tokens: AuthTokens(
        accessToken: tokens.accessToken,
        expiresIn: Duration(seconds: tokens.expiresInSeconds),
        sessionId: tokens.sessionId,
      ),
    );
    // CF-15: la memoria se actualiza siempre. Si la bandera quedara puesta con
    // otra sesion dentro, la rotacion se perderia y el siguiente refresco
    // enviaria un token gastado; con la bandera puesta y sesion saliente, la
    // memoria se vacia igualmente en el cierre.
    _inMemoryRefreshToken = tokens.refreshToken;
    // CF-14: con el cierre en curso el almacen ya esta borrandose o borrado; un
    // refresco que vuelve ahora lo reescribiria con la credencial que sale.
    if (ref.read(sessionEndingProvider)) {
      return;
    }
    await _persistRefreshToken(
      tokens.refreshToken,
      remember: state.rememberDevice,
    );
  }

  @override
  Future<void> onSessionEnded() =>
      endSession(_pendingEndMessage ?? AppStrings.loginSessionEnded);

  @override
  Future<void> onAccountDisabled() =>
      endSession(AppStrings.loginAccountDisabled);

  /// Texto que usará el cierre que provoque la comprobación en curso de
  /// [verifyThenEnd]; `null` fuera de ella.
  String? _pendingEndMessage;
  Object? _pendingEndToken;

  /// Un evento de cuenta (`pg_notify`, sin autenticar dentro de la base de
  /// datos) nunca cierra la sesión por sí solo: se comprueba con el servidor
  /// pidiendo `/me/bootstrap`. Si contesta `401` de sesión muerta, el
  /// interceptor cierra con [message]; si contesta 200 la sesión sigue y el
  /// evento era falso o llegó tarde.
  Future<void> verifyThenEnd(String message) async {
    if (state.tokens == null) {
      return;
    }
    final Object token = Object();
    _pendingEndToken = token;
    _pendingEndMessage = message;
    try {
      await reloadPermissions();
    } finally {
      // Con llamadas solapadas, cada una limpia sólo lo suyo (aunque el texto
      // sea el mismo): la última en entrar es la dueña del campo.
      if (identical(_pendingEndToken, token)) {
        _pendingEndToken = null;
        _pendingEndMessage = null;
      }
    }
  }

  /// Cierra la sesión local sin llamar al servidor (ya la dio por muerta) y
  /// vuelve al login con [message]. Lo usan `onSessionEnded` y los eventos de
  /// cuenta (`account.status_changed`, `session.revoked`).
  Future<void> endSession(String message) async {
    if (state.tokens == null) {
      // No había sesión viva que terminar. Sin esta guarda, un `401` de una
      // petición que salió sin credencial -- por un error de orden del propio
      // cliente, no por una sesión muerta -- borraba el almacén seguro y
      // limpiaba el estado del usuario. Ocurrió, y la batería con dobles no
      // podía verlo porque no pasa por el interceptor. También hace esto
      // idempotente: varias peticiones en cola que caen juntas tras la muerte
      // de la sesión ya no repiten el borrado.
      return;
    }
    // El incremento de la época es síncrono dentro de la llamada, así que
    // leerla antes de esperar da la época de este cierre.
    final Future<void> clearing = _clearStoredCredentials();
    final int epochAfterClear = _sessionEpoch;
    await clearing;
    // CF-8 M2: el incremento de `_clearStoredCredentials` ya ocurrió. Si la
    // época avanzó más (changeServer terminó, entró otro usuario), este cierre
    // ya no es de la sesión actual y no debe pisarla.
    if (_sessionEpoch != epochAfterClear) {
      return;
    }
    _inMemoryRefreshToken = null;
    // P3 (`docs/specifications/m4-sessions.md` §11, decidida el
    // 2026-09-25): vuelve al login con una explicación en el hueco de
    // mensaje que ya existe bajo los campos, no una pantalla nueva.
    _resetToAuthRequired(errorMessage: message);
    await _sweepArtworkDisk();
  }

  /// Última `permissions_version` aplicada por [reloadPermissions] y la época
  /// en que se aplicó; con otra época (otra sesión) no cuenta.
  int _appliedPermissionsVersion = 0;
  int _appliedPermissionsEpoch = -1;

  /// Vuelve a pedir `GET /me/bootstrap` y aplica rol y permisos nuevos al
  /// usuario en sesión, sin reiniciar (M24a-2 C3). Un fallo deja lo que había:
  /// si la sesión murió, el `401` ya la cerró por el interceptor.
  Future<void> reloadPermissions() async {
    final ServerInfo? server = state.server;
    final User? user = state.user;
    if (server == null || user == null || state.tokens == null) {
      return;
    }
    final int epoch = _sessionEpoch;
    final BootstrapResult result = await ref
        .read(authRepositoryProvider)
        .bootstrap(baseUrl: server.url);
    final User? current = state.user;
    if (_sessionEpoch != epoch ||
        result is! BootstrapSuccess ||
        current == null ||
        current.id != user.id) {
      return;
    }
    final BootstrapResponse body = result.response;
    // Dos relecturas solapadas responden en el orden en que llegan, no en el
    // que salieron: una respuesta con versión menor es más vieja que la ya
    // aplicada y la pisaría. La versión sólo vale dentro de su época.
    if (_appliedPermissionsEpoch == epoch &&
        body.permissionsVersion < _appliedPermissionsVersion) {
      return;
    }
    _appliedPermissionsEpoch = epoch;
    _appliedPermissionsVersion = body.permissionsVersion;
    state = state.copyWith(
      user: current.copyWith(
        role: body.user.role,
        permissions: body.permissions,
      ),
      permissions: body.permissions,
    );
  }

  /// La sesión que está viva en este aparato, para comparar con el
  /// `session_id` de `session.revoked`.
  String? get currentSessionId => state.tokens?.sessionId;

  /// `true` mientras el usuario está cerrando sesión él mismo: un
  /// `session.revoked` de ese cierre no debe pisar el texto ni repetirlo.
  bool get isSigningOut =>
      _signOutInFlight != null ||
      (_revokeAllInFlight != null && _revokeAllInFlightEpoch == _sessionEpoch);

  /// Guarda [refreshToken] según "Remember this device" (§8.3): en el
  /// almacén seguro si [remember] es `true`, o solo en memoria si no.
  /// Devuelve el resultado de la escritura para que quien llama pueda
  /// avisar si el almacén no estaba disponible (ADR-0017 punto 4).
  Future<TokenStoreWriteResult> _persistRefreshToken(
    String refreshToken, {
    required bool remember,
  }) async {
    // Síncrono y antes de esperar: si la escritura falla, el token sigue
    // disponible en esta ejecución.
    _inMemoryRefreshToken = refreshToken;
    if (!remember) {
      return TokenStoreWriteResult.saved;
    }
    final int epoch = _sessionEpoch;
    String written = refreshToken;
    while (true) {
      final TokenStoreWriteResult result = await ref
          .read(tokenStoreProvider)
          .writeRefreshToken(written);
      // Sin comprobar la época, un guardado tardío borraría de memoria el token
      // del usuario siguiente.
      if (result != TokenStoreWriteResult.saved || _sessionEpoch != epoch) {
        return result;
      }
      final String? inMemory = _inMemoryRefreshToken;
      // La memoria se queda con el token: el almacén sólo se lee al arrancar, y
      // un fallo transitorio de lectura no puede parecer una sesión muerta.
      if (inMemory == null || inMemory == written) {
        return result;
      }
      // Una rotación ocurrió mientras se escribía (con rememberDevice aún en
      // false quedó solo en memoria): el almacén tiene un token ya gastado y
      // hay que escribir el nuevo. Acaba cuando no rota más durante la escritura.
      written = inMemory;
    }
  }

  /// Intenta conectar con [rawUrl]. Pasa por `checking` y resuelve según la
  /// tabla documentada en la cabecera de esta clase.
  Future<void> connect(String rawUrl) async {
    await _runConnect(rawUrl);
  }

  /// Cuenta los `connect` pedidos. Con la época solo, en dos `connect` seguidos
  /// ganaría el que termine primero y no el último pedido.
  int _connectAttempt = 0;

  /// Cuerpo de [connect]. Devuelve la época que este intento instaló, o `null`
  /// si otro `connect` o un `changeServer`/cierre lo superó, o si no instaló
  /// nada (HTTP remoto rechazado). Un intento superado no toca ni el estado ni
  /// la dirección recordada: quien lo superó ya escribió lo suyo (H2).
  Future<int?> _runConnect(String rawUrl) async {
    final int attempt = ++_connectAttempt;
    final int entryEpoch = _sessionEpoch;
    bool superseded() =>
        attempt != _connectAttempt || _sessionEpoch != entryEpoch;
    // Salir de `authenticated` por aquí no pasa por `_clearUserScopedState`: un
    // aviso con datos del usuario que sale no debe verse en la pantalla de
    // conexión ni en la sesión del siguiente. `ToastController` no puede
    // escuchar la sesión (la sesión ya lee el toast: dependencia circular).
    if (state.phase == ConnectionPhase.authenticated) {
      ref.read(toastControllerProvider.notifier).dismiss();
    }
    // B2 (revisión M3): `copyWith(errorMessage: null)` es un no-op --
    // `copyWith` resuelve `errorMessage ?? this.errorMessage`, así que un
    // `errorMessage` de un intento anterior (por ejemplo, credenciales
    // incorrectas) sobrevivía a `checking`. Reconstruir el estado entero,
    // como ya hacen las ramas de abajo, sí lo limpia.
    state = SessionState(
      phase: ConnectionPhase.checking,
      server: state.server,
      user: state.user,
      permissions: state.permissions,
      security: state.security,
      rememberDevice: state.rememberDevice,
      errorMessage: null,
      activeSessions: state.activeSessions,
      tokens: state.tokens,
    );

    try {
      // Se guarda ya normalizada: a partir de aquí la dirección siempre
      // lleva esquema explícito, y nadie más tiene que adivinarlo.
      final String url = normalizeServerUrl(rawUrl);
      final ConnectionSecurity security = detectSecurity(url);
      if (security == ConnectionSecurity.httpRemoteRejected) {
        state = SessionState(
          phase: ConnectionPhase.disconnected,
          security: security,
          rememberDevice: false,
          permissions: const <Permission>{},
          activeSessions: const <Session>[],
          errorMessage:
              'HTTP is not allowed for a remote server address. Use HTTPS.',
        );
        _sessionEpoch++;
        _inMemoryRefreshToken = null;
        return null;
      }

      final HandshakeResult result = await ref
          .read(handshakeRepositoryProvider)
          .fetchHandshake(url);
      if (superseded()) {
        return null;
      }
      final _HandshakeOutcome outcome = _resolveOutcome(result, url);
      if (outcome.server != null) {
        // D-97: la dirección se recuerda **siempre**, al margen de "Remember
        // this device". No es un secreto, olvidarla no protege nada, y
        // obligaba a reescribirla en cada arranque. Solo se guarda si el
        // handshake llegó a un servidor utilizable: recordar una dirección
        // que no responde sería recordar un error.
        await ref.read(tokenStoreProvider).writeLastServerUrl(url);
        if (superseded()) {
          return null;
        }
      }
      // `connect` tira los tokens de quien estuviera dentro: otra época, y su
      // refresh token en memoria no puede salir hacia este servidor (CF-6).
      _sessionEpoch++;
      _inMemoryRefreshToken = null;
      state = SessionState(
        phase: outcome.phase,
        server: outcome.server,
        security: security,
        rememberDevice: false,
        permissions: const <Permission>{},
        activeSessions: const <Session>[],
        errorMessage: outcome.phase == ConnectionPhase.serverError
            ? 'Could not reach the server at $url'
            : null,
      );
      return _sessionEpoch;
    } catch (_) {
      // Red de seguridad final (B1, revisión M2, capa 3): pase lo que pase
      // en las dos capas de abajo (parseo tolerante en `HandshakeResponse`,
      // catch de último recurso en `fetchHandshake`), `connect` no puede
      // dejar la fase colgada en `checking` para siempre. Mismo cubo y
      // mismo texto que cualquier otro fallo de handshake sin código
      // reconocible (§3.2): el botón de conectar vuelve a estar disponible.
      if (superseded()) {
        return null;
      }
      _sessionEpoch++;
      _inMemoryRefreshToken = null;
      state = SessionState(
        phase: ConnectionPhase.serverError,
        security: state.security,
        rememberDevice: false,
        permissions: const <Permission>{},
        activeSessions: const <Session>[],
        errorMessage: 'Could not reach the server at $rawUrl',
      );
      return _sessionEpoch;
    }
  }

  _HandshakeOutcome _resolveOutcome(HandshakeResult result, String url) {
    if (!result.isSuccess) {
      final String? code = result.error?.code;
      // `client.too_old` (el propio servidor rechaza esta versión de
      // cliente con 426) y `api.version_unsupported` (una mayor de API que
      // este cliente no habla) son las dos formas de "no compatible" de la
      // tabla de §3.2; el resto de códigos (`not_found`,
      // `method_not_allowed`, `http_error`, `internal_error`...) son fallos
      // de servidor genéricos (B4, revisión M2: antes caía aquí también).
      final bool incompatible =
          code == 'client.too_old' || code == 'api.version_unsupported';
      return incompatible
          ? const _HandshakeOutcome(ConnectionPhase.incompatible, null)
          : const _HandshakeOutcome(ConnectionPhase.serverError, null);
    }

    final HandshakeResponse response = result.response!;
    if (response.productId != kMeloraProductId) {
      // Hay algo ahí, pero no es Melora (§3.2).
      return const _HandshakeOutcome(ConnectionPhase.serverError, null);
    }

    final ServerInfo server = ServerInfo(
      productId: response.productId,
      apiVersion: response.apiVersion,
      minimumClientVersion: response.minimumClientVersion,
      serverName: response.serverName,
      authenticationRequired: response.authenticationRequired,
      url: url,
      serverFeatures: response.serverFeatures,
      artworkProfiles: response.artworkProfiles,
    );

    if (!kSupportedApiVersions.contains(response.apiVersion) ||
        isClientVersionTooOld(
          kMeloraClientVersion,
          response.minimumClientVersion,
        )) {
      return _HandshakeOutcome(ConnectionPhase.incompatible, server);
    }

    return _HandshakeOutcome(
      response.authenticationRequired
          ? ConnectionPhase.authRequired
          : ConnectionPhase.serverOk,
      server,
    );
  }

  /// Completa una dirección escrita a medias. Sin esquema explícito se
  /// asume **https**, nunca http: si no, escribir solo el host acabaría en
  /// una conexión en claro en cuanto exista capa de red, y `D-48` no se
  /// habría aplicado a esa entrada.
  String normalizeServerUrl(String url) {
    final String trimmed = url.trim();
    final String scheme = (Uri.tryParse(trimmed)?.scheme ?? '').toLowerCase();
    if (scheme == 'http' || scheme == 'https') {
      return trimmed;
    }
    return 'https://$trimmed';
  }

  /// Seguridad de la conexión (`D-48`). HTTPS es válido en cualquier
  /// dirección. HTTP solo se permite en direcciones privadas o locales
  /// (`localhost`, `::1`, `127.x`, `10.x`, `192.168.x`, `172.16-31.x`,
  /// `.local`); HTTP remoto se rechaza.
  ConnectionSecurity detectSecurity(String url) {
    final Uri? parsed = Uri.tryParse(normalizeServerUrl(url));
    final String scheme = (parsed?.scheme ?? '').toLowerCase();
    final String host = parsed?.host ?? '';

    if (scheme != 'http') {
      return ConnectionSecurity.httpsRemote;
    }

    return _isPrivateOrLocalHost(host)
        ? ConnectionSecurity.httpLocalUnencrypted
        : ConnectionSecurity.httpRemoteRejected;
  }

  bool _isPrivateOrLocalHost(String host) {
    final String normalized = host.toLowerCase();
    if (normalized == 'localhost' ||
        normalized == '::1' ||
        normalized.endsWith('.local')) {
      return true;
    }

    // Los rangos privados solo valen sobre una IP literal. Compararlos como
    // prefijo de texto dejaba pasar `10.0.0.1.attacker.com` y
    // `192.168.attacker.com`, que son dominios públicos cualesquiera: una
    // etiqueta DNS puede empezar por dígito (RFC 1123).
    final List<int>? octets = _ipv4Octets(normalized);
    if (octets == null) {
      return false;
    }
    final int first = octets[0];
    final int second = octets[1];
    if (first == 127 || first == 10) {
      return true;
    }
    if (first == 192 && second == 168) {
      return true;
    }
    return first == 172 && second >= 16 && second <= 31;
  }

  /// Los cuatro octetos de [host] si es una IPv4 literal; `null` si no lo es.
  List<int>? _ipv4Octets(String host) {
    final List<String> parts = host.split('.');
    if (parts.length != 4) {
      return null;
    }
    final List<int> octets = <int>[];
    for (final String part in parts) {
      final int? value = int.tryParse(part);
      if (value == null || value < 0 || value > 255) {
        return null;
      }
      octets.add(value);
    }
    return octets;
  }

  /// Login real contra el servidor (`POST /api/v1/auth/login`,
  /// `docs/specifications/m3-login.md` §3 y §6.2). Mapeo de resultados:
  ///
  /// | Resultado | Efecto |
  /// |---|---|
  /// | `LoginSuccess` | `phase = authenticated`, identidad del servidor, token en memoria |
  /// | `LoginInvalidCredentials` | Sigue en `authRequired`, `errorMessage` localizado |
  /// | `LoginRateLimited` | Sigue en `authRequired`, mensaje con el `Retry-After` |
  /// | `LoginClientTooOld` | `phase = incompatible` |
  /// | `LoginServerError` / `LoginUnreachable` | Sigue en `authRequired`, **no** `serverError`: un corte de red de dos segundos no debe sacar al usuario de la pantalla ni borrarle lo escrito |
  ///
  /// Los datos que el login de M3 no puede dar todavía (rol, permisos,
  /// sesiones activas, versión de producto del servidor) siguen viniendo del
  /// conjunto de demostración de M0 (`docs/specifications/m3-login.md` §6.4):
  /// entrar no vacía la app, y cada pantalla pasa a datos reales en su propio
  /// milestone.
  ///
  /// Devuelve el [LoginResult] de dominio (B3, revisión M3) para que quien
  /// llama -- `LoginScreen` -- decida por el tipo cerrado, no comparando el
  /// texto de `errorMessage` contra una cadena de interfaz que un día se
  /// traduce.
  Future<LoginResult> signIn({
    required String username,
    required String password,
    required bool rememberDevice,
  }) async {
    final ServerInfo? server = state.server;
    if (state.noticeMessage != null) {
      // `copyWith(noticeMessage: null)` no borra (resuelve con `??`): se
      // reconstruye el estado, como hacen `connect` y el resto.
      state = SessionState(
        phase: state.phase,
        server: state.server,
        user: state.user,
        permissions: state.permissions,
        security: state.security,
        rememberDevice: state.rememberDevice,
        errorMessage: state.errorMessage,
        activeSessions: state.activeSessions,
        tokens: state.tokens,
        forgetFailed: state.forgetFailed,
      );
    }
    if (server == null) {
      // B1 (revisión M3): antes, sin servidor conectado, se caía a
      // `mock_users.currentServerInfo.url`
      // (`https://music.melora.io`, un dominio de ejemplo que este proyecto
      // no controla) y el usuario y la contraseña viajaban hacia él. Era
      // andamiaje de M0 sobreviviendo en el camino de las credenciales, justo
      // lo que §6.4 manda retirar. Falla cerrado: sin servidor no se llama a
      // nadie, y el estado refleja el error.
      const LoginResult result = LoginUnreachable();
      state = state.copyWith(errorMessage: AppStrings.loginServerUnreachable);
      return result;
    }

    final int entryEpoch = _sessionEpoch;
    final String platformName = LayoutResolver.platformName();
    final LoginResult result = await ref
        .read(authRepositoryProvider)
        .login(
          baseUrl: server.url,
          username: username,
          password: password,
          rememberDevice: rememberDevice,
          // B5 (revisión M3): sin esto, toda fila de `session` nacía como
          // `'Unknown device'`/`'unknown'`, y la lista de dispositivos de M4
          // arrancaría inútil sobre datos ya guardados.
          deviceName: _defaultDeviceName(platformName),
          platform: platformName,
          deviceId: await _deviceIdentifier(),
        );
    return _applyLoginResult(
      server: server,
      result: result,
      rememberDevice: rememberDevice,
      entryEpoch: entryEpoch,
    );
  }

  /// Registro con invitación (`POST /api/v1/auth/register`, M24a §4.3). Un
  /// `200` trae el mismo cuerpo que el login y termina por el **mismo**
  /// camino ([_applyLoginResult]): tokens, bootstrap, época, almacén y fase
  /// `authenticated`. «Recordar este aparato» va activado, como el valor por
  /// defecto del login: quien acaba de crear su cuenta no espera tener que
  /// entrar otra vez al reabrir la app.
  Future<RegisterResult> register({
    required String code,
    required String username,
    required String password,
  }) async {
    final ServerInfo? server = state.server;
    if (server == null) {
      return const RegisterFailure();
    }
    final int entryEpoch = _sessionEpoch;
    final String platformName = LayoutResolver.platformName();
    final RegisterResult result = await ref
        .read(authRepositoryProvider)
        .register(
          baseUrl: server.url,
          code: code,
          username: username,
          password: password,
          rememberDevice: true,
          deviceName: _defaultDeviceName(platformName),
          platform: platformName,
          deviceId: await _deviceIdentifier(),
        );
    if (result is! RegisterSuccess) {
      return result;
    }
    await _applyLoginResult(
      server: server,
      result: LoginSuccess(result.response),
      rememberDevice: true,
      entryEpoch: entryEpoch,
      // La cuenta ya existe: «perfil no disponible» contradiría la pantalla
      // de aceptar invitación, que manda a iniciar sesión.
      // Aviso, no error: el login no debe pintar campos en rojo.
      profileUnavailableNotice: AppStrings.registerAccountCreatedSignIn,
    );
    return state.phase == ConnectionPhase.authenticated
        ? result
        : const RegisterSessionNotEstablished();
  }

  Future<LoginResult> _applyLoginResult({
    required ServerInfo server,
    required LoginResult result,
    required bool rememberDevice,
    required int entryEpoch,
    String? profileUnavailableNotice,
  }) async {
    // CF-8 F2 / CF-9 B-3: ni la respuesta del login, éxito o fallo, ni nada de
    // lo que sigue es de esta época si `changeServer`/un cierre ocurrió
    // mientras esperaba: un fallo tardío no debe pisar `disconnected`.
    if (_sessionEpoch != entryEpoch) {
      // Un login que salió bien y se descarta deja una sesión viva que nadie
      // va a usar (M29 §3.6).
      if (result case LoginSuccess(:final response)) {
        _closeOrphanSession(server.url, response.accessToken);
      }
      return result;
    }
    switch (result) {
      case LoginSuccess(:final response):
        final ServerInfo connectedServer = server.copyWith(
          serverVersion: _demoServerProductVersion,
        );
        final AuthTokens tokens = AuthTokens(
          accessToken: response.accessToken,
          expiresIn: Duration(seconds: response.expiresInSeconds),
          sessionId: response.sessionId,
        );
        // Los tokens **antes** de cualquier petición autenticada, y el orden
        // no es cosmético: `SessionInterceptor` saca la credencial de
        // `state.tokens`. Pidiendo antes, la petición salía sin cabecera, el
        // servidor respondía `401 auth.token_missing`, el interceptor lo
        // tomaba por sesión muerta y borraba el refresh token recién
        // guardado. Ocurrió en M4 y rompía "Remember this device" entero.
        //
        // La fase **todavía no** es `authenticated`: primero hay que saber
        // quién es el usuario. Ver abajo.
        //
        // Abrir sesión es el instante en que empieza otra época (CF-6): las
        // peticiones lanzadas antes, incluso sin sesión, no son de este
        // usuario. Y el refresh token en memoria que quedara es de otra
        // sesión: el de este login se guarda más abajo, tras el bootstrap.
        _sessionEpoch++;
        final int installedEpoch = _sessionEpoch;
        // CF-15: una sesion nueva nunca hereda la bandera de un cierre previo.
        ref.read(sessionEndingProvider.notifier).set(isEnding: false);
        // En memoria desde ya: si el access token caduca durante el bootstrap,
        // el interceptor refresca con él en vez de dar la sesión por muerta.
        _inMemoryRefreshToken = response.refreshToken;
        state = state.copyWith(
          server: connectedServer,
          tokens: tokens,
          rememberDevice: false,
        );

        // M29 §3.6: cada retorno por época cierra la sesión que este login
        // abrió. El token es el último **propio**: con otra época instalada,
        // `state.tokens` es de otro usuario y nunca se usa.
        String ownAccessToken = response.accessToken;
        bool abandonIfSuperseded() {
          if (_sessionEpoch == installedEpoch) {
            ownAccessToken = state.tokens?.accessToken ?? ownAccessToken;
            return false;
          }
          _closeOrphanSession(connectedServer.url, ownAccessToken);
          return true;
        }

        final User? identified = await _loadBootstrap(connectedServer.url);
        if (abandonIfSuperseded()) {
          return result;
        }
        if (identified == null) {
          // §11 P3, decidido por el owner: si el servidor no puede decir
          // quién eres, **no se entra**. La alternativa era adivinar, y
          // adivinar aquí producía una app que funciona, se ve bien y
          // esconde media instancia sin explicar por qué.
          //
          // Y se cierra la sesión que el login acaba de abrir. Sin esto, el
          // servidor se queda con una sesión viva que nadie va a usar --
          // este cliente ya la descartó -- y cada reintento deja otra: el
          // usuario acaba viendo una lista de dispositivos llena de
          // fantasmas suyos. Es la misma basura que el owner encontró en
          // M4, entrando por otra puerta.
          //
          // Es un intento, no un requisito: si lo que falló fue la red,
          // esto fallará también, y no debe impedir volver al login.
          // Si el bootstrap rotó, el de la respuesta ya está sustituido.
          _closeOrphanSession(
            connectedServer.url,
            state.tokens?.accessToken ?? response.accessToken,
          );
          _inMemoryRefreshToken = null;
          if (profileUnavailableNotice != null) {
            _resetToAuthRequired(noticeMessage: profileUnavailableNotice);
          } else {
            _resetToAuthRequired(
              errorMessage: AppStrings.loginProfileUnavailable,
            );
          }
          return result;
        }

        // M29 P7a (§3.2, F3/M3): este login completó, así que la credencial
        // que hubiera de otro usuario sale del almacén, se recuerde o no a
        // este. Tras el bootstrap y no antes: si falló, la anterior sigue.
        // Directo contra el almacén: `_clearStoredCredentials` sube la época.
        final TokenStore tokenStore = ref.read(tokenStoreProvider);
        final TokenStoreClearResult cleared = await tokenStore.clear();
        // CF-9 M-1: `changeServer` pudo terminar durante cada espera; seguir
        // escribiría datos de A tras el borrado.
        if (abandonIfSuperseded()) {
          return result;
        }
        TokenStoreWriteResult persistResult = TokenStoreWriteResult.saved;
        bool remembered = false;
        if (rememberDevice && cleared == TokenStoreClearResult.cleared) {
          // Información antes que token: el único estado a medias posible es
          // «información sin token», que `resume` trata como nada. Lo inverso
          // mandaría el token de este usuario al servidor del anterior.
          persistResult = await tokenStore.writeResumeInfo(
            SessionResumeInfo(
              serverUrl: connectedServer.url,
              userId: identified.id,
              username: identified.username,
              displayName: identified.displayName,
            ),
          );
          if (abandonIfSuperseded()) {
            return result;
          }
          if (persistResult == TokenStoreWriteResult.saved) {
            // El vigente, leído ahora: una rotación durante `writeResumeInfo`
            // dejaría gastado cualquier valor capturado antes.
            persistResult = await _persistRefreshToken(
              _inMemoryRefreshToken!,
              remember: true,
            );
            if (abandonIfSuperseded()) {
              return result;
            }
            if (persistResult == TokenStoreWriteResult.saved) {
              remembered = true;
            } else {
              // No dejar información de este usuario sin su token.
              await tokenStore.clear();
              if (abandonIfSuperseded()) {
                return result;
              }
            }
          }
        } else if (rememberDevice) {
          // Sin almacén vaciado (I3): nada se escribe y el token sigue solo en
          // memoria, que es donde ya está desde la instalación.
          persistResult = TokenStoreWriteResult.unavailable;
        }

        _startFreshArtworkStore();
        state = SessionState(
          phase: ConnectionPhase.authenticated,
          server: connectedServer,
          user: identified,
          permissions: identified.permissions,
          security: state.security,
          rememberDevice: remembered,
          errorMessage: null,
          activeSessions: const <Session>[],
          // El vigente: si el bootstrap refrescó, `tokens` está gastado.
          tokens: state.tokens,
        );
        final List<Session> sessions = await _fetchActiveSessions(
          baseUrl: connectedServer.url,
          user: identified,
        );
        if (abandonIfSuperseded()) {
          return result;
        }
        state = state.copyWith(activeSessions: sessions);
        // ADR-0017 punto 4 (decisión del owner, P4): el usuario marcó
        // "Remember this device" pero el almacén seguro no estaba
        // disponible -- tiene que saberlo, aunque la sesión funcione igual
        // mientras la app siga abierta.
        if (cleared == TokenStoreClearResult.retained) {
          // F4 (§3.3): la credencial de otro usuario sigue en el aparato y A
          // puede volver a entrar al reabrir. Va antes que el aviso de «no
          // disponible»: con «recordar» marcado, ese aviso dejaba creer que
          // simplemente no se guardó nada. `partial` no avisa.
          ref
              .read(toastControllerProvider.notifier)
              .show(AppStrings.accountSavedSignInNotRemoved);
        } else if (rememberDevice &&
            persistResult == TokenStoreWriteResult.unavailable) {
          ref
              .read(toastControllerProvider.notifier)
              .show(AppStrings.accountRememberDeviceUnavailable);
        }
      case LoginInvalidCredentials():
        state = state.copyWith(
          errorMessage: AppStrings.loginInvalidCredentials,
        );
      case LoginRateLimited(:final retryAfter):
        state = state.copyWith(
          errorMessage: AppStrings.loginRateLimitedMessage(
            retryAfter.inSeconds,
          ),
        );
      case LoginClientTooOld():
        // B2 (revisión M3): igual que en `connect`, `copyWith(errorMessage:
        // null)` no borraba el mensaje de un intento anterior (por ejemplo,
        // credenciales incorrectas) al pasar a `incompatible`.
        state = SessionState(
          phase: ConnectionPhase.incompatible,
          server: state.server,
          user: state.user,
          permissions: state.permissions,
          security: state.security,
          rememberDevice: state.rememberDevice,
          errorMessage: null,
          activeSessions: state.activeSessions,
          tokens: state.tokens,
        );
      case LoginServerError():
      case LoginUnreachable():
        // Decisión de `docs/specifications/m3-login.md` §6.2: a diferencia
        // del handshake de M2, un fallo de red aquí no saca al usuario de la
        // pantalla de login ni le borra lo escrito.
        state = state.copyWith(errorMessage: AppStrings.loginServerUnreachable);
    }
    return result;
  }

  /// `GET /api/v1/me/sessions` (§7.4), traducido a la lista de dominio que
  /// pinta Ajustes → Account. El servidor no manda un usuario por fila --
  /// todas son de quien pregunta --, así que se rellena con [user]. Un
  /// fallo de red o de servidor no puede tirar `signIn` ni `resume`: la
  /// lista se queda vacía y la pantalla lo enseña como tal.
  Future<List<Session>> _fetchActiveSessions({
    required String baseUrl,
    required User user,
  }) async {
    final SessionListResult result = await ref
        .read(authRepositoryProvider)
        .listSessions(baseUrl: baseUrl);
    return switch (result) {
      SessionListSuccess(:final response) =>
        response.items
            .map(
              (SessionListItemResponse item) => Session(
                id: item.id,
                user: user,
                deviceName: item.deviceName,
                platform: item.platform,
                createdAt: item.createdAt,
                lastSeenAt: item.lastSeenAt,
                isCurrent: item.isCurrent,
                rememberDevice: item.rememberDevice,
              ),
            )
            .toList(),
      SessionListFailure() => const <Session>[],
    };
  }

  /// Nombre de dispositivo por defecto para `POST /api/v1/auth/login`
  /// (`docs/specifications/m3-login.md` §3.1, B5 revisión M3). El cliente no
  /// tiene forma de leer el modelo real del dispositivo sin añadir una
  /// dependencia nueva fuera de este alcance, así que ofrece una etiqueta
  /// legible por plataforma en vez de nada; el servidor ya sabe guardar
  /// `"Unknown device"` cuando `device_name` falta o llega vacío.
  ///
  /// El nombre sale en el idioma activo en el momento de entrar; los ya
  /// guardados en el servidor no se tocan.
  String? _defaultDeviceName(String platformName) {
    switch (platformName) {
      case 'android':
        return AppStrings.defaultDeviceNameAndroid;
      case 'ios':
        return AppStrings.defaultDeviceNameIos;
      case 'windows':
        return AppStrings.defaultDeviceNameWindows;
      case 'macos':
        return AppStrings.defaultDeviceNameMac;
      case 'linux':
        return AppStrings.defaultDeviceNameLinux;
      default:
        return null;
    }
  }

  /// Borra todo lo que pertenece a la persona que estaba dentro.
  ///
  /// Sin esto, sus "me gusta", playlists, historial, descargas, cola,
  /// vínculo de Last.fm, preferencias y última búsqueda sobreviven al cierre
  /// de sesión y los ve quien entre después: justo la mezcla de datos
  /// privados que prohíben `D-03` y `D-83`. El catálogo no entra aquí porque
  /// es de la instancia, no de nadie.
  void _clearUserScopedState() {
    _sessionEpoch++;
    // El motor de audio real (`realAudioPlaybackProvider`) vive en el
    // contenedor raíz (`melora_app.dart`), no en `playbackControllerProvider`
    // -- invalidar éste no lo toca, así que sin esto el motor seguía con el
    // asset y la URL firmada de quien acaba de salir, y quien entra después
    // los heredaba con solo pulsar play (auditoría de seguridad: cruce de
    // datos privados entre usuarios, severidad media). `stop()`, no
    // `dispose()`: el motor es del proceso entero, no de esta sesión, y
    // `dispose()` es irreversible (ver su docstring en
    // `real_audio_playback.dart`) -- dejaría a quien entra después sin motor.
    // `ref.exists` evita construir el motor la primera vez que alguien cierra
    // sesión sin haber tocado nunca audio real -- igual que
    // `PlaybackController._everTouchedRealAudio` evita construirlo para
    // decidir si hay que pararlo, pero sin su mismo punto débil: este flag es
    // el que ya trae Riverpod sobre el contenedor, no uno propio de un
    // `Notifier` que este mismo método está a punto de invalidar.
    if (ref.exists(realAudioPlaybackProvider)) {
      unawaited(ref.read(realAudioPlaybackProvider).stop());
    }
    // La sesión multimedia del sistema (notificación, pantalla de bloqueo,
    // panel de Windows) es la otra mitad de lo mismo: sin esto sigue
    // mostrando la pista de quien salió y un botón de auriculares actuaría
    // sobre ella (ADR-0047 §9.1). En Windows el nativo no se desmonta con
    // `stopService`, así que el vaciado y los destinos inertes son de Dart.
    // El puente vuelve a enganchar con la primera pista del siguiente usuario.
    ref.read(mediaSessionHandlerProvider).tearDown();
    // Y el puente olvida ya, sin esperar al siguiente cambio de estado: una
    // carátula en vuelo no debe republicar la pista de quien salió.
    // `ref.exists` evita construirlo aquí si nadie lo montó.
    if (ref.exists(mediaSessionBridgeProvider)) {
      ref.read(mediaSessionBridgeProvider).reset();
    }
    // Un aviso con el título de una canción de quien sale no debe seguir a la
    // vista cuando entra otro. `dismiss` y no invalidar: así el cierre
    // programado de ese aviso no se confunde con el de uno posterior.
    ref.read(toastControllerProvider.notifier).dismiss();
    // `ref.container` y no `ref`: `Ref.invalidate` lanza `CircularDependencyError`
    // en modo debug si el proveedor invalidado ya escucha la sesión (y casi
    // todos lo hacen), aunque aquí no hay ciclo -- sólo se marcan para
    // reconstruirse. Con `ref.invalidate`, cerrar sesión con uno de ellos vivo
    // abortaba a medias en debug.
    ref.container
      // Las páginas que visitó quien sale no deben quedar a un Atrás de quien
      // entra después (escritorio).
      ..invalidate(desktopHistoryProvider)
      ..invalidate(playlistsControllerProvider)
      ..invalidate(playlistViewSortProvider)
      // Los bytes de la foto de quien sale (clave: versión) no deben quedar en
      // memoria ni servirse a quien entra con la misma versión.
      ..invalidate(ownAvatarBytesProvider)
      ..invalidate(otherUserAvatarBytesProvider)
      ..invalidate(adminUsersProvider)
      ..invalidate(adminInvitationsProvider)
      ..invalidate(adminUserDetailProvider)
      ..invalidate(adminAuditProvider)
      // Sin prueba propia a propósito: el proveedor ya vigila usuario, servidor
      // y permisos, que cambian al cerrar sesión, así que un test lo vería
      // reconstruirse aunque se quitara esta línea. Es la invariante de §2.5
      // (no depender de ese cambio), como en los vecinos de arriba.
      ..invalidate(adminDownloadsQueueProvider)
      ..invalidate(adminDownloadsQueueLiveProvider)
      // Likes, álbumes guardados y artistas seguidos (M10): cada uno ya se
      // vacía por su cuenta al cambiar de usuario, pero sólo si el cambio pasa
      // por «no autenticado». Aquí la invariante no depende de eso (§2.5).
      ..invalidate(librarySavesControllerProvider)
      ..invalidate(likedSongsControllerProvider)
      ..invalidate(savedAlbumsControllerProvider)
      ..invalidate(followedArtistsControllerProvider)
      ..invalidate(likedViewSortProvider)
      ..invalidate(savedAlbumsViewProvider)
      ..invalidate(followedArtistsViewProvider)
      ..invalidate(serverDownloadsProvider)
      ..invalidate(serverDownloadsSummaryProvider)
      ..invalidate(realtimeChannelControllerProvider)
      ..invalidate(downloadSyncStoreProvider)
      ..invalidate(playbackControllerProvider)
      ..invalidate(queueControllerProvider)
      ..invalidate(lastFmControllerProvider)
      // Estos dos no se recalculan solos (leen con `ref.read` a propósito,
      // ver `lastfm_controller.dart`), así que invalidar su fuente no basta:
      // sin esto, la Home del siguiente usuario enseñaría los mixes y las
      // recomendaciones del anterior.
      ..invalidate(mixesProvider)
      ..invalidate(homeRecommendationsProvider)
      ..invalidate(preferencesControllerProvider)
      ..invalidate(searchQueryControllerProvider)
      ..invalidate(importControllerProvider)
      ..invalidate(needsPickControllerProvider)
      // Los Download externos pedidos son actividad de quien los pidió: sin
      // esto, quien entra después vería la fila «Downloading» y sin botón.
      ..invalidate(externalDownloadControllerProvider)
      // El panel de estados de demostración también es de quien lo tocó: un
      // rol forzado o una sección puesta en "error" no deben heredarse.
      ..invalidate(uiFlagsControllerProvider)
      // La sesión privada es de quien la activó (D-172): quien entra después
      // no debe heredar el «no registrar» del anterior.
      ..invalidate(privateSessionControllerProvider)
      // Segunda pasada (CF14): `_clearStoredCredentials` ya hizo estas tres
      // invalidaciones al empezar el cierre, bajo la bandera de cierre. Aquí se
      // repiten para vaciar lo que la ventana pudiera haber reconstruido y
      // para los caminos que no pasan por ella (`changeServer`).
      // R-L1: ids pendientes y tickets de carátula son del usuario anterior.
      ..invalidate(artworkStoreProvider)
      // H-2: un lote encolado no debe salir tras el cierre ni arrastrar el
      // enfriamiento de los ids del usuario anterior.
      ..invalidate(artworkTicketRenewerProvider)
      // H-3: el cargador viejo deja de escribir en la caché que se vacía.
      ..invalidate(artworkLoaderProvider);
    // D-249: las portadas decodificadas del usuario anterior tampoco quedan en
    // la caché de imágenes de Flutter.
    PaintingBinding.instance.imageCache
      ..clear()
      ..clearLiveImages();
  }

  /// CF16: quien entra empieza con un almacén que ningún usuario anterior ha
  /// podido tocar. Una respuesta tardía del anterior puede haberse fusionado
  /// tras bajar la bandera de cierre, y el almacén no se vacía al entrar. La
  /// reconstrucción sube la época, así que las renovaciones en vuelo del
  /// anterior también se descartan.
  void _startFreshArtworkStore() {
    ref.invalidate(artworkStoreProvider);
  }

  /// Deja un aviso informativo en el login (p. ej. contraseña cambiada sin
  /// sesión). Desaparece al iniciar un login, como el de cuenta creada.
  void showLoginNotice(String message) {
    state = state.copyWith(noticeMessage: message);
  }

  /// Vuelve a `authRequired` y limpia usuario y permisos y credenciales.
  /// [errorMessage] es el hueco de mensaje del login (`null` en el cierre de
  /// sesión normal, con texto en la muerte de sesión de [onSessionEnded]).
  void _resetToAuthRequired({
    String? errorMessage,
    String? noticeMessage,
    bool forgetFailed = false,
  }) {
    try {
      _clearUserScopedState();
      state = SessionState(
        phase: ConnectionPhase.authRequired,
        server: state.server,
        user: null,
        permissions: const <Permission>{},
        security: state.security,
        rememberDevice: false,
        errorMessage: errorMessage,
        noticeMessage: noticeMessage,
        activeSessions: const <Session>[],
        forgetFailed: forgetFailed,
      );
    } finally {
      // CF14: ya no hay usuario viejo; el siguiente inicio de sesión funciona.
      // En `finally` (H2): si una invalidación lanza, la bandera no puede
      // quedar puesta y dejar sin carátulas a quien entre después.
      ref.read(sessionEndingProvider.notifier).set(isEnding: false);
    }
  }

  /// Cierre de sesión pedido por el usuario (Ajustes → "Sign out", §8.5):
  /// intenta `POST /auth/logout` en el servidor -- de la forma en que
  /// `SessionInterceptor` lo entrega, con el `Bearer` ya puesto -- y, pase lo
  /// que pase con esa llamada (§7.3: un `401` es éxito, y ningún otro fallo
  /// debe bloquear salir), completa el cierre en el cliente: borra la
  /// credencial persistida y vuelve a `authRequired`.
  ///
  /// Una segunda llamada mientras el cierre sigue en curso comparte el mismo
  /// cierre en vez de lanzar otro.
  Future<void> signOut() {
    final Future<void>? running = _signOutInFlight;
    if (running != null) {
      return running;
    }
    final Future<void> started = _signOut().whenComplete(() {
      _signOutInFlight = null;
    });
    _signOutInFlight = started;
    return started;
  }

  Future<void>? _signOutInFlight;

  Future<void> _signOut() async {
    // Antes de limpiar el estado: después `state.user` ya es `null`.
    final String? departingUserId = state.user?.id;
    final ServerInfo? server = state.server;
    if (server != null && state.tokens != null) {
      try {
        await ref
            .read(authRepositoryProvider)
            .logout(baseUrl: server.url)
            .timeout(_logoutTimeout);
      } catch (_) {
        // `AuthRepository.logout` documenta "nunca lanza"; esta red de
        // seguridad es para dobles de prueba que no respeten el contrato --
        // el cierre de sesión local es el objetivo real y no depende del
        // servidor (§7.3).
      }
    }
    final TokenStoreClearResult cleared = await _clearStoredCredentials();
    _inMemoryRefreshToken = null;
    _resetToAuthRequired(
      forgetFailed: cleared == TokenStoreClearResult.retained,
    );
    await _forgetUserDeviceData(departingUserId);
    await _sweepArtworkDisk();
  }

  /// D-301: al cerrar sesión o cambiar de servidor por acción del usuario se
  /// borran del aparato las escuchas sin enviar y las preferencias de vista de
  /// [userId], el usuario que sale. Se llama **después** de bajar el estado, para
  /// que la cola ya haya dejado de ser de ese usuario y una escritura en vuelo
  /// no la reescriba. Un fallo no impide salir ni activa `forgetFailed`, que es
  /// de la credencial; se registra sólo el tipo.
  Future<void> _forgetUserDeviceData(String? userId) async {
    if (userId == null) {
      return;
    }
    // En paralelo: cada borrado tiene su plazo, y con el almacén colgado salir
    // tardaría la suma de los plazos justo cuando hay que avisar de `forgetFailed`.
    final Map<String, Future<void> Function()> deletions =
        <String, Future<void> Function()>{
          'listens': () => ref.container
              .read(listenOutboxProvider.notifier)
              .forgetStored(userId),
          'playlist view': () =>
              ref.read(playlistViewSortStoreProvider).delete(userId),
          'preferences': () =>
              ref.read(preferencesStoreProvider).delete(userId),
          'liked view': () =>
              ref.read(likedViewSortStoreProvider).delete(userId),
          'albums view': () =>
              ref.read(savedAlbumsViewStoreProvider).delete(userId),
          'artists view': () =>
              ref.read(followedArtistsViewStoreProvider).delete(userId),
        };
    await Future.wait(<Future<void>>[
      for (final MapEntry<String, Future<void> Function()> deletion
          in deletions.entries)
        _runDeletion(deletion.key, deletion.value),
    ]);
  }

  Future<void> _runDeletion(
    String name,
    Future<void> Function() deletion,
  ) async {
    try {
      await deletion();
    } catch (error) {
      debugPrint('session: could not clear $name (${error.runtimeType})');
    }
  }

  /// Borra la credencial persistida y la caché de carátulas en disco (D-249).
  /// Todo camino que termina la sesión pasa por aquí. La caché no es un
  /// secreto de la sesión y su fallo no debe impedir salir: lo peor que pasa
  /// es que quedan archivos hasta el tope de la caché.
  ///
  /// Devuelve lo que quedó en el almacén y no relanza (D-300 Q3): si no puede
  /// borrar, se sale igualmente y quien llama decide si avisar. Un `clear()`
  /// que lanza cuenta como `retained`.
  Future<TokenStoreClearResult> _clearStoredCredentials() async {
    // CF-8 M1: la época sube síncronamente, antes de la primera espera. Un
    // refresco que vuelva mientras se borra ya es de otra época y no puede
    // reescribir la credencial.
    _sessionEpoch++;
    // CF14 (RA5-1): la bandera se pone síncronamente, antes de la primera
    // espera, y la baja `_resetToAuthRequired`, el fallo del borrado (`catch`
    // de abajo) o `resume` en `RefreshSessionEnded`, que no reinicia. Hasta
    // entonces `state.user` y los tokens siguen siendo del usuario que sale, y
    // lo que la bandera garantiza es exactamente esto: el cargador de
    // carátulas es `null`, el almacén ignora `merge`/`mergeAll`/
    // `mergeAllIfEpoch`, la sincronización en tiempo real no se suscribe y el
    // renovador no envía nada. NO garantiza que nada más corra: el canal en
    // tiempo real y el resto de controladores siguen vivos hasta el reinicio.
    // No se persiste, así que un cierre interrumpido no deja bandera obsoleta.
    ref.read(sessionEndingProvider.notifier).set(isEnding: true);
    ref.container
      ..invalidate(artworkRealtimeSyncProvider)
      ..invalidate(artworkStoreProvider)
      ..invalidate(artworkTicketRenewerProvider)
      ..invalidate(artworkLoaderProvider);
    _cancelArtworkWrites();
    TokenStoreClearResult result;
    try {
      // `tokenStore.clear()` va antes de que la fase pase a `authRequired`: si
      // la app muere a mitad, el próximo arranque no debe entrar como el viejo.
      result = await ref.read(tokenStoreProvider).clear();
    } catch (_) {
      // Siempre sigue un reinicio que baja la bandera, así que no se baja aquí.
      result = TokenStoreClearResult.retained;
    }
    await _sweepArtworkDisk();
    return result;
  }

  /// Cancela las escrituras pendientes de la caché de carátulas en disco.
  ///
  /// `ref.container` y no `ref`: `artworkDiskCacheProvider` es descendiente de
  /// este controlador (vía `artworkProfilesProvider`), y en modo debug
  /// `Ref.exists`/`Ref.read` lanzan `CircularDependencyError` (ver el
  /// comentario de `ref.container.invalidate` más arriba). Con `try/catch`
  /// porque un fallo limpiando carátulas nunca debe impedir cerrar la sesión.
  void _cancelArtworkWrites() {
    try {
      if (ref.container.exists(artworkDiskCacheProvider)) {
        ref.container
            .read(artworkDiskCacheProvider)
            .value
            ?.cancelPendingWrites();
      }
    } catch (error) {
      debugPrint(
        'SessionController: no se pudieron cancelar escrituras: '
        '${error.runtimeType}',
      );
    }
  }

  /// Borra la caché de carátulas en disco. No bloquea la salida si falla.
  /// Se llama también al final del cierre (barrido final, RA4-1). Sube antes la
  /// generación de la caché: defensa en profundidad para toda escritura que ya
  /// estuviera en vuelo (CF14), porque el borrado del directorio no la sube.
  Future<void> _sweepArtworkDisk() async {
    _cancelArtworkWrites();
    try {
      await ref.read(artworkCacheClearerProvider)();
    } catch (_) {
      // Ver arriba: deliberadamente no bloquea la salida.
    }
  }

  /// Vuelve a `disconnected`, listo para escribir otra dirección.
  ///
  /// D-297: cambiar de servidor **olvida la sesión**, como `signOut`: intenta
  /// el `logout` (con tope de [_logoutTimeout], porque aquí el
  /// servidor puede ser justo el que no responde), borra la credencial
  /// persistida y `SessionResumeInfo`, y olvida la dirección (D-97). El
  /// identificador del aparato **no** se borra.
  Future<void> changeServer() async {
    final String? departingUserId = state.user?.id;
    final ServerInfo? server = state.server;
    if (server != null && state.tokens != null) {
      // Antes de limpiar nada: el `Bearer` que sale es el de la sesión que acaba.
      try {
        await ref
            .read(authRepositoryProvider)
            .logout(baseUrl: server.url)
            .timeout(_logoutTimeout);
      } catch (_) {
        // Ni un fallo ni el tope bloquean salir (§7.3, igual que `signOut`).
      }
    }
    // Primero el almacén, como `signOut`. Si no puede borrar, se sale igual y
    // el estado final lleva `forgetFailed` (D-300 Q3).
    final TokenStoreClearResult cleared = await _clearStoredCredentials();
    try {
      _clearUserScopedState();
      // El refresh token de quien salía, en memoria si no recordó el aparato,
      // no es una credencial del servidor al que se vaya a conectar.
      _inMemoryRefreshToken = null;
      // CF-9 B-1: el estado se vacía antes de esperar, para que un `signIn`
      // que entre durante el borrado caiga en `server == null`.
      state = SessionState(
        phase: ConnectionPhase.disconnected,
        permissions: const <Permission>{},
        rememberDevice: false,
        activeSessions: const <Session>[],
        forgetFailed: cleared == TokenStoreClearResult.retained,
      );
      await ref.read(tokenStoreProvider).clearLastServerUrl();
    } finally {
      ref.read(sessionEndingProvider.notifier).set(isEnding: false);
    }
    await _forgetUserDeviceData(departingUserId);
    await _sweepArtworkDisk();
  }

  /// Revoca una sesión de dispositivo por su [Session.id]
  /// (`DELETE /me/sessions/{id}`, §7.5). Si es la propia sesión actual,
  /// equivale a cerrarla (el servidor ya la dio por revocada, así que no
  /// hace falta además `/auth/logout`).
  /// Devuelve `true` si el servidor confirmó la revocación y la respuesta sigue
  /// siendo de la sesión que la pidió. Antes devolvía
  /// `void` y quitaba la fila de la lista pasara lo que pasara: sin red, la
  /// sesión desaparecía de la pantalla, se anunciaba "Session signed out" y
  /// seguía viva en el servidor, reapareciendo al reabrir la app. Decirle al
  /// usuario que cerró una sesión que sigue abierta es peor que no ofrecer
  /// el botón.
  Future<bool> revokeSession(String id) async {
    final bool targetIsCurrent = state.activeSessions.any(
      (Session session) => session.id == id && session.isCurrent,
    );
    final ServerInfo? server = state.server;
    if (server == null) {
      return false;
    }
    final int entryEpoch = _sessionEpoch;
    final RevokeSessionResult result = await ref
        .read(authRepositoryProvider)
        .revokeSession(baseUrl: server.url, sessionId: id);
    if (result is! RevokeSessionSuccess) {
      return false;
    }
    // La sesión cambió mientras el servidor contestaba: la respuesta es de
    // otra sesión y no puede cerrar ni borrar la credencial de quien está
    // dentro ahora.
    if (_sessionEpoch != entryEpoch) {
      return false;
    }
    if (targetIsCurrent) {
      await _clearStoredCredentials();
      _inMemoryRefreshToken = null;
      _resetToAuthRequired();
      await _sweepArtworkDisk();
      return true;
    }
    // Se relee del servidor en vez de editar la lista en memoria: es la
    // misma fuente que la pintó, y así una revocación que el servidor
    // interpretó de otra forma no deja la pantalla contando una historia
    // distinta de la del servidor.
    await refreshActiveSessions();
    return true;
  }

  /// El identificador de este aparato (D-96), creándolo la primera vez.
  ///
  /// Lo genera el cliente con un CSPRNG y **no se deriva de nada del
  /// dispositivo**: la propuesta de usar la dirección MAC se descartó porque
  /// Android e iOS no la dan, porque hay una por interfaz y se aleatoriza
  /// por red -- produciría *más* duplicados, no menos -- y porque es un
  /// identificador de hardware rastreable entre aplicaciones que ADR-0006 §5
  /// excluye por principio.
  ///
  /// Devuelve `null` si no se pudo guardar. En ese caso **no se manda**: un
  /// identificador distinto en cada arranque no arregla nada y convertiría
  /// cada inicio de sesión en la revocación de una sesión que no es la misma.
  Future<String?> _deviceIdentifier() async {
    final TokenStore store = ref.read(tokenStoreProvider);
    final String? existing = await store.readDeviceId();
    if (existing != null && existing.isNotEmpty) {
      return existing;
    }
    final String generated = generateDeviceId();
    final TokenStoreWriteResult result = await store.writeDeviceId(generated);
    return result == TokenStoreWriteResult.saved ? generated : null;
  }

  /// Cierra en el servidor una sesión recién emitida que el cliente descarta
  /// (M29 §3.6), con **su** access token y hacia el servidor que lo emitió.
  ///
  /// No usa `logout`: el interceptor adjuntaría el Bearer de `state.tokens`,
  /// que está vacío o es de otra sesión, y cerraría esa otra. Nunca lanza,
  /// nunca se espera y un fallo no cambia nada: quedará una sesión que
  /// caducará sola. El token no se registra ni se incluye en ningún mensaje.
  void _closeOrphanSession(String baseUrl, String accessToken) {
    try {
      unawaited(
        ref
            .read(authRepositoryProvider)
            .logoutWithToken(baseUrl: baseUrl, accessToken: accessToken)
            .timeout(_logoutTimeout)
            .catchError((Object _) {}),
      );
    } catch (_) {
      // Contenedor ya liberado: nada que cerrar desde aquí.
    }
  }

  /// Pide `GET /me/bootstrap` y lo convierte en un [User], o `null` si no
  /// se pudo.
  ///
  /// **Nunca devuelve un usuario a medias.** Es toda la decisión de §11 P3:
  /// hasta M4, un conjunto de permisos vacío se interpretaba en ocho
  /// pantallas como "finge que es un Listener", así que un fallo aquí
  /// producía una app que funciona, se ve bien y esconde media instancia sin
  /// decir por qué. O sabemos quién eres, o no se entra.
  ///
  /// `avatarArtworkId` y `trackCount` **siguen siendo datos de
  /// demostración**, y hay que decirlo: el contrato de `/me/bootstrap` no
  /// los incluye. La foto es de M24b y el recuento de pistas sale del
  /// catálogo, que es M6. Ninguno de los dos se pinta hoy en ninguna
  /// pantalla, así que no engañan a nadie.
  ///
  /// `memberSince` **sí** viene del servidor desde la revisión de M5. Antes
  /// se tomaba del usuario de demostración, y eso sí se pintaba: una cuenta
  /// recién creada veía en su perfil el año de alta de otra.
  Future<User?> _loadBootstrap(String baseUrl) async {
    final int epoch = _sessionEpoch;
    final BootstrapResult result = await ref
        .read(authRepositoryProvider)
        .bootstrap(baseUrl: baseUrl);
    if (result is! BootstrapSuccess) {
      return null;
    }
    final BootstrapResponse body = result.response;
    // Siembra la versión de [reloadPermissions] con la del bootstrap inicial
    // (login y restauración): una primera relectura más vieja que ésta no debe
    // aplicarse. Sólo si la sesión no cambió durante la espera: un bootstrap
    // de una sesión superada no debe pisar la siembra de la sesión nueva.
    if (epoch == _sessionEpoch) {
      _appliedPermissionsEpoch = epoch;
      _appliedPermissionsVersion = body.permissionsVersion;
    }
    return mock_users.joel.copyWith(
      id: body.user.id,
      username: body.user.username,
      displayName: body.user.displayName,
      email: body.user.email,
      role: body.user.role,
      permissions: body.permissions,
      // Si el servidor no la manda -- uno anterior a este campo -- se deja
      // la que hubiera, que es preferible a inventar una fecha.
      memberSince: body.user.createdAt,
      avatarVersion: body.user.avatarVersion,
      // `mock_users.joel` no tiene foto, pero el servidor manda `null` cuando
      // no hay: no se hereda la del mock.
      clearAvatarVersion: body.user.avatarVersion == null,
    );
  }

  /// Tras `PATCH /me/profile` con `204`: el nombre nuevo se ve en el sitio. Un
  /// restablecimiento (`null`) vuelve al nombre de usuario, como hace el
  /// servidor.
  ///
  /// Los tres setters reciben el [userId] que el llamador capturó antes del
  /// `await`: si la sesión ya es de otro usuario cuando llega la respuesta, se
  /// ignora (si es el mismo, se aplica aunque la hoja se haya cerrado).
  void setDisplayName(String? displayName, {required String userId}) {
    final User? user = state.user;
    if (user == null || user.id != userId) {
      return;
    }
    state = state.copyWith(
      user: user.copyWith(displayName: displayName ?? user.username),
    );
  }

  /// Tras `PUT`/`DELETE /me/avatar`: la versión que devolvió el servidor, o
  /// `null` si ya no hay foto.
  void setAvatarVersion(String? version, {required String userId}) {
    final User? user = state.user;
    if (user == null || user.id != userId) {
      return;
    }
    state = state.copyWith(
      user: user.copyWith(
        avatarVersion: version,
        clearAvatarVersion: version == null,
      ),
    );
  }

  /// Tras `PATCH /me/email` con `204`: la fila «Email» de Account muestra el
  /// valor nuevo en el sitio, sin volver a pedir `/me/bootstrap`. Vacío = sin
  /// correo.
  void setEmail(String email, {required String userId}) {
    final User? user = state.user;
    if (user == null || user.id != userId) {
      return;
    }
    state = state.copyWith(user: user.copyWith(email: email));
  }

  /// Vuelve a pedir `GET /me/sessions` (§8.5: la pantalla "se rellena con
  /// `GET /me/sessions`"). Sin esto, la lista era la foto del instante del
  /// login: entrar desde otro dispositivo no aparecía nunca.
  Future<void> refreshActiveSessions() async {
    final ServerInfo? server = state.server;
    final User? user = state.user;
    if (server == null || user == null || state.tokens == null) {
      return;
    }
    // CF-8 F1: la época antes del `await`, y `state` leído después.
    final int fetchEpoch = _sessionEpoch;
    final List<Session> sessions = await _fetchActiveSessions(
      baseUrl: server.url,
      user: user,
    );
    if (_sessionEpoch != fetchEpoch) {
      return;
    }
    state = state.copyWith(activeSessions: sessions);
  }

  /// Revoca todas las sesiones salvo la actual (`scope: "others"`, §7.5).
  /// Sin control en la interfaz aprobada (P1); queda para quien la llame.
  Future<bool> revokeAllOtherSessions() async {
    final ServerInfo? server = state.server;
    if (server == null) {
      return false;
    }
    final RevokeSessionsResult result = await ref
        .read(authRepositoryProvider)
        .revokeSessions(baseUrl: server.url, scope: SessionRevokeScope.others);
    if (result is! RevokeSessionsSuccess) {
      return false;
    }
    await refreshActiveSessions();
    return true;
  }

  /// Revoca todas las sesiones, incluida la propia (`scope: "all"`, §6.2):
  /// "Sign out everywhere". Tras esto el portador queda fuera en el
  /// servidor; el cliente completa borrando la credencial local.
  ///
  /// Devuelve `true` si el cliente salió. Si el servidor no confirmó la
  /// revocación no se borra nada y devuelve `false`: las sesiones siguen vivas
  /// y decir lo contrario sería mentir. Excepción: un `401` de sesión ya muerta
  /// llega como fallo con `onSessionEnded` ya ejecutado; ahí el cliente ya salió
  /// y no hay nada que avisar.
  Future<bool> revokeAllSessions() {
    final Future<bool>? running = _revokeAllInFlight;
    // CF-14: otra época es otra sesión; B no se une a la petición de A.
    if (running != null && _revokeAllInFlightEpoch == _sessionEpoch) {
      return running;
    }
    late final Future<bool> started;
    started = _revokeAll().whenComplete(() {
      if (identical(_revokeAllInFlight, started)) {
        _revokeAllInFlight = null;
      }
    });
    _revokeAllInFlight = started;
    _revokeAllInFlightEpoch = _sessionEpoch;
    return started;
  }

  Future<bool>? _revokeAllInFlight;
  int _revokeAllInFlightEpoch = 0;

  Future<bool> _revokeAll() async {
    final String? departingUserId = state.user?.id;
    final ServerInfo? server = state.server;
    final int entryEpoch = _sessionEpoch;
    if (server != null) {
      final RevokeSessionsResult result = await ref
          .read(authRepositoryProvider)
          .revokeSessions(baseUrl: server.url, scope: SessionRevokeScope.all);
      if (result is! RevokeSessionsSuccess) {
        if (state.phase != ConnectionPhase.authenticated) {
          // 401 de sesion muerta: `onSessionEnded` ya borro la credencial (y
          // subio la epoca, por eso este caso se resuelve antes de mirarla),
          // pero la hoja prometio borrar tambien los datos del aparato.
          await _forgetUserDeviceData(departingUserId);
          return true;
        }
        return false;
      }
      // CF-14: si la sesion cambio mientras el servidor contestaba (volvio
      // atras, salio, entro otro usuario), esta respuesta es de otra sesion y
      // no puede borrar el almacen ni los datos del que esta dentro ahora.
      if (_sessionEpoch != entryEpoch) {
        // CF-15: si lo que subio la epoca fue la muerte de esta misma sesion
        // (otra peticion recibio 401), no hay nadie dentro y la hoja prometio
        // borrar los datos del aparato; solo con otro usuario ya dentro no se
        // toca nada.
        // Mientras `onSessionEnded` aun borra la fase sigue `authenticated`,
        // pero la bandera esta alta; con otro usuario dentro esta baja.
        if (state.phase != ConnectionPhase.authenticated ||
            ref.read(sessionEndingProvider)) {
          await _forgetUserDeviceData(departingUserId);
          return true;
        }
        return false;
      }
    }
    final TokenStoreClearResult cleared = await _clearStoredCredentials();
    _inMemoryRefreshToken = null;
    _resetToAuthRequired(
      forgetFailed: cleared == TokenStoreClearResult.retained,
    );
    await _forgetUserDeviceData(departingUserId);
    await _sweepArtworkDisk();
    return true;
  }

  /// Reanudación al arrancar (`docs/specifications/m4-sessions.md` §8.4):
  /// si hay una credencial guardada, entra sin pedir contraseña. Se apoya en
  /// [connect] para el *handshake* -- "si falla, como hoy" -- y solo intenta
  /// `POST /auth/refresh` cuando el servidor resultó alcanzable.
  ///
  /// | Resultado | Fase final |
  /// |---|---|
  /// | Sin credencial guardada | Sin cambios: quien llama decide (login) |
  /// | El almacén **no contesta** en todos los plazos | `storedSessionUnreadable`: no se borra nada y la pantalla de conexión lo dice |
  /// | *Handshake* falla | El de [connect] (`serverError`/`incompatible`/`disconnected`) |
  /// | Refresh `200` | `authenticated`, con las sesiones y el usuario reales |
  /// | Refresh `401` (de cualquier clase) | `authRequired`, **sin** mensaje: es lo normal tras 90 días |
  /// | Refresh sin respuesta (red) | `authRequired`, con el aviso de servidor inalcanzable, credencial conservada (R-C6) |
  Future<void> resume() async {
    if (state.phase == ConnectionPhase.authenticated) {
      // Ya hay una sesión viva -- llamar dos veces (por ejemplo, si algo
      // vuelve a montar el splash) no debe repetir el ciclo de arranque ni
      // gastar un refresco que nadie pidió.
      return;
    }
    // Dos `resume` a la vez harían dos refrescos con el mismo token, que el
    // servidor toma por robo: la segunda llamada se une a la primera.
    final Future<void>? running = _resumeInFlight;
    if (running != null) {
      return running;
    }
    final Future<void> started = _resume();
    _resumeInFlight = started;
    try {
      await started;
    } finally {
      _resumeInFlight = null;
    }
  }

  Future<void>? _resumeInFlight;

  Future<void> _resume() async {
    // Se captura al entrar: un `changeServer` o un `connect` durante la
    // lectura del almacén no lo vería una captura posterior.
    final int entryEpoch = _sessionEpoch;
    final int entryAttempt = _connectAttempt;
    final TokenStore tokenStore = ref.read(tokenStoreProvider);
    final StoredSessionRead stored = await tokenStore.readStoredSession();
    if (_sessionEpoch != entryEpoch || _connectAttempt != entryAttempt) {
      return;
    }
    if (stored is StoredSessionUnreadable) {
      // No es una ausencia: el almacén no contestó. Nada se borra, y la
      // pantalla de conexión lo dice y deja reintentar.
      state = SessionState(
        phase: state.phase,
        server: state.server,
        user: state.user,
        permissions: state.permissions,
        security: state.security,
        rememberDevice: false,
        activeSessions: state.activeSessions,
        storedSessionUnreadable: true,
      );
      return;
    }
    if (stored is! StoredSessionFound) {
      if (state.storedSessionUnreadable) {
        // Un reintento que ya obtiene respuesta: no hay sesión, y la marca
        // (que `copyWith` no conserva) deja de decir lo contrario.
        state = state.copyWith();
      }
      return;
    }
    final String refreshToken = stored.refreshToken;
    final SessionResumeInfo resumeInfo = stored.resumeInfo;

    final int? handshakeEpoch = await _runConnect(resumeInfo.serverUrl);
    if (handshakeEpoch == null) {
      // Otro `connect` o `changeServer` superó este intento, o el servidor se
      // rechazó: ya dejaron el estado que correspondía.
      return;
    }
    final ConnectionPhase afterHandshake = state.phase;
    if (afterHandshake != ConnectionPhase.authRequired &&
        afterHandshake != ConnectionPhase.serverOk) {
      // El handshake no llegó a un servidor utilizable: `connect` ya dejó el
      // estado y su mensaje, "como hoy" (§8.4 paso 1).
      return;
    }
    // Un `connect` pedido durante el refresco supera a este `resume`.
    final int attemptAfterHandshake = _connectAttempt;

    final RefreshResult result = await ref
        .read(authRepositoryProvider)
        .refresh(baseUrl: resumeInfo.serverUrl, refreshToken: refreshToken);
    // CF-9 M-2 / CF-10: si `changeServer` ocurrió durante el refresco, ni el
    // almacén ni el estado reciben nada de esta sesión, sea cual sea el
    // resultado: un `RefreshSessionEnded` tardío borraría la credencial de
    // otro usuario y un `RefreshUnavailable` pisaría `disconnected`.
    if (_sessionEpoch != handshakeEpoch ||
        _connectAttempt != attemptAfterHandshake) {
      if (result case RefreshSuccess(:final response)) {
        _closeOrphanSession(resumeInfo.serverUrl, response.accessToken);
      }
      return;
    }
    switch (result) {
      case RefreshSuccess(:final response):
        await _persistRefreshToken(response.refreshToken, remember: true);
        // CF-10: `changeServer` pudo terminar durante la escritura.
        if (_sessionEpoch != handshakeEpoch ||
            _connectAttempt != attemptAfterHandshake) {
          _closeOrphanSession(resumeInfo.serverUrl, response.accessToken);
          return;
        }
        // Mismo orden que en `signIn`, y por el mismo motivo: toda petición
        // autenticada necesita que el interceptor encuentre la credencial en
        // el estado. Y aquí empieza la época de esta sesión (CF-6).
        _sessionEpoch++;
        final int installedEpoch = _sessionEpoch;
        // CF-15: igual que en `signIn`, la sesion nueva baja la bandera.
        ref.read(sessionEndingProvider.notifier).set(isEnding: false);
        state = state.copyWith(
          tokens: AuthTokens(
            accessToken: response.accessToken,
            expiresIn: Duration(seconds: response.expiresInSeconds),
            sessionId: response.sessionId,
          ),
          // B6: el token nuevo ya está guardado y `rememberDevice` dice que
          // se recuerda; la memoria sigue mandando en `currentRefreshToken`
          // y el almacén es la reserva si ésta se vacía.
          rememberDevice: true,
        );

        final User? identified = await _loadBootstrap(resumeInfo.serverUrl);
        if (_sessionEpoch != installedEpoch) {
          return;
        }
        if (identified == null) {
          // §11 P3. La credencial **se conserva**: el refresco funcionó, así
          // que la sesión está viva y lo que ha fallado es otra cosa. Borrarla
          // aquí convertiría un tropiezo del servidor en tener que escribir
          // la contraseña otra vez.
          // `copyWith(tokens: null)` no borra (`??`): estado completo.
          // Sin tokens ni "recordar", el token en memoria ya no sirve a nadie.
          _inMemoryRefreshToken = null;
          state = SessionState(
            phase: state.phase,
            server: state.server,
            user: state.user,
            permissions: state.permissions,
            security: state.security,
            activeSessions: state.activeSessions,
            forgetFailed: state.forgetFailed,
            tokens: null,
            rememberDevice: false,
            errorMessage: AppStrings.loginProfileUnavailable,
          );
          return;
        }

        _startFreshArtworkStore();
        state = SessionState(
          phase: ConnectionPhase.authenticated,
          server: state.server,
          user: identified,
          permissions: identified.permissions,
          security: state.security,
          rememberDevice: true,
          errorMessage: null,
          activeSessions: const <Session>[],
          tokens: state.tokens,
        );
        // CF-8 F1: se lee `state` después del `await`, no antes (una foto
        // antigua restauraría la sesión que se cerró entretanto).
        final int fetchEpoch = _sessionEpoch;
        final List<Session> sessions = await _fetchActiveSessions(
          baseUrl: resumeInfo.serverUrl,
          user: identified,
        );
        if (_sessionEpoch != fetchEpoch) {
          return;
        }
        state = state.copyWith(activeSessions: sessions);
      case RefreshSessionEnded():
        // 401 de cualquier clase: "es lo normal tras 90 días", sin aviso.
        final Future<TokenStoreClearResult> clearing =
            _clearStoredCredentials();
        final int epochAfterClear = _sessionEpoch;
        await clearing;
        // Si la época avanzó durante el borrado, quien la subió reinicia y baja
        // la bandera: escribir aquí pisaría su estado.
        if (_sessionEpoch != epochAfterClear) {
          return;
        }
        // Al arrancar no hay usuario ni carátulas, y aquí no hay reinicio que
        // baje la bandera de cierre (CF14).
        ref.read(sessionEndingProvider.notifier).set(isEnding: false);
        state = state.copyWith(rememberDevice: false);
      case RefreshUnavailable():
        // R-C6: sin respuesta, la credencial se conserva y se explica que
        // fue la red, no una sesión rechazada.
        state = state.copyWith(errorMessage: AppStrings.loginServerUnreachable);
    }
  }
}

final NotifierProvider<SessionController, SessionState>
sessionControllerProvider = NotifierProvider<SessionController, SessionState>(
  SessionController.new,
);

/// Fase resultante de traducir un [HandshakeResult] más el [ServerInfo] que
/// se guarda con ella (`null` cuando no hubo respuesta interpretable que
/// anunciar, ver `_resolveOutcome`).
class _HandshakeOutcome {
  const _HandshakeOutcome(this.phase, this.server);

  final ConnectionPhase phase;
  final ServerInfo? server;
}

bool _setEquals<T>(Set<T> a, Set<T> b) {
  if (a.length != b.length) {
    return false;
  }
  return a.containsAll(b);
}

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
