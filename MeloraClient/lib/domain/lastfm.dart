/// Modelos de la integración con Last.fm. Dart puro: prohibido importar
/// Flutter en `domain/`.
library;

/// Estado del vínculo de la cuenta con Last.fm
/// (`docs/specifications/m21-lastfm-link.md` §1.1 y §4.1).
///
/// [unknown] es lo que el cliente instalado hace con un `state` que no
/// conoce (servidor más nuevo): no es un error, y la tarjeta no debe fingir
/// ningún otro estado.
enum LastFmLinkState {
  notConfigured,
  notLinked,
  pending,
  linked,
  authError,
  unknown,
}

/// Por qué terminó mal el último intento de vincular (`last_failure`).
/// Sólo con [LastFmLinkState.notLinked].
enum LastFmLinkFailure {
  expired,
  alreadyLinkedElsewhere,
  rejected,
  providerError,
  unknown,
}

/// Autorización pendiente en Last.fm (`pending` de §1.1).
class LastFmPending {
  const LastFmPending({
    required this.authorizeUrl,
    required this.expiresAt,
    required this.callbackAvailable,
  });

  final String authorizeUrl;
  final DateTime expiresAt;
  final bool callbackAvailable;

  @override
  bool operator ==(Object other) =>
      other is LastFmPending &&
      other.authorizeUrl == authorizeUrl &&
      other.expiresAt == expiresAt &&
      other.callbackAvailable == callbackAvailable;

  @override
  int get hashCode => Object.hash(authorizeUrl, expiresAt, callbackAvailable);
}

/// Estado de la instancia (`instance` de §1.1). [missingSettings] son
/// nombres de variables, sólo para quien administra; `null` para el resto.
class LastFmInstance {
  const LastFmInstance({required this.isConfigured, this.missingSettings});

  final bool isConfigured;
  final List<String>? missingSettings;

  @override
  bool operator ==(Object other) =>
      other is LastFmInstance &&
      other.isConfigured == isConfigured &&
      _sameList(other.missingSettings, missingSettings);

  @override
  int get hashCode =>
      Object.hash(isConfigured, Object.hashAll(missingSettings ?? const []));
}

bool _sameList(List<String>? a, List<String>? b) {
  if (a == null || b == null) {
    return a == b;
  }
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

/// Recuentos de entrega de scrobbles (`scrobbling` de
/// `docs/specifications/m22-scrobbling.md` §2.1). El servidor sólo los envía
/// con `linked` y `auth_error`.
class LastFmScrobbling {
  const LastFmScrobbling({
    required this.unconfirmed,
    required this.discarded,
    required this.undelivered,
  });

  final int unconfirmed;
  final int discarded;
  final int undelivered;

  @override
  bool operator ==(Object other) =>
      other is LastFmScrobbling &&
      other.unconfirmed == unconfirmed &&
      other.discarded == discarded &&
      other.undelivered == undelivered;

  @override
  int get hashCode => Object.hash(unconfirmed, discarded, undelivered);
}

/// Si hay datos suficientes de escucha para personalizar recomendaciones
/// (`D-49`: "warming up" cuando aún no hay historial suficiente).
enum PersonalizationReadiness { insufficient, warming, ready }

/// Estado completo de la integración con Last.fm para el usuario actual.
class LastFmStatus {
  const LastFmStatus({
    required this.linkState,
    this.username,
    required this.readiness,
    this.errorMessage,
    this.attributionText,
    this.linkedAt,
    this.pending,
    this.lastFailure,
    this.instance,
    this.manageAppsUrl,
    this.scrobbling,
  });

  final LastFmLinkState linkState;
  final String? username;
  final PersonalizationReadiness readiness;
  final String? errorMessage;

  /// Texto de atribución obligatorio de Last.fm (`D-50`), mostrado junto a
  /// cualquier dato derivado de su API.
  final String? attributionText;

  /// Campos del contrato de `GET /me/integrations/lastfm` (§1.1); `null`
  /// cuando no aplican al estado.
  final DateTime? linkedAt;
  final LastFmPending? pending;
  final LastFmLinkFailure? lastFailure;
  final LastFmInstance? instance;
  final String? manageAppsUrl;

  /// `null` si el servidor no lo envía (versión anterior) o no aplica.
  final LastFmScrobbling? scrobbling;

  LastFmStatus copyWith({
    LastFmLinkState? linkState,
    String? username,
    PersonalizationReadiness? readiness,
    String? errorMessage,
    String? attributionText,
  }) {
    return LastFmStatus(
      linkState: linkState ?? this.linkState,
      username: username ?? this.username,
      readiness: readiness ?? this.readiness,
      errorMessage: errorMessage ?? this.errorMessage,
      attributionText: attributionText ?? this.attributionText,
      linkedAt: linkedAt,
      pending: pending,
      lastFailure: lastFailure,
      instance: instance,
      manageAppsUrl: manageAppsUrl,
      scrobbling: scrobbling,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is LastFmStatus &&
        other.linkState == linkState &&
        other.username == username &&
        other.readiness == readiness &&
        other.errorMessage == errorMessage &&
        other.attributionText == attributionText &&
        other.linkedAt == linkedAt &&
        other.pending == pending &&
        other.lastFailure == lastFailure &&
        other.instance == instance &&
        other.manageAppsUrl == manageAppsUrl &&
        other.scrobbling == scrobbling;
  }

  @override
  int get hashCode => Object.hash(
    linkState,
    username,
    readiness,
    errorMessage,
    attributionText,
    linkedAt,
    pending,
    lastFailure,
    instance,
    manageAppsUrl,
    scrobbling,
  );

  @override
  String toString() =>
      'LastFmStatus(linkState: $linkState, '
      'readiness: $readiness)';
}

/// Un scrobble reciente, para la sección `Recently scrobbled`.
class Scrobble {
  const Scrobble({
    required this.trackTitle,
    required this.artistName,
    this.artworkId,
    required this.scrobbledAt,
  });

  final String trackTitle;
  final String artistName;
  final String? artworkId;
  final DateTime scrobbledAt;

  Scrobble copyWith({
    String? trackTitle,
    String? artistName,
    String? artworkId,
    DateTime? scrobbledAt,
  }) {
    return Scrobble(
      trackTitle: trackTitle ?? this.trackTitle,
      artistName: artistName ?? this.artistName,
      artworkId: artworkId ?? this.artworkId,
      scrobbledAt: scrobbledAt ?? this.scrobbledAt,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is Scrobble &&
        other.trackTitle == trackTitle &&
        other.artistName == artistName &&
        other.artworkId == artworkId &&
        other.scrobbledAt == scrobbledAt;
  }

  @override
  int get hashCode =>
      Object.hash(trackTitle, artistName, artworkId, scrobbledAt);

  @override
  String toString() =>
      'Scrobble(trackTitle: $trackTitle, '
      'artistName: $artistName)';
}
