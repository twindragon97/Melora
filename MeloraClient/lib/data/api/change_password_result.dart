/// Resultado de `POST /api/v1/me/password` (`docs/specifications/m24a-users.md`
/// §0.3 y §1.6). Mismo patrón cerrado que `LoginResult`: esta capa traduce
/// HTTP, y la pantalla decide qué mostrar y dónde.
library;

sealed class ChangePasswordResult {
  const ChangePasswordResult();
}

/// `204`. La sesión actual sigue; las demás quedan revocadas.
class ChangePasswordSuccess extends ChangePasswordResult {
  const ChangePasswordSuccess();
}

/// `400 auth.password_policy`. [message] es el `detail` del servidor, que es
/// quien conoce la política real (longitud, lista de denegación...).
class ChangePasswordPolicyViolation extends ChangePasswordResult {
  const ChangePasswordPolicyViolation(this.message);

  final String message;
}

/// `403 auth.invalid_current_password`. Es un `403`, no un `401`: no cierra la
/// sesión, y el error se pinta bajo el campo de la contraseña actual.
class ChangePasswordWrongCurrent extends ChangePasswordResult {
  const ChangePasswordWrongCurrent();
}

/// `429 rate_limited`.
class ChangePasswordRateLimited extends ChangePasswordResult {
  const ChangePasswordRateLimited();
}

/// Sin respuesta, `5xx` o cualquier código que este cliente no conozca.
class ChangePasswordFailure extends ChangePasswordResult {
  const ChangePasswordFailure();
}
