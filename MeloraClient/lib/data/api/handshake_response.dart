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
    this.artworkProfiles = const <ArtworkProfile>[],
  });

  /// `json['x'] as String? ?? ''` **no** cae al valor por defecto cuando la
  /// clave existe con un tipo distinto: en Dart, un `as` fallido lanza,
  /// nunca produce `null` (B1, revisión M2, reproducido con
  /// `{'product_id': 123, ...}` -> `type 'int' is not a subtype of type
  /// 'String?'`). Por eso cada campo se comprueba con `is` en vez de `as`:
  /// esta factory cumple lo que promete el docstring del fichero ("cae a un
  /// valor por defecto en vez de lanzar") también cuando el campo existe
  /// pero con el tipo equivocado, no solo cuando falta.
  factory HandshakeResponse.fromJson(Map<String, dynamic> json) {
    return HandshakeResponse(
      productId: _stringOr(json['product_id'], ''),
      apiVersion: _stringOr(json['api_version'], ''),
      minimumClientVersion: _stringOr(json['minimum_client_version'], ''),
      // Campo opcional del contrato (§2.1): si el servidor no lo configuró,
      // la clave no aparece en absoluto. Cadena vacía, nunca `null`, para no
      // ensuciar `ServerInfo.serverName` (no nulo en el dominio) con casos
      // especiales.
      serverName: _stringOr(json['server_name'], ''),
      authenticationRequired: _boolOr(json['authentication_required'], true),
      serverFeatures: _stringListOr(json['server_features'], const <String>[]),
      artworkProfiles: _artworkProfilesOr(json['artwork_profiles']),
    );
  }

  final String productId;
  final String apiVersion;
  final String minimumClientVersion;
  final String serverName;
  final bool authenticationRequired;
  final List<String> serverFeatures;

  /// Escalera de tamaños de carátula (`docs/specifications/m27-artwork.md`
  /// §2.4). Vacía si el servidor es antiguo o el campo viene mal: entonces no
  /// se piden imágenes.
  final List<ArtworkProfile> artworkProfiles;
}

String _stringOr(Object? value, String fallback) {
  return value is String ? value : fallback;
}

bool _boolOr(Object? value, bool fallback) {
  return value is bool ? value : fallback;
}

List<String> _stringListOr(Object? value, List<String> fallback) {
  if (value is! List) {
    return fallback;
  }
  return value.whereType<String>().toList(growable: false);
}

/// Un perfil de tamaño de carátula. El nombre es opaco: el cliente lo copia
/// a la URL y nunca deduce cifras de él (ADR-0007 §9).
class ArtworkProfile {
  const ArtworkProfile({required this.name, required this.maxPx});

  final String name;
  final int maxPx;
}

/// Las entradas que no son un objeto con `name` no vacío y `max_px` entero
/// positivo se descartan una a una; el resto se conserva en el orden recibido.
List<ArtworkProfile> _artworkProfilesOr(Object? value) {
  if (value is! List) {
    return const <ArtworkProfile>[];
  }
  final List<ArtworkProfile> profiles = <ArtworkProfile>[];
  for (final Object? entry in value) {
    if (entry is! Map) {
      continue;
    }
    final Object? name = entry['name'];
    final Object? maxPx = entry['max_px'];
    if (name is String && name.isNotEmpty && maxPx is int && maxPx > 0) {
      profiles.add(ArtworkProfile(name: name, maxPx: maxPx));
    }
  }
  return List<ArtworkProfile>.unmodifiable(profiles);
}
