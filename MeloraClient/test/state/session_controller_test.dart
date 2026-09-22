// Pruebas de `SessionController` (bloque B3a): tabla de `connect`,
// `detectSecurity` (D-48), login correcto/incorrecto, `signOut` y gestión
// de sesiones activas (D-28), `overrideRole`.

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/user.dart';
import 'package:melora_client/mock/mock_users.dart';
import 'package:melora_client/state/lastfm_controller.dart';
import 'package:melora_client/state/library_controller.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/search_query_controller.dart';
import 'package:melora_client/state/session_controller.dart';

void main() {
  late ProviderContainer container;

  setUp(() {
    container = ProviderContainer();
    addTearDown(container.dispose);
  });

  SessionController notifier() =>
      container.read(sessionControllerProvider.notifier);

  group('connect: tabla de URLs de demostración', () {
    test('URL con "unreachable" -> serverError', () {
      notifier().connect('https://unreachable.melora.io');
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.serverError,
      );
    });

    test('URL con "old" -> incompatible', () {
      notifier().connect('https://old.melora.io');
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.incompatible,
      );
    });

    test('URL real del mock -> authRequired', () {
      notifier().connect(currentServerInfo.url);
      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authRequired);
      expect(state.server, isNotNull);
    });

    test('cualquier otra URL -> authRequired por defecto', () {
      notifier().connect('https://another-server.example.com');
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });
  });

  group('detectSecurity (D-48)', () {
    test('HTTPS remoto es válido', () {
      expect(
        notifier().detectSecurity('https://music.melora.io'),
        ConnectionSecurity.httpsRemote,
      );
    });

    test('HTTP en localhost es un aviso, no un rechazo', () {
      expect(
        notifier().detectSecurity('http://localhost:8080'),
        ConnectionSecurity.httpLocalUnencrypted,
      );
    });

    test('HTTP en red privada 192.168.x es un aviso', () {
      expect(
        notifier().detectSecurity('http://192.168.1.5'),
        ConnectionSecurity.httpLocalUnencrypted,
      );
    });

    test('HTTP remoto se rechaza', () {
      expect(
        notifier().detectSecurity('http://example.com'),
        ConnectionSecurity.httpRemoteRejected,
      );
    });

    test('connect con HTTP remoto no conecta: fase queda disconnected', () {
      notifier().connect('http://example.com');
      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.disconnected);
      expect(state.security, ConnectionSecurity.httpRemoteRejected);
      expect(state.errorMessage, isNotNull);
    });
  });

  group('signIn', () {
    test('credenciales correctas autentica y carga las sesiones activas', () {
      notifier().connect(currentServerInfo.url);
      notifier().signIn(
        username: mockUsername,
        password: mockPassword,
        rememberDevice: true,
      );

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(state.user?.username, 'joel');
      expect(state.permissions, joel.permissions);
      expect(state.rememberDevice, isTrue);
      expect(state.errorMessage, isNull);
      expect(state.activeSessions.length, currentUserSessions.length);
    });

    test('credenciales incorrectas deja errorMessage y no cambia de fase', () {
      notifier().connect(currentServerInfo.url);
      final ConnectionPhase phaseBefore = container
          .read(sessionControllerProvider)
          .phase;

      notifier().signIn(
        username: mockUsername,
        password: 'wrong-password',
        rememberDevice: false,
      );

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, phaseBefore);
      expect(state.errorMessage, isNotNull);
      expect(state.user, isNull);
    });
  });

  group('signOut', () {
    test('vuelve a authRequired y limpia usuario y permisos', () {
      notifier().connect(currentServerInfo.url);
      notifier().signIn(
        username: mockUsername,
        password: mockPassword,
        rememberDevice: true,
      );

      notifier().signOut();

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authRequired);
      expect(state.user, isNull);
      expect(state.permissions, isEmpty);
      expect(state.activeSessions, isEmpty);
    });
  });

  group('gestión de sesiones activas (D-28)', () {
    void signIn() {
      notifier().connect(currentServerInfo.url);
      notifier().signIn(
        username: mockUsername,
        password: mockPassword,
        rememberDevice: true,
      );
    }

    test('revocar una sesión no actual la quita y mantiene la sesión', () {
      signIn();
      final String otherSessionId = currentUserSessions
          .firstWhere((Session session) => !session.isCurrent)
          .id;

      notifier().revokeSession(otherSessionId);

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(
        state.activeSessions.any(
          (Session session) => session.id == otherSessionId,
        ),
        isFalse,
      );
      expect(state.activeSessions.length, currentUserSessions.length - 1);
    });

    test('revocar la sesión actual equivale a cerrar sesión', () {
      signIn();
      final String currentSessionId = currentUserSessions
          .firstWhere((Session session) => session.isCurrent)
          .id;

      notifier().revokeSession(currentSessionId);

      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired,
      );
    });

    test('revocar todas las demás deja solo la actual', () {
      signIn();
      notifier().revokeAllOtherSessions();

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(state.activeSessions.length, 1);
      expect(state.activeSessions.single.isCurrent, isTrue);
    });

    test('revocar todas las sesiones cierra también la propia', () {
      signIn();
      notifier().revokeAllSessions();

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authRequired);
      expect(state.activeSessions, isEmpty);
    });
  });

  group('overrideRole (panel M0 demo states)', () {
    test('recalcula los permisos efectivos desde rolePermissions', () {
      notifier().connect(currentServerInfo.url);
      notifier().signIn(
        username: mockUsername,
        password: mockPassword,
        rememberDevice: false,
      );
      expect(
        container.read(sessionControllerProvider).permissions,
        rolePermissions[Role.owner],
      );

      notifier().overrideRole(Role.listener);

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.permissions, rolePermissions[Role.listener]);
      expect(state.user?.role, Role.listener);
    });
  });

  group('cerrar sesión no deja datos privados detrás (D-03, D-83)', () {
    // El mock ya trae "me gusta" de fábrica, así que la huella no es "está
    // marcado" sino "ha cambiado respecto a lo que había".
    late Set<String> likedAtSignIn;

    /// Deja huella en todo lo que pertenece a la persona que entra.
    void leaveTracesOfCurrentUser() {
      notifier().connect(currentServerInfo.url);
      notifier().signIn(
        username: mockUsername,
        password: mockPassword,
        rememberDevice: true,
      );
      likedAtSignIn = Set<String>.of(
        container.read(libraryControllerProvider).likedTrackIds,
      );
      container
          .read(libraryControllerProvider.notifier)
          .toggleLike('track-back-in-black');
      container
          .read(playbackControllerProvider.notifier)
          .playTrack('track-back-in-black');
      container.read(lastFmControllerProvider.notifier).completeLinking('joel');
      container.read(searchQueryControllerProvider.notifier).set('metallica');
    }

    void expectNothingPrivateLeft() {
      expect(
        container.read(libraryControllerProvider).likedTrackIds,
        likedAtSignIn,
      );
      expect(container.read(playbackControllerProvider).currentTrackId, isNull);
      expect(container.read(lastFmControllerProvider).username, isNull);
      expect(container.read(searchQueryControllerProvider), isEmpty);
      expect(container.read(sessionControllerProvider).user, isNull);
    }

    test('signOut limpia biblioteca, reproducción, Last.fm y búsqueda', () {
      leaveTracesOfCurrentUser();
      expect(
        container.read(libraryControllerProvider).likedTrackIds,
        isNot(likedAtSignIn),
      );

      notifier().signOut();

      expectNothingPrivateLeft();
    });

    test('changeServer limpia lo mismo', () {
      leaveTracesOfCurrentUser();

      notifier().changeServer();

      expectNothingPrivateLeft();
      expect(
        container.read(sessionControllerProvider).phase,
        ConnectionPhase.disconnected,
      );
    });
  });
}
