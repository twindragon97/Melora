// Sesión iniciada en memoria para pruebas que necesitan "quién está dentro"
// sin pasar por el servidor (p. ej. el acumulador de escuchas).

import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/state/session_controller.dart';

class FakeSignedInSession extends SessionController {
  static String? userId = 'user-a';

  @override
  SessionState build() => _stateIn(
    userId == null
        ? ConnectionPhase.authRequired
        : ConnectionPhase.authenticated,
  );

  SessionState _stateIn(ConnectionPhase phase) => SessionState(
    phase: phase,
    server: const ServerInfo(
      serverName: 'Melora',
      url: 'http://melora.test',
      productId: 'melora',
      apiVersion: 'v1',
      minimumClientVersion: '1.0.0',
      authenticationRequired: true,
      serverVersion: '1.4.0',
      serverFeatures: <String>[],
    ),
    user: userId == null ? null : _user(userId!),
    permissions: const <Permission>{},
    rememberDevice: false,
    activeSessions: const <Session>[],
  );

  void signInAs(String? id) {
    userId = id;
    state = build();
  }

  /// Fase transitoria (p. ej. `checking`) conservando al mismo usuario.
  void enterPhase(ConnectionPhase phase) => state = _stateIn(phase);
}

User _user(String id) => User(
  id: id,
  username: id,
  displayName: id,
  email: '$id@melora.test',
  role: Role.listener,
  permissions: const <Permission>{},
  avatarArtworkId: null,
  memberSince: DateTime.utc(2026),
  trackCount: 0,
);

/// Sesión iniciada con `library.manage.own`: lo que hace falta para dar like
/// (el permiso del Listener; sin él el servidor rechaza la escritura).
class FakeLibraryOwnerSession extends FakeSignedInSession {
  @override
  SessionState build() => super.build().copyWith(
    permissions: const <Permission>{Permission.libraryManageOwn},
  );
}
