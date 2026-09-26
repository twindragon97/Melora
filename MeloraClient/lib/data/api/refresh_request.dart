/// Cuerpo de `POST /api/v1/auth/refresh` (`docs/specifications/
/// m4-sessions.md` §7.2). El token va en el cuerpo, nunca en la URL ni en
/// una cabecera propia: en la URL acabaría en logs de proxy e historiales.
library;

class RefreshRequest {
  const RefreshRequest({required this.refreshToken});

  final String refreshToken;

  Map<String, dynamic> toJson() {
    return <String, dynamic>{'refresh_token': refreshToken};
  }

  /// Redactado a propósito: es la credencial de vida más larga del sistema
  /// (`docs/decisions/0017-meloraclient-credential-storage.md`); nunca debe
  /// aparecer en un `print` de depuración ni en el mensaje de una excepción.
  @override
  String toString() => 'RefreshRequest(refreshToken: <redacted>)';
}
