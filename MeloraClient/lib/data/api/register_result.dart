/// Resultado de dominio de `AuthRepository.register`
/// (`docs/specifications/m24a-users.md` §4.3, bloque `register`). Igual que
/// [LoginResult], solo traduce HTTP; la sesión resultante la decide
/// `SessionController`.
library;

import 'login_response.dart';

sealed class RegisterResult {
  const RegisterResult();
}

/// `200`, con el mismo cuerpo que el login.
class RegisterSuccess extends RegisterResult {
  const RegisterSuccess(this.response);

  final LoginResponse response;
}

/// `400 auth.invitation_invalid`. Genérico a propósito: no dice si caducó,
/// se revocó o se usó.
class RegisterInvitationInvalid extends RegisterResult {
  const RegisterInvitationInvalid();
}

/// `400 auth.username_invalid`.
class RegisterUsernameInvalid extends RegisterResult {
  const RegisterUsernameInvalid();
}

/// `409 auth.username_taken`.
class RegisterUsernameTaken extends RegisterResult {
  const RegisterUsernameTaken();
}

/// `400 auth.password_policy`. [message] es el `detail` del servidor, que es
/// quien conoce la regla; vacío si no vino.
class RegisterPasswordPolicy extends RegisterResult {
  const RegisterPasswordPolicy(this.message);

  final String message;
}

/// `429 rate_limited`.
class RegisterRateLimited extends RegisterResult {
  const RegisterRateLimited(this.retryAfter);

  final Duration retryAfter;
}

/// `503 journal.unavailable`: el servidor no puede crear cuentas ahora.
class RegisterUnavailable extends RegisterResult {
  const RegisterUnavailable();
}

/// Sin red, `5xx` genérico, `problem+json` ilegible o un `200` que no encaja
/// con el contrato. Reintentable.
class RegisterFailure extends RegisterResult {
  const RegisterFailure();
}

/// Lo produce `SessionController`, no el repositorio: la cuenta se creó
/// (`200`), pero la sesión no llegó a quedar abierta (por ejemplo, el
/// bootstrap falló). Reintentar el registro daría `auth.invitation_invalid`,
/// así que el camino es iniciar sesión.
class RegisterSessionNotEstablished extends RegisterResult {
  const RegisterSessionNotEstablished();
}
