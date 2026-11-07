/// Resultado de `PATCH /api/v1/me/email` (`docs/specifications/m24a-users.md`
/// §2.5). Mismo patrón cerrado que `ChangePasswordResult`: esta capa traduce
/// HTTP, y la pantalla decide qué mostrar y dónde.
library;

sealed class ChangeEmailResult {
  const ChangeEmailResult();
}

/// `204`. El correo queda cambiado, o quitado si se envió `null`.
class ChangeEmailSuccess extends ChangeEmailResult {
  const ChangeEmailSuccess();
}

/// `400 users.email_invalid`.
class ChangeEmailInvalid extends ChangeEmailResult {
  const ChangeEmailInvalid();
}

/// `403 auth.invalid_current_password`. Es un `403`, no un `401`: no cierra la
/// sesión, y el error se pinta bajo el campo de la contraseña.
class ChangeEmailWrongPassword extends ChangeEmailResult {
  const ChangeEmailWrongPassword();
}

/// `409 users.email_taken`.
class ChangeEmailTaken extends ChangeEmailResult {
  const ChangeEmailTaken();
}

/// `429 rate_limited`.
class ChangeEmailRateLimited extends ChangeEmailResult {
  const ChangeEmailRateLimited();
}

/// `503 unavailable`.
class ChangeEmailUnavailable extends ChangeEmailResult {
  const ChangeEmailUnavailable();
}

/// Sin respuesta o cualquier código que este cliente no conozca.
class ChangeEmailFailure extends ChangeEmailResult {
  const ChangeEmailFailure();
}
