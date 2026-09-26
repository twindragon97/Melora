/// Modelo del cuerpo `200` de `POST /api/v1/auth/login`
/// (`docs/specifications/m3-login.md` §3.2). Parseo tolerante a mano
/// (ADR-0016 punto 9: sin generación de código): un campo que este modelo no
/// lee se ignora, y cualquier campo con un tipo inesperado cae a un valor por
/// defecto seguro en vez de lanzar (ADR-0011 §1). `AuthRepository` decide,
/// aparte, si los campos obligatorios llegaron con contenido: este modelo
/// solo parsea, no valida (mismo reparto que `HandshakeResponse`).
library;

class LoginUserResponse {
  const LoginUserResponse({
    required this.id,
    required this.username,
    required this.displayName,
  });

  factory LoginUserResponse.fromJson(Map<String, dynamic> json) {
    return LoginUserResponse(
      id: _stringOr(json['id'], ''),
      username: _stringOr(json['username'], ''),
      displayName: _stringOr(json['display_name'], ''),
    );
  }

  final String id;
  final String username;
  final String displayName;
}

class LoginResponse {
  const LoginResponse({
    required this.accessToken,
    required this.tokenType,
    required this.expiresInSeconds,
    required this.sessionId,
    required this.user,
    required this.refreshToken,
    required this.refreshExpiresInSeconds,
  });

  /// `json['x'] as String? ?? ''` no cae al valor por defecto cuando la clave
  /// existe con un tipo distinto (B1, revisión M2, ya reproducido con el
  /// handshake): cada campo se comprueba con `is`, nunca con `as`.
  factory LoginResponse.fromJson(Map<String, dynamic> json) {
    final Object? userJson = json['user'];
    return LoginResponse(
      accessToken: _stringOr(json['access_token'], ''),
      tokenType: _stringOr(json['token_type'], ''),
      expiresInSeconds: _intOr(json['expires_in'], 0),
      sessionId: _stringOr(json['session_id'], ''),
      user: userJson is Map<String, dynamic>
          ? LoginUserResponse.fromJson(userJson)
          : const LoginUserResponse(id: '', username: '', displayName: ''),
      // M4 (`docs/specifications/m4-sessions.md` §7.1): cambio aditivo sobre
      // el cuerpo de M3, ya servido por el servidor real.
      refreshToken: _stringOr(json['refresh_token'], ''),
      refreshExpiresInSeconds: _intOr(json['refresh_expires_in'], 0),
    );
  }

  final String accessToken;
  final String tokenType;
  final int expiresInSeconds;
  final String sessionId;
  final LoginUserResponse user;
  final String refreshToken;
  final int refreshExpiresInSeconds;

  /// Contrato mínimo verificable sin ambigüedad: si el servidor respondió
  /// `200` pero cualquiera de estos campos falta o llegó vacío, el cuerpo "no
  /// encaja con el contrato" (`docs/specifications/m3-login.md` §6.1,
  /// `LoginServerError`), igual que un `product_id` inesperado invalida un
  /// handshake `200`.
  ///
  /// B6 (revisión M3): `expires_in` faltaba de esta lista. `_intOr` cae a `0`
  /// tanto si la clave no existe como si llega con otro tipo, así que sin
  /// este `> 0` un `200` sin `expires_in` (o con un tipo distinto) pasaba
  /// como bien formado y producía `AuthTokens(expiresIn: Duration.zero)`: una
  /// sesión que el cliente cree caducada desde el instante en que nace. Un
  /// TTL de sesión real nunca es cero ni negativo.
  bool get isWellFormed =>
      accessToken.isNotEmpty &&
      sessionId.isNotEmpty &&
      user.id.isNotEmpty &&
      user.username.isNotEmpty &&
      expiresInSeconds > 0 &&
      refreshToken.isNotEmpty &&
      refreshExpiresInSeconds > 0;

  /// Redactado a propósito: ni el access token ni el refresh token aparecen
  /// nunca en un `print` de depuración ni en el mensaje de una excepción.
  @override
  String toString() => 'LoginResponse(sessionId: $sessionId)';
}

String _stringOr(Object? value, String fallback) {
  return value is String ? value : fallback;
}

int _intOr(Object? value, int fallback) {
  return value is int ? value : fallback;
}
