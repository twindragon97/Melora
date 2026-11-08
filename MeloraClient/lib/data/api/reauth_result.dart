/// Resultado de `POST /api/v1/auth/reauth` (M24a-4, D-339). Mismo patrón
/// cerrado que `ChangeEmailResult`: esta capa traduce HTTP y la hoja decide
/// qué mostrar.
library;

sealed class ReauthResult {
  const ReauthResult();
}

/// `200 {"reauthenticated_at", "fresh_for_seconds"}`. El cliente no necesita
/// el cuerpo: el servidor es quien mide la frescura.
class ReauthSuccess extends ReauthResult {
  const ReauthSuccess();
}

/// `403 auth.invalid_current_password`. Es un `403`, no un `401`: no cierra la
/// sesión.
class ReauthWrongPassword extends ReauthResult {
  const ReauthWrongPassword();
}

/// `429 rate_limited`, con la espera de `Retry-After`.
class ReauthRateLimited extends ReauthResult {
  const ReauthRateLimited(this.retryAfter);

  final Duration retryAfter;
}

/// `503 unavailable`.
class ReauthUnavailable extends ReauthResult {
  const ReauthUnavailable();
}

/// Sin respuesta o cualquier código que este cliente no conozca.
class ReauthFailure extends ReauthResult {
  const ReauthFailure();
}
