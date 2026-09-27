/// Prueba en vivo del ciclo de sesión de M4: MeloraClient contra un
/// MeloraServer levantado, con un Owner de verdad.
///
/// Por qué existe, y por qué en vivo: la batería con dobles pasa entera con
/// este camino roto. `FakeAuthRepository` no pasa por `dio`, así que nunca
/// ejerce el interceptor, y el interceptor es quien decide si una petición
/// lleva credencial. Una prueba que sustituye la capa donde está el fallo no
/// puede verlo. Esta usa el repositorio real, el `dio` real y el interceptor
/// real; lo único que se sustituye es el almacén seguro, porque su canal de
/// plataforma no existe en `flutter test`.
///
/// **Las credenciales no viven aquí** (`.claude/rules/security.md`):
///
///   flutter test test_live/session_lifecycle_live_test.dart \
///     --dart-define=MELORA_LIVE_USERNAME=`usuario` \
///     --dart-define=MELORA_LIVE_PASSWORD=`contraseña`
///
/// Si faltan, **falla**; no se omite.
///
/// **Un fichero por ejecución.** El servidor corta en el sexto intento de
/// login por minuto, y entre este fichero y `login_live_test.dart` se juntan
/// más de cinco. No se toca ese límite para que las pruebas vayan cómodas:
/// bajar una defensa de producción para que el andamiaje no moleste es
/// justamente el error que la revisión de M4 encontró en otra comprobación.
/// El contador vive en la memoria del proceso, así que entre fichero y
/// fichero basta con `docker compose restart api`.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/auth/token_store.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';

import '../test/support/fake_token_store.dart';

const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);
const String _username = String.fromEnvironment('MELORA_LIVE_USERNAME');
const String _password = String.fromEnvironment('MELORA_LIVE_PASSWORD');

void main() {
  setUpAll(() {
    expect(
      _username.isNotEmpty && _password.isNotEmpty,
      isTrue,
      reason:
          'Faltan las credenciales. Ejecuta:\n'
          '  flutter test test_live/session_lifecycle_live_test.dart '
          '--dart-define=MELORA_LIVE_USERNAME=<usuario> '
          '--dart-define=MELORA_LIVE_PASSWORD=<contraseña>',
    );
  });

  ({ProviderContainer container, FakeTokenStore store}) newContainer() {
    final FakeTokenStore store = FakeTokenStore();
    final ProviderContainer container = ProviderContainer(
      overrides: [tokenStoreProvider.overrideWithValue(store)],
    );
    // Cerrar la sesión al terminar, **antes** de desechar el contenedor.
    // Estas pruebas inician sesión de verdad contra el servidor del owner, y
    // sin esto cada ejecución le dejaba dispositivos fantasma en su lista de
    // Ajustes: el cliente se olvidaba de ellos, pero el servidor los mantenía
    // vivas 24 horas. Una prueba que ensucia el entorno del usuario que la
    // paga está mal escrita aunque pase.
    addTearDown(() async {
      final SessionController controller = container.read(
        sessionControllerProvider.notifier,
      );
      if (container.read(sessionControllerProvider).tokens != null) {
        await controller.signOut();
      }
      container.dispose();
    });
    return (container: container, store: store);
  }

  Future<void> signIn(
    ProviderContainer container, {
    required bool rememberDevice,
  }) async {
    final SessionController controller = container.read(
      sessionControllerProvider.notifier,
    );
    await controller.connect(_serverUrl);
    await controller.signIn(
      username: _username,
      password: _password,
      rememberDevice: rememberDevice,
    );
  }

  test(
    'entrar con "Remember this device" guarda la credencial y trae la lista '
    'de dispositivos',
    () async {
      // Las dos mitades del mismo fallo, en un solo login: los dos síntomas
      // que tenía M4 antes de la revisión salían de la misma causa -- la
      // lista se pedía antes de que el estado tuviera el token, así que la
      // petición iba sin credencial y el interceptor daba la sesión por
      // muerta, borrando lo recién guardado.
      final (:ProviderContainer container, :FakeTokenStore store) = newContainer();

      await signIn(container, rememberDevice: true);

      final SessionState state = container.read(sessionControllerProvider);
      expect(state.phase, ConnectionPhase.authenticated);
      expect(
        store.hasRefreshToken,
        isTrue,
        reason: 'El refresh token no sobrevivió al propio inicio de sesión.',
      );
      expect(
        store.clearCalls,
        0,
        reason:
            'Algo dio la sesión por terminada durante un login correcto y '
            'borró el almacén.',
      );
      expect(store.resumeInfo?.username, _username);
      expect(
        state.activeSessions,
        isNotEmpty,
        reason: 'La lista de sesiones llegó vacía tras un login correcto.',
      );
      expect(state.activeSessions.any((Session s) => s.isCurrent), isTrue);
    },
  );

  test('sin marcar la casilla no se guarda nada en el almacén', () async {
    final (:ProviderContainer container, :FakeTokenStore store) = newContainer();

    await signIn(container, rememberDevice: false);

    expect(container.read(sessionControllerProvider).phase,
        ConnectionPhase.authenticated);
    // §5: sin la casilla, el refresh token vive solo en memoria y muere con
    // la app. La otra mitad de la promesa, y la que demuestra que la casilla
    // decide de verdad.
    expect(store.hasRefreshToken, isFalse);
    expect(store.resumeInfo, isNull);
  });

  test('reanudar con la credencial guardada entra sin contraseña', () async {
    final (:ProviderContainer container, :FakeTokenStore store) = newContainer();
    await signIn(container, rememberDevice: true);
    expect(store.hasRefreshToken, isTrue);

    // Segunda "ejecución de la app": contenedor nuevo, mismo almacén.
    final ProviderContainer restarted = ProviderContainer(
      overrides: [tokenStoreProvider.overrideWithValue(store)],
    );
    addTearDown(() async {
      if (restarted.read(sessionControllerProvider).tokens != null) {
        await restarted.read(sessionControllerProvider.notifier).signOut();
      }
      restarted.dispose();
    });
    await restarted.read(sessionControllerProvider.notifier).resume();

    final SessionState state = restarted.read(sessionControllerProvider);
    expect(
      state.phase,
      ConnectionPhase.authenticated,
      reason: 'La app no reanudó la sesión con la credencial guardada.',
    );
    expect(state.user?.username, _username);
    // La rotación del refresco deja una credencial nueva guardada: si el
    // almacén quedara con la vieja, el siguiente arranque fallaría.
    expect(store.hasRefreshToken, isTrue);
  });

  test('cerrar sesión borra la credencial guardada', () async {
    final (:ProviderContainer container, :FakeTokenStore store) = newContainer();
    await signIn(container, rememberDevice: true);
    expect(store.hasRefreshToken, isTrue);

    await container.read(sessionControllerProvider.notifier).signOut();

    expect(container.read(sessionControllerProvider).phase,
        ConnectionPhase.authRequired);
    expect(store.hasRefreshToken, isFalse);
    expect(store.resumeInfo, isNull);
  });
}
