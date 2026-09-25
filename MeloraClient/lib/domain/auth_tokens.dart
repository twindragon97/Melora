/// Token de acceso de la sesión (`docs/specifications/m3-login.md` §6.1 y
/// §6.3). Vive **solo en memoria**, dentro de `SessionState`: nadie lo
/// escribe en disco, en `SharedPreferences` ni en el almacenamiento seguro
/// del sistema -- eso es el refresh token de M4. Dart puro: prohibido
/// importar Flutter en `domain/`.
library;

class AuthTokens {
  const AuthTokens({
    required this.accessToken,
    required this.expiresIn,
    required this.sessionId,
  });

  /// Cadena opaca de 256 bits de entropía (ADR-0006 §5). Nunca se expone por
  /// [toString]: un `print` de estado o un volcado en una excepción no debe
  /// entregar la credencial.
  final String accessToken;

  /// Vida del access token desde su emisión (900 s por defecto,
  /// `docs/specifications/m3-login.md` §3.2).
  final Duration expiresIn;

  /// UUID de la fila de sesión (`docs/specifications/m3-login.md` §3.2): el
  /// cliente lo necesita en M4 para reconocer su propia sesión en la lista de
  /// dispositivos.
  final String sessionId;

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is AuthTokens &&
        other.accessToken == accessToken &&
        other.expiresIn == expiresIn &&
        other.sessionId == sessionId;
  }

  @override
  int get hashCode => Object.hash(accessToken, expiresIn, sessionId);

  /// Redactado a propósito (`docs/specifications/m3-login.md` §6.1): ni el
  /// access token ni nada que permita reconstruirlo aparece aquí.
  @override
  String toString() =>
      'AuthTokens(sessionId: $sessionId, expiresIn: $expiresIn)';
}
