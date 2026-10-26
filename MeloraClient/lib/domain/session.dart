/// Modelos de sesión y conexión al servidor. Dart puro: prohibido importar
/// Flutter en `domain/`.
library;

import 'server_artwork.dart' show ArtworkProfile;
import 'user.dart';

/// Fase del flujo de conexión + autenticación con el servidor.
enum ConnectionPhase {
  disconnected,
  checking,
  serverOk,
  authRequired,
  serverError,
  incompatible,
  authenticated,
}

/// Seguridad de la conexión con el servidor (`D-48`).
enum ConnectionSecurity {
  httpsRemote,
  httpLocalUnencrypted,
  httpRemoteRejected,
}

/// Información que el servidor anuncia sobre sí mismo al conectar.
class ServerInfo {
  const ServerInfo({
    required this.productId,
    required this.apiVersion,
    required this.minimumClientVersion,
    required this.serverName,
    required this.authenticationRequired,
    this.serverVersion,
    required this.url,
    this.serverFeatures = const <String>[],
    this.artworkProfiles = const <ArtworkProfile>[],
  });

  final String productId;
  final String apiVersion;
  final String minimumClientVersion;
  final String serverName;
  final bool authenticationRequired;
  final String url;

  /// Versión de producto del servidor (por ejemplo `1.6.2`). **No forma parte
  /// del handshake público** (`D-23`: sin sesión solo se exponen `productId`,
  /// `apiVersion`, `minimumClientVersion`, `serverName` y
  /// `authenticationRequired`). Solo se conoce ya autenticado, y por eso es
  /// nulo mientras la sesión no exista.
  final String? serverVersion;

  /// Flags de características que el servidor anuncia en el handshake
  /// público (`docs/specifications/m2-handshake.md` §2.1). B5 (revisión
  /// M2): antes se parseaba y se tiraba -- `_resolveOutcome` no lo pasaba a
  /// `ServerInfo`, así que ningún consumidor podía leerlo pese a que ya
  /// viajaba desde el servidor.
  final List<String> serverFeatures;

  /// Perfiles de carátula del handshake (m27-artwork §3.1, C1h). Vacío si el
  /// servidor no los anuncia: entonces no se piden imágenes.
  final List<ArtworkProfile> artworkProfiles;

  ServerInfo copyWith({
    String? productId,
    String? apiVersion,
    String? minimumClientVersion,
    String? serverName,
    bool? authenticationRequired,
    String? serverVersion,
    String? url,
    List<String>? serverFeatures,
    List<ArtworkProfile>? artworkProfiles,
  }) {
    return ServerInfo(
      productId: productId ?? this.productId,
      apiVersion: apiVersion ?? this.apiVersion,
      minimumClientVersion: minimumClientVersion ?? this.minimumClientVersion,
      serverName: serverName ?? this.serverName,
      authenticationRequired:
          authenticationRequired ?? this.authenticationRequired,
      serverVersion: serverVersion ?? this.serverVersion,
      url: url ?? this.url,
      serverFeatures: serverFeatures ?? this.serverFeatures,
      artworkProfiles: artworkProfiles ?? this.artworkProfiles,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is ServerInfo &&
        other.productId == productId &&
        other.apiVersion == apiVersion &&
        other.minimumClientVersion == minimumClientVersion &&
        other.serverName == serverName &&
        other.authenticationRequired == authenticationRequired &&
        other.url == url &&
        other.serverVersion == serverVersion &&
        _listEquals(other.serverFeatures, serverFeatures) &&
        _listEquals(other.artworkProfiles, artworkProfiles);
  }

  @override
  int get hashCode => Object.hash(
    productId,
    apiVersion,
    minimumClientVersion,
    serverName,
    authenticationRequired,
    url,
    serverVersion,
    Object.hashAll(serverFeatures),
    Object.hashAll(artworkProfiles),
  );

  @override
  String toString() => 'ServerInfo(serverName: $serverName, url: $url)';
}

/// Una sesión de dispositivo autenticada (`D-28`: gestión de dispositivos).
class Session {
  const Session({
    required this.id,
    required this.user,
    required this.deviceName,
    required this.platform,
    required this.createdAt,
    required this.lastSeenAt,
    required this.isCurrent,
    required this.rememberDevice,
  });

  /// Identificador estable de la sesión. Es lo que se revoca; el nombre del
  /// dispositivo es una etiqueta que el usuario puede repetir entre equipos.
  final String id;
  final User user;
  final String deviceName;
  final String platform;
  final DateTime createdAt;
  final DateTime lastSeenAt;
  final bool isCurrent;
  final bool rememberDevice;

  /// Lo que el servidor guarda cuando el cliente no dice qué es
  /// (`identity/login.py`: `normalize_device_name`, `normalize_platform`).
  static const String unidentifiedDeviceName = 'Unknown device';
  static const String unidentifiedPlatform = 'unknown';

  /// `false` cuando el cliente no mandó **ni** nombre **ni** plataforma
  /// reconocida.
  ///
  /// D-109. La app de Melora manda las dos cosas siempre en Android y en
  /// Windows (`SessionController._defaultDeviceName`), así que una sesión así
  /// no es ninguno de los dispositivos del usuario: es `curl`, un script o una
  /// herramienta. El owner se encontró dos en su lista, **supuso** de quién
  /// eran y las cerró; acertó, pero la lista no le daba nada con lo que
  /// decidir.
  ///
  /// Las dos condiciones, no una: el nombre puede faltar en un cliente futuro
  /// legítimo que sí declare su plataforma, y al revés. Solo la ausencia de
  /// ambas dice «este cliente no se identificó».
  bool get identifiedItself =>
      deviceName != unidentifiedDeviceName || platform != unidentifiedPlatform;

  Session copyWith({
    String? id,
    User? user,
    String? deviceName,
    String? platform,
    DateTime? createdAt,
    DateTime? lastSeenAt,
    bool? isCurrent,
    bool? rememberDevice,
  }) {
    return Session(
      id: id ?? this.id,
      user: user ?? this.user,
      deviceName: deviceName ?? this.deviceName,
      platform: platform ?? this.platform,
      createdAt: createdAt ?? this.createdAt,
      lastSeenAt: lastSeenAt ?? this.lastSeenAt,
      isCurrent: isCurrent ?? this.isCurrent,
      rememberDevice: rememberDevice ?? this.rememberDevice,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Session &&
        other.id == id &&
        other.user == user &&
        other.deviceName == deviceName &&
        other.platform == platform &&
        other.createdAt == createdAt &&
        other.lastSeenAt == lastSeenAt &&
        other.isCurrent == isCurrent &&
        other.rememberDevice == rememberDevice;
  }

  @override
  int get hashCode => Object.hash(
    id,
    user,
    deviceName,
    platform,
    createdAt,
    lastSeenAt,
    isCurrent,
    rememberDevice,
  );

  @override
  String toString() =>
      'Session(deviceName: $deviceName, isCurrent: $isCurrent)';
}

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
