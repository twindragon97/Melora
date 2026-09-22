/// Controlador de sesión: conexión al servidor, autenticación y
/// dispositivos activos (`m0-client-architecture.md` §6, bloque B3a).
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico. Sin
/// `StateNotifier` ni `StateProvider` (legacy en 3.x).
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/session.dart';
import '../domain/user.dart';
import '../mock/mock_users.dart' as mock_users;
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
      activeSessions = const <Session>[];

  final ConnectionPhase phase;
  final ServerInfo? server;
  final User? user;
  final Set<Permission> permissions;
  final ConnectionSecurity? security;
  final bool rememberDevice;
  final String? errorMessage;
  final List<Session> activeSessions;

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
        _listEquals(other.activeSessions, activeSessions);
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
/// Tabla de URLs de demostración usada por [connect] (sin red real, M0):
///
/// | Fragmento en la URL (case-insensitive)        | Fase resultante              |
/// |-------------------------------------------------|-------------------------------|
/// | contiene `unreachable`                          | `ConnectionPhase.serverError`  |
/// | contiene `old`                                   | `ConnectionPhase.incompatible` |
/// | cualquier otra URL (incluida la URL real del mock, `currentServerInfo.url`) | `ConnectionPhase.authRequired` |
///
/// La fase `serverOk` (servidor encontrado, sin login) no tiene URL de
/// demo propia en esta tabla: como `authenticationRequired` es siempre
/// `true` en el servidor mock, no hay una URL "real" que la produzca. Se
/// alcanza forzándola desde el panel `M0 demo states`
/// (`uiFlagsControllerProvider.forcedConnectionPhase`), igual que el resto
/// de estados transversales de conexión (`m0-client-architecture.md` §8).
///
/// Si [detectSecurity] resuelve `httpRemoteRejected` (`D-48`), la conexión
/// **no se establece** en absoluto: la fase vuelve a `disconnected` con
/// `errorMessage`, sin consultar la tabla anterior. No existe ninguna
/// opción de ignorar certificados ni de continuar de todos modos.
class SessionController extends Notifier<SessionState> {
  @override
  SessionState build() => const SessionState.initial();

  /// Intenta conectar con [url]. Pasa por `checking` y resuelve según la
  /// tabla documentada en la cabecera de esta clase.
  void connect(String rawUrl) {
    state = state.copyWith(phase: ConnectionPhase.checking, errorMessage: null);

    // Se guarda ya normalizada: a partir de aquí la dirección siempre lleva
    // esquema explícito, y nadie más tiene que adivinarlo.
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

    final ConnectionPhase resolvedPhase = _resolveDemoPhase(url);
    state = SessionState(
      phase: resolvedPhase,
      server: _serverInfoFor(resolvedPhase, url),
      security: security,
      rememberDevice: state.rememberDevice,
      permissions: const <Permission>{},
      activeSessions: const <Session>[],
      errorMessage: resolvedPhase == ConnectionPhase.serverError
          ? 'Could not reach the server at $url'
          : null,
    );
  }

  ConnectionPhase _resolveDemoPhase(String url) {
    final String normalized = url.toLowerCase();
    if (normalized.contains('unreachable')) {
      return ConnectionPhase.serverError;
    }
    if (normalized.contains('old')) {
      return ConnectionPhase.incompatible;
    }
    return ConnectionPhase.authRequired;
  }

  ServerInfo? _serverInfoFor(ConnectionPhase phase, String url) {
    switch (phase) {
      case ConnectionPhase.serverError:
        // Sin servidor que anuncie nada: no se pudo alcanzar.
        return null;
      case ConnectionPhase.incompatible:
        // El servidor exige un cliente más nuevo del que M0 finge ser.
        return mock_users.currentServerInfo.copyWith(
          url: url,
          minimumClientVersion: '99.0.0',
        );
      default:
        return mock_users.currentServerInfo.copyWith(url: url);
    }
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

  /// Valida contra las constantes del mock (`mock_users.mockUsername`,
  /// `mock_users.mockPassword`). Con credenciales incorrectas deja
  /// `errorMessage` y no cambia de fase.
  void signIn({
    required String username,
    required String password,
    required bool rememberDevice,
  }) {
    if (username != mock_users.mockUsername ||
        password != mock_users.mockPassword) {
      state = state.copyWith(errorMessage: 'Incorrect username or password');
      return;
    }

    final User user = mock_users.joel;
    final ServerInfo server = (state.server ?? mock_users.currentServerInfo)
        .copyWith(serverVersion: _demoServerProductVersion);

    state = SessionState(
      phase: ConnectionPhase.authenticated,
      server: server,
      user: user,
      permissions: user.permissions,
      security: state.security,
      rememberDevice: rememberDevice,
      errorMessage: null,
      activeSessions: List<Session>.of(mock_users.currentUserSessions),
    );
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
