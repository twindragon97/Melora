/// Token de acceso de la sesión. Vive **solo en memoria**, dentro de `SessionState`: nadie lo
/// escribe en disco, en `SharedPreferences` ni en el almacenamiento seguro
/// del sistema -- eso es el refresh token. Dart puro: prohibido
/// importar Flutter en `domain/`.
library;

class AuthTokens {
  const AuthTokens({
    required this.accessToken,
    required this.expiresIn,
    required this.sessionId,
  });

  /// Cadena opaca de 256 bits de entropía. Nunca se expone por
  /// [toString]: un `print` de estado o un volcado en una excepción no debe
  /// entregar la credencial.
  final String accessToken;

  /// Vida del access token desde su emisión (900 s por defecto).
  final Duration expiresIn;

  /// UUID de la fila de sesión: el
  /// cliente lo necesita para reconocer su propia sesión en la lista de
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

  /// Redactado a propósito: ni el
  /// access token ni nada que permita reconstruirlo aparece aquí.
  @override
  String toString() =>
      'AuthTokens(sessionId: $sessionId, expiresIn: $expiresIn)';
}
