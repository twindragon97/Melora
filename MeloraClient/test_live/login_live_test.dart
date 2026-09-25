/// Prueba de integración real del login: MeloraClient contra un MeloraServer
/// levantado, con un Owner de verdad en la base de datos.
///
/// Todo lo demás del login se prueba con dobles, que es lo correcto para una
/// batería que debe correr sin infraestructura. Esta es la única que demuestra
/// que el contrato del cliente y el del servidor **se encuentran de verdad**:
/// que el `code` que emite el servidor es el que el cliente interpreta, y que
/// un login correcto deja la sesión donde debe.
///
/// **Las credenciales no viven aquí.** Poner una contraseña en un fichero
/// versionado es exactamente lo que `.claude/rules/security.md` prohíbe, así
/// que se pasan al ejecutar:
///
///   flutter test test_live/login_live_test.dart \
///     --dart-define=MELORA_LIVE_USERNAME=<usuario> \
///     --dart-define=MELORA_LIVE_PASSWORD=<contraseña>
///
/// Si faltan, la prueba **falla** con instrucciones; no se omite. Una prueba
/// de integración que se salta sola cuando le falta su dependencia es la que
/// se queda callada el día que el contrato se rompe.
library;

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:melora_client/app/layout_resolver.dart';
import 'package:melora_client/data/api/api_client.dart';
import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/login_result.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/state/session_controller.dart';

const String _serverUrl = String.fromEnvironment(
  'MELORA_LIVE_SERVER_URL',
  defaultValue: 'http://localhost:8000',
);
const String _username = String.fromEnvironment('MELORA_LIVE_USERNAME');
const String _password = String.fromEnvironment('MELORA_LIVE_PASSWORD');

void main() {
  late AuthRepository repository;

  setUpAll(() {
    expect(
      _username.isNotEmpty && _password.isNotEmpty,
      isTrue,
      reason:
          'Faltan las credenciales. Ejecuta:\n'
          '  flutter test test_live/login_live_test.dart '
          '--dart-define=MELORA_LIVE_USERNAME=<usuario> '
          '--dart-define=MELORA_LIVE_PASSWORD=<contraseña>',
    );
    repository = DioAuthRepository(
      createMeloraDio(platformName: LayoutResolver.platformName()),
    );
  });

  test('un login correcto contra el servidor real devuelve una sesión', () async {
    final LoginResult result = await repository.login(
      baseUrl: _serverUrl,
      username: _username,
      password: _password,
      rememberDevice: false,
    );

    expect(
      result,
      isA<LoginSuccess>(),
      reason:
          'No se pudo iniciar sesión en $_serverUrl con el usuario indicado. '
          '¿Está levantado el stack y creado el Owner?',
    );
    final LoginSuccess success = result as LoginSuccess;
    expect(success.response.accessToken, isNotEmpty);
    expect(success.response.sessionId, isNotEmpty);
    // 900 s es lo que fija la especificación de M3; si el servidor cambia el
    // TTL sin que el cliente se entere, esto lo detecta.
    expect(success.response.expiresInSeconds, 900);
  });

  test('una contraseña incorrecta llega como credenciales inválidas', () async {
    final LoginResult result = await repository.login(
      baseUrl: _serverUrl,
      username: _username,
      password: 'esta-no-es-la-buena-12345',
      rememberDevice: false,
    );

    // El servidor responde 401 con `code: auth.invalid_credentials`; lo que
    // esta prueba fija es que el cliente lo traduce a ese resultado concreto
    // y no a un error genérico de servidor.
    expect(result, isA<LoginInvalidCredentials>());
  });

  test('un usuario inexistente es indistinguible de una contraseña mala', () async {
    final LoginResult result = await repository.login(
      baseUrl: _serverUrl,
      username: 'no-existe-este-usuario',
      password: 'esta-no-es-la-buena-12345',
      rememberDevice: false,
    );

    expect(result, isA<LoginInvalidCredentials>());
  });

  test('un login correcto deja la sesión autenticada', () async {
    final ProviderContainer container = ProviderContainer();
    addTearDown(container.dispose);
    final SessionController controller = container.read(
      sessionControllerProvider.notifier,
    );

    await controller.connect(_serverUrl);
    await controller.signIn(
      username: _username,
      password: _password,
      rememberDevice: false,
    );

    final SessionState state = container.read(sessionControllerProvider);
    expect(state.phase, ConnectionPhase.authenticated);
    expect(state.tokens, isNotNull);
    // El token vive solo en memoria en M3 (§6): lo que se comprueba aquí es
    // que existe en el estado, no que se haya guardado en ningún sitio.
    expect(state.user?.username, _username);
  });
}
