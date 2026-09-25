/// Resultado de dominio de `AuthRepository.login`
/// (`docs/specifications/m3-login.md` §6.1): un conjunto cerrado de seis
/// resultados. Quien decide qué fase de sesión resulta de esto es
/// `SessionController`, no esta capa (ADR-0016 punto 3): aquí solo se
/// traduce HTTP, sin decidir ninguna regla de negocio.
library;

import 'login_response.dart';

sealed class LoginResult {
  const LoginResult();
}

/// `200`, con el cuerpo completo ya parseado. `SessionController` extrae de
/// aquí el `AuthTokens` y la identidad del usuario.
class LoginSuccess extends LoginResult {
  const LoginSuccess(this.response);

  final LoginResponse response;
}

/// `401 auth.invalid_credentials`: usuario inexistente, contraseña
/// incorrecta o cuenta no activa producen este mismo resultado, sin
/// distinción (§3.4 R1).
class LoginInvalidCredentials extends LoginResult {
  const LoginInvalidCredentials();
}

/// `429 rate_limited`, con el `Retry-After` de la respuesta.
class LoginRateLimited extends LoginResult {
  const LoginRateLimited(this.retryAfter);

  final Duration retryAfter;
}

/// `426 client.too_old`.
class LoginClientTooOld extends LoginResult {
  const LoginClientTooOld(this.minimumClientVersion);

  final String minimumClientVersion;
}

/// `5xx`, `problem+json` ilegible, o un `200` cuyo cuerpo no encaja con el
/// contrato (`LoginResponse.isWellFormed`).
class LoginServerError extends LoginResult {
  const LoginServerError();
}

/// Sin resolución, sin conexión, TLS inválido, tiempo de espera agotado.
class LoginUnreachable extends LoginResult {
  const LoginUnreachable();
}
