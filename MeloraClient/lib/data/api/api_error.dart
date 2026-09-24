/// Error de dominio traducido desde HTTP (`docs/decisions/0016-…` puntos 3 y
/// 4). La UI decide el texto a partir de [code], nunca de [detail]: `detail`
/// es solo diagnóstico neutro, tal y como llega del `problem+json` del
/// servidor (ADR-0011 §2).
library;

/// Cae aquí cualquier fallo que no traiga un `code` reconocible: sin
/// conexión, tiempo de espera agotado, TLS inválido, o una respuesta 5xx sin
/// cuerpo `problem+json` interpretable. La UI lo trata como fallo genérico
/// de red.
const String kApiErrorCodeNetwork = 'network_error';

/// Un 200 cuya forma no es la de un handshake (por ejemplo, JSON sin las
/// claves esperadas, o un cuerpo que no es JSON en absoluto): hay algo ahí,
/// pero no es un servidor Melora reconocible.
const String kApiErrorCodeInvalidResponse = 'invalid_response';

class ApiError {
  const ApiError({required this.code, this.status, this.detail});

  /// El contrato estable (ADR-0011 §2): `client.too_old`, `rate_limited`,
  /// `api.version_unsupported`, `validation_error`, o uno de los cubos
  /// locales de arriba cuando no hay `problem+json` que traducir.
  final String code;

  /// Código HTTP, cuando lo hay. `null` para errores que nunca llegaron a
  /// tener una respuesta (timeout, sin conexión).
  final int? status;

  /// Texto de diagnóstico del servidor. Nunca se muestra tal cual al
  /// usuario.
  final String? detail;

  @override
  String toString() => 'ApiError(code: $code, status: $status)';
}
