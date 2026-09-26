/// Modelo del cuerpo `200` de `POST /api/v1/auth/refresh`
/// (`docs/specifications/m4-sessions.md` §7.2): el mismo cuerpo que el login
/// menos `user`, que no ha cambiado y que el cliente ya tiene. Parseo
/// tolerante a mano (ADR-0016 punto 9, ADR-0011 §1), igual que
/// `LoginResponse`: un campo que este modelo no lee se ignora, y cualquier
/// campo con un tipo inesperado cae a un valor por defecto seguro en vez de
/// lanzar.
library;

class RefreshResponse {
  const RefreshResponse({
    required this.accessToken,
    required this.tokenType,
    required this.expiresInSeconds,
    required this.refreshToken,
    required this.refreshExpiresInSeconds,
    required this.sessionId,
  });

  factory RefreshResponse.fromJson(Map<String, dynamic> json) {
    return RefreshResponse(
      accessToken: _stringOr(json['access_token'], ''),
      tokenType: _stringOr(json['token_type'], ''),
      expiresInSeconds: _intOr(json['expires_in'], 0),
      refreshToken: _stringOr(json['refresh_token'], ''),
      refreshExpiresInSeconds: _intOr(json['refresh_expires_in'], 0),
      sessionId: _stringOr(json['session_id'], ''),
    );
  }

  final String accessToken;
  final String tokenType;
  final int expiresInSeconds;
  final String refreshToken;
  final int refreshExpiresInSeconds;
  final String sessionId;

  /// Mismo criterio que `LoginResponse.isWellFormed` (B6, revisión M3): un
  /// `200` cuyo cuerpo no trae los cinco campos con contenido no es un
  /// refresco válido, aunque el HTTP haya sido `200`.
  bool get isWellFormed =>
      accessToken.isNotEmpty &&
      refreshToken.isNotEmpty &&
      sessionId.isNotEmpty &&
      expiresInSeconds > 0 &&
      refreshExpiresInSeconds > 0;

  /// Redactado a propósito: ni el access token ni el refresh token aparecen
  /// aquí.
  @override
  String toString() => 'RefreshResponse(sessionId: $sessionId)';
}

String _stringOr(Object? value, String fallback) {
  return value is String ? value : fallback;
}

int _intOr(Object? value, int fallback) {
  return value is int ? value : fallback;
}
