/// Resultados de dominio de las cuatro operaciones de sesión de M4 que no
/// son login ni refresh (`docs/specifications/m4-sessions.md` §7.4 y §7.5):
/// `GET /me/sessions`, `DELETE /me/sessions/{id}` y `POST
/// /me/sessions/revoke`. Mismo patrón cerrado que `LoginResult` y
/// `RefreshResult` (ADR-0016 punto 3): esta capa solo traduce HTTP, sin
/// decidir ninguna regla de negocio.
library;

import 'session_list_response.dart';

sealed class SessionListResult {
  const SessionListResult();
}

class SessionListSuccess extends SessionListResult {
  const SessionListSuccess(this.response);

  final SessionListResponse response;
}

/// Sin respuesta, `5xx`, o un `200` que no encaja con el contrato. Un `401`
/// nunca llega aquí sin más: `SessionInterceptor` ya lo convierte en un
/// reintento con el token nuevo o en `onSessionEnded`.
class SessionListFailure extends SessionListResult {
  const SessionListFailure();
}

/// `POST /api/v1/me/sessions/revoke` (§6.2, §7.5): el conjunto cerrado y
/// ampliable de forma aditiva que fija el contrato (ADR-0011 §5).
enum SessionRevokeScope {
  others,
  all;

  String get wireValue => switch (this) {
    SessionRevokeScope.others => 'others',
    SessionRevokeScope.all => 'all',
  };
}

sealed class RevokeSessionResult {
  const RevokeSessionResult();
}

class RevokeSessionSuccess extends RevokeSessionResult {
  const RevokeSessionSuccess();
}

class RevokeSessionFailure extends RevokeSessionResult {
  const RevokeSessionFailure();
}

sealed class RevokeSessionsResult {
  const RevokeSessionsResult();
}

class RevokeSessionsSuccess extends RevokeSessionsResult {
  const RevokeSessionsSuccess(this.revokedCount);

  final int revokedCount;
}

class RevokeSessionsFailure extends RevokeSessionsResult {
  const RevokeSessionsFailure();
}
