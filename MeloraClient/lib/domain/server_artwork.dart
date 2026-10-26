/// Estado de una carátula tal como lo publica el servidor (m27-artwork §2.1).
enum ServerArtworkState { available, pending, unavailable }

/// Carátula tal como llega del servidor (m27-artwork §2.1, DA-1).
///
/// Es aditivo: no sustituye al `Artwork` de la maqueta. `inherited` se lee en
/// la respuesta pero no se guarda aquí, porque es de la referencia y no de la
/// carátula.
class ServerArtwork {
  const ServerArtwork({
    required this.artworkId,
    required this.state,
    this.blurhash,
    this.urlTemplate,
    this.expiresAt,
  });

  final String artworkId;
  final ServerArtworkState state;
  final String? blurhash;

  /// Plantilla con el literal `{profile}`; `null` si la carátula no está
  /// disponible.
  final String? urlTemplate;
  final DateTime? expiresAt;

  /// Devuelve `null` si [json] no es un objeto con `artwork_id`. Nunca lanza:
  /// los campos con un tipo inesperado se tratan como ausentes y los campos
  /// desconocidos se ignoran.
  static ServerArtwork? tryParse(Object? json) {
    if (json is! Map) return null;
    final artworkId = json['artwork_id'];
    if (artworkId is! String || artworkId.isEmpty) return null;
    final blurhash = json['blurhash'];
    final url = json['url'];
    final expiresAt = json['expires_at'];
    return ServerArtwork(
      artworkId: artworkId,
      state: _parseState(json['state']),
      blurhash: blurhash is String && blurhash.isNotEmpty ? blurhash : null,
      urlTemplate: url is String && url.isNotEmpty ? url : null,
      expiresAt: expiresAt is String ? DateTime.tryParse(expiresAt) : null,
    );
  }

  /// Un valor desconocido se trata como `pending` (§2.1).
  static ServerArtworkState _parseState(Object? raw) {
    return switch (raw) {
      'available' => ServerArtworkState.available,
      'unavailable' => ServerArtworkState.unavailable,
      _ => ServerArtworkState.pending,
    };
  }

  @override
  bool operator ==(Object other) =>
      other is ServerArtwork &&
      other.artworkId == artworkId &&
      other.state == state &&
      other.blurhash == blurhash &&
      other.urlTemplate == urlTemplate &&
      other.expiresAt == expiresAt;

  @override
  int get hashCode =>
      Object.hash(artworkId, state, blurhash, urlTemplate, expiresAt);
}

final RegExp _profileNamePattern = RegExp(r'^[A-Za-z0-9_-]{1,32}$');

/// El nombre de perfil llega del servidor y se copia a la URL y al nombre del
/// fichero de caché: solo se admite lo que no puede salirse de un segmento
/// (R-M1). Único sitio donde vive la regla.
bool isValidArtworkProfileName(String name) =>
    _profileNamePattern.hasMatch(name);

/// Un perfil de tamaño de carátula que publica el handshake. El nombre es
/// opaco: el cliente lo copia a la URL y nunca deduce cifras de él
/// (ADR-0007 §9).
class ArtworkProfile {
  const ArtworkProfile({required this.name, required this.maxPx});

  final String name;
  final int maxPx;

  @override
  bool operator ==(Object other) =>
      other is ArtworkProfile && other.name == name && other.maxPx == maxPx;

  @override
  int get hashCode => Object.hash(name, maxPx);
}
