// Doble de transporte para pruebas de `SessionController` y de cualquier
// pantalla que necesite sesión iniciada (M3): implementa `AuthRepository`
// sin tocar la red, así que estas pruebas nunca dependen de que haya un
// servidor levantado.

import 'package:melora_client/data/api/auth_repository.dart';
import 'package:melora_client/data/api/login_response.dart';
import 'package:melora_client/data/api/login_result.dart';

typedef LoginHandler =
    Future<LoginResult> Function({
      required String baseUrl,
      required String username,
      required String password,
      required bool rememberDevice,
      String? deviceName,
      String? platform,
    });

class FakeAuthRepository implements AuthRepository {
  FakeAuthRepository(this._handler);

  final LoginHandler _handler;

  @override
  Future<LoginResult> login({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
  }) => _handler(
    baseUrl: baseUrl,
    username: username,
    password: password,
    rememberDevice: rememberDevice,
    deviceName: deviceName,
    platform: platform,
  );
}

/// Cuerpo `200` válido por defecto (`docs/specifications/m3-login.md` §3.2),
/// con la identidad de `mock_users.joel`: las pruebas que no ejercitan el
/// mapeo del login en sí (navegación, descargas, sesiones activas...) solo
/// necesitan llegar a `authenticated` de forma fiable y reconocible.
LoginResponse buildLoginResponse({
  String accessToken = 'test-access-token',
  String tokenType = 'Bearer',
  int expiresInSeconds = 900,
  String sessionId = 'session-test',
  String userId = 'user-joel',
  String username = 'joel',
  String displayName = 'Joel',
}) {
  return LoginResponse(
    accessToken: accessToken,
    tokenType: tokenType,
    expiresInSeconds: expiresInSeconds,
    sessionId: sessionId,
    user: LoginUserResponse(
      id: userId,
      username: username,
      displayName: displayName,
    ),
  );
}

/// `LoginHandler` que ignora lo que se le manda y siempre devuelve
/// [result]: azúcar para las pruebas de `SessionController.signIn` que
/// ejercitan un único resultado de dominio (`docs/specifications/
/// m3-login.md` §6.1) sin repetir la firma completa del `typedef` en cada
/// caso.
LoginHandler alwaysReturning(LoginResult result) {
  return ({
    required String baseUrl,
    required String username,
    required String password,
    required bool rememberDevice,
    String? deviceName,
    String? platform,
  }) async => result;
}

/// `AuthRepository` que siempre autentica con éxito, devolviendo la
/// identidad de `mock_users.joel`. Para las pruebas que solo necesitan una
/// sesión iniciada, no el mapeo de resultados del login: se usa como
/// `authRepositoryProvider.overrideWithValue(alwaysSucceedingAuthRepository())`.
AuthRepository alwaysSucceedingAuthRepository() {
  return FakeAuthRepository(
    alwaysReturning(LoginSuccess(buildLoginResponse())),
  );
}
