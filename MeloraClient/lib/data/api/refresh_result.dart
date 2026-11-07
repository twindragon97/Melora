/// Resultado de dominio de `AuthRepository.refresh`
/// (`docs/specifications/m4-sessions.md` §7.2 y §8.2): un conjunto cerrado de
/// tres resultados, deliberadamente más simple que `LoginResult`. Quien
/// decide qué hacer con cada uno es `SessionInterceptor`
/// (`docs/decisions/0016-...md` punto 3: esta capa solo traduce HTTP, sin
/// decidir ninguna regla de sesión).
library;

import 'refresh_response.dart';

/// Código de `401` cuando la cuenta está desactivada (M24a-2). Se distingue de
/// `auth.session_revoked` solo por el texto que ve el usuario.
const String accountDisabledCode = 'auth.account_disabled';

sealed class RefreshResult {
  const RefreshResult();
}

/// `200`, con el par nuevo ya parseado.
class RefreshSuccess extends RefreshResult {
  const RefreshSuccess(this.response);

  final RefreshResponse response;
}

/// `401`, con cualquier código (`auth.refresh_token_invalid`,
/// `auth.refresh_token_expired`, `auth.session_revoked`): el servidor no
/// distingue estos tres casos por diseño (§4.4) y el cliente hace lo mismo
/// con los tres, así que este resultado no los separa tampoco.
///
/// [isAccountDisabled] es la única distinción que sí se conserva: el servidor
/// contesta `auth.account_disabled` cuando la cuenta está desactivada, y la
/// pantalla de acceso lo dice con su propio texto en vez del genérico.
class RefreshSessionEnded extends RefreshResult {
  const RefreshSessionEnded({this.isAccountDisabled = false});

  final bool isAccountDisabled;
}

/// Cualquier otra cosa: sin respuesta (red, DNS, TLS, tiempo agotado),
/// `5xx`, `429`, `422`, `426`, o un `200` cuyo cuerpo no encaja con el
/// contrato. No es un `401`, así que no dice nada sobre si la sesión sigue
/// viva o no: el intento se puede repetir en la siguiente petición sin haber
/// arriesgado nada (R-C6).
class RefreshUnavailable extends RefreshResult {
  const RefreshUnavailable();
}
