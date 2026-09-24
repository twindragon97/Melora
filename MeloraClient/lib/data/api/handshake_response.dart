/// Modelo del cuerpo de `GET /api/v1/server` (`docs/specifications/
/// m2-handshake.md` §2.1). Parseo tolerante a mano (ADR-0016 punto 9: sin
/// generación de código): un campo que este modelo no lee simplemente se
/// ignora, y cualquier campo con un tipo inesperado cae a un valor por
/// defecto seguro en vez de lanzar (ADR-0011 §1, regla de compatibilidad
/// hacia delante).
library;

/// El único `product_id` que identifica un servidor Melora
/// (`docs/specifications/m2-handshake.md` §2.1).
const String kMeloraProductId = 'melora';

/// Mayores de API que este cliente sabe hablar. Una sola hoy; `api_version`
/// fuera de este conjunto es "servidor incompatible", no un error de
/// transporte (ADR-0011 §5).
const Set<String> kSupportedApiVersions = <String>{'v1'};

class HandshakeResponse {
  const HandshakeResponse({
    required this.productId,
    required this.apiVersion,
    required this.minimumClientVersion,
    required this.serverName,
    required this.authenticationRequired,
    required this.serverFeatures,
  });

  factory HandshakeResponse.fromJson(Map<String, dynamic> json) {
    return HandshakeResponse(
      productId: json['product_id'] as String? ?? '',
      apiVersion: json['api_version'] as String? ?? '',
      minimumClientVersion: json['minimum_client_version'] as String? ?? '',
      // Campo opcional del contrato (§2.1): si el servidor no lo configuró,
      // la clave no aparece en absoluto. Cadena vacía, nunca `null`, para no
      // ensuciar `ServerInfo.serverName` (no nulo en el dominio) con casos
      // especiales.
      serverName: json['server_name'] as String? ?? '',
      authenticationRequired: json['authentication_required'] as bool? ?? true,
      serverFeatures:
          (json['server_features'] as List<dynamic>?)
              ?.whereType<String>()
              .toList(growable: false) ??
          const <String>[],
    );
  }

  final String productId;
  final String apiVersion;
  final String minimumClientVersion;
  final String serverName;
  final bool authenticationRequired;
  final List<String> serverFeatures;
}
