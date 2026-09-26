/// Controlador de sesión: conexión al servidor, autenticación y
/// dispositivos activos (`m0-client-architecture.md` §6, bloque B3a).
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico. Sin
/// `StateNotifier` ni `StateProvider` (legacy en 3.x).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../app/layout_resolver.dart';
import '../data/api/auth_repository.dart';
import '../data/api/handshake_repository.dart';
import '../data/api/handshake_response.dart';
import '../data/api/handshake_result.dart';
import '../data/api/client_version.dart';
import '../data/api/login_result.dart';
import '../data/auth/token_store.dart';
import '../domain/auth_tokens.dart';
import '../domain/semver.dart';
import '../domain/session.dart';
import '../domain/user.dart';
import '../mock/mock_users.dart' as mock_users;
import '../ui/strings/app_strings.dart';
import 'downloads_controller.dart';
import 'import_controller.dart';
import 'lastfm_controller.dart';
import 'library_controller.dart';
import 'playback_controller.dart';
import 'preferences_controller.dart';
import 'queue_controller.dart';
import 'search_query_controller.dart';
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
    required this.activeSessions,
    this.tokens,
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
      activeSessions = const <Session>[],
      tokens = null;

  final ConnectionPhase phase;
  final ServerInfo? server;
  final User? user;
  final Set<Permission> permissions;
  final ConnectionSecurity? security;
  final bool rememberDevice;
  final String? errorMessage;
  final List<Session> activeSessions;

  /// El access token de M3, **solo en memoria** (`docs/specifications/
  /// m3-login.md` §6.3): nadie fuera de este estado lo persiste. `null`
  /// mientras no haya sesión iniciada contra el servidor real.
  final AuthTokens? tokens;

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
        _listEquals(other.activeSessions, activeSessions) &&
        other.tokens == tokens;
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
    Object.hashAll(activeSessions),
    tokens,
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
class SessionController extends Notifier<SessionState> {
  @override
  SessionState build() => const SessionState.initial();

  /// Intenta conectar con [rawUrl]. Pasa por `checking` y resuelve según la
  /// tabla documentada en la cabecera de esta clase.
  Future<void> connect(String rawUrl) async {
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
          rememberDevice: state.rememberDevice,
          permissions: const <Permission>{},
          activeSessions: const <Session>[],
          errorMessage:
              'HTTP is not allowed for a remote server address. Use HTTPS.',
        );
        return;
      }

      final HandshakeResult result = await ref
          .read(handshakeRepositoryProvider)
          .fetchHandshake(url);
      final _HandshakeOutcome outcome = _resolveOutcome(result, url);
      state = SessionState(
        phase: outcome.phase,
        server: outcome.server,
        security: security,
        rememberDevice: state.rememberDevice,
        permissions: const <Permission>{},
        activeSessions: const <Session>[],
        errorMessage: outcome.phase == ConnectionPhase.serverError
            ? 'Could not reach the server at $url'
            : null,
      );
    } catch (_) {
      // Red de seguridad final (B1, revisión M2, capa 3): pase lo que pase
      // en las dos capas de abajo (parseo tolerante en `HandshakeResponse`,
      // catch de último recurso en `fetchHandshake`), `connect` no puede
      // dejar la fase colgada en `checking` para siempre. Mismo cubo y
      // mismo texto que cualquier otro fallo de handshake sin código
      // reconocible (§3.2): el botón de conectar vuelve a estar disponible.
      state = SessionState(
        phase: ConnectionPhase.serverError,
        security: state.security,
        rememberDevice: state.rememberDevice,
        permissions: const <Permission>{},
        activeSessions: const <Session>[],
        errorMessage: 'Could not reach the server at $rawUrl',
      );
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
        );

    switch (result) {
      case LoginSuccess(:final response):
        final User demoUser = mock_users.joel.copyWith(
          id: response.user.id,
          username: response.user.username,
          displayName: response.user.displayName,
        );
        state = SessionState(
          phase: ConnectionPhase.authenticated,
          server: (state.server ?? server).copyWith(
            serverVersion: _demoServerProductVersion,
          ),
          user: demoUser,
          permissions: demoUser.permissions,
          security: state.security,
          rememberDevice: rememberDevice,
          errorMessage: null,
          activeSessions: List<Session>.of(mock_users.currentUserSessions),
          tokens: AuthTokens(
            accessToken: response.accessToken,
            expiresIn: Duration(seconds: response.expiresInSeconds),
            sessionId: response.sessionId,
          ),
        );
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

  /// Nombre de dispositivo por defecto para `POST /api/v1/auth/login`
  /// (`docs/specifications/m3-login.md` §3.1, B5 revisión M3). El cliente no
  /// tiene forma de leer el modelo real del dispositivo sin añadir una
  /// dependencia nueva fuera de este alcance, así que ofrece una etiqueta
  /// legible por plataforma en vez de nada; el servidor ya sabe guardar
  /// `"Unknown device"` cuando `device_name` falta o llega vacío.
  String? _defaultDeviceName(String platformName) {
    switch (platformName) {
      case 'android':
        return 'Android device';
      case 'ios':
        return 'iPhone or iPad';
      case 'windows':
        return 'Windows PC';
      case 'macos':
        return 'Mac';
      case 'linux':
        return 'Linux PC';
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
    ref
      ..invalidate(libraryControllerProvider)
      ..invalidate(downloadsControllerProvider)
      ..invalidate(playbackControllerProvider)
      ..invalidate(queueControllerProvider)
      ..invalidate(lastFmControllerProvider)
      // Estos dos no se recalculan solos (leen con `ref.read` a propósito,
      // ver `lastfm_controller.dart`), así que invalidar su fuente no basta:
      // sin esto, la Home del siguiente usuario enseñaría los mixes y las
      // recomendaciones del anterior.
      ..invalidate(personalizedMixesProvider)
      ..invalidate(recommendationsProvider)
      ..invalidate(preferencesControllerProvider)
      ..invalidate(searchQueryControllerProvider)
      ..invalidate(importControllerProvider)
      // El panel de estados de demostración también es de quien lo tocó: un
      // rol forzado o una sección puesta en "error" no deben heredarse.
      ..invalidate(uiFlagsControllerProvider);
  }

  /// Reacción a la muerte de sesión detectada por `SessionInterceptor`
  /// (`docs/specifications/m4-sessions.md` §8.2, R-C5): un `401
  /// auth.session_revoked` en cualquier petición, o cualquier `401` al
  /// intentar refrescar. Borra la credencial persistida y vuelve a
  /// `authRequired` exactamente como [signOut] -- la sesión ya no vale, así
  /// que no hay `/auth/logout` que llamar --. No navega a ningún sitio: la
  /// pantalla que reacciona a `phase == authRequired` es de M4 paso 8.
  Future<void> onSessionEnded() async {
    await ref.read(tokenStoreProvider).clear();
    signOut();
  }

  /// Vuelve a `authRequired` y limpia usuario y permisos.
  void signOut() {
    _clearUserScopedState();
    state = SessionState(
      phase: ConnectionPhase.authRequired,
      server: state.server,
      user: null,
      permissions: const <Permission>{},
      security: state.security,
      rememberDevice: false,
      errorMessage: null,
      activeSessions: const <Session>[],
    );
  }

  /// Vuelve a `disconnected`, listo para escribir otra dirección.
  void changeServer() {
    _clearUserScopedState();
    state = const SessionState.initial();
  }

  /// Revoca una sesión de dispositivo por su [Session.id].
  void revokeSession(String id) {
    final bool targetIsCurrent = state.activeSessions.any(
      (Session session) => session.id == id && session.isCurrent,
    );
    if (targetIsCurrent) {
      // Revocar la propia sesión actual equivale a cerrarla.
      signOut();
      return;
    }
    state = state.copyWith(
      activeSessions: state.activeSessions
          .where((Session session) => session.id != id)
          .toList(),
    );
  }

  /// Revoca todas las sesiones salvo la actual.
  void revokeAllOtherSessions() {
    state = state.copyWith(
      activeSessions: state.activeSessions
          .where((Session session) => session.isCurrent)
          .toList(),
    );
  }

  /// Revoca todas las sesiones, incluida la propia: equivale a cerrar
  /// sesión.
  void revokeAllSessions() {
    signOut();
  }

  /// Solo para el panel de demostración de M0 (`m0-client-architecture.md`
  /// §8): recalcula `permissions` desde `rolePermissions` sin pasar por un
  /// servidor real. Es andamiaje de M0 y desaparece en cuanto exista un
  /// backend que asigne roles de verdad.
  void overrideRole(Role role) {
    state = state.copyWith(
      user: state.user?.copyWith(role: role),
      permissions: rolePermissions[role]!,
    );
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
