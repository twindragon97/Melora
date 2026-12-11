/// Modelos de la integración con Last.fm. Dart puro: prohibido importar
/// Flutter en `domain/`.
library;

/// Estado del vínculo de la cuenta con Last.fm.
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

/// Autorización pendiente en Last.fm (`pending`).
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

/// Estado de la instancia (`instance`). [missingSettings] son
/// nombres de variables, sólo para quien administra; `null` para el resto.
///
/// [proRequired]: la clave de Last.fm del servidor necesita Last.fm Pro. No
/// es un fallo de la cuenta del usuario, y `isConfigured` sigue en `true`.
/// Un servidor anterior no envía la clave y se lee como `false`.
class LastFmInstance {
  const LastFmInstance({
    required this.isConfigured,
    this.missingSettings,
    this.proRequired = false,
  });

  final bool isConfigured;
  final List<String>? missingSettings;
  final bool proRequired;

  @override
  bool operator ==(Object other) =>
      other is LastFmInstance &&
      other.isConfigured == isConfigured &&
      other.proRequired == proRequired &&
      _sameList(other.missingSettings, missingSettings);

  @override
  int get hashCode => Object.hash(
    isConfigured,
    proRequired,
    Object.hashAll(missingSettings ?? const []),
  );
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

/// Recuentos de entrega de scrobbles (`scrobbling`). El servidor sólo los envía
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

enum LastFmLovedSyncState { importing, syncing, upToDate, paused }

/// [unknown] es una causa que este cliente no conoce: se trata como una pausa
/// genérica.
enum LastFmLovedSyncPausedReason {
  lastFmUnreachable,
  lastFmIncomplete,
  lastFmProRequired,
  unknown,
}

/// Estado de la sincronización de «loved» de Last.fm hacia Liked Songs
/// (`loved_sync`). Sólo con vínculo.
class LastFmLovedSync {
  const LastFmLovedSync({
    required this.state,
    this.pausedReason,
    required this.total,
    required this.added,
    required this.pending,
    required this.needsPick,
    required this.notFound,
    required this.failed,
    this.lastSyncedAt,
    this.syncNowAvailableAt,
  });

  final LastFmLovedSyncState state;

  /// Sólo con [LastFmLovedSyncState.paused].
  final LastFmLovedSyncPausedReason? pausedReason;

  /// Todos los ítems; **no** es la suma de los demás recuentos.
  final int total;
  final int added;
  final int pending;
  final int needsPick;
  final int notFound;
  final int failed;
  final DateTime? lastSyncedAt;
  final DateTime? syncNowAvailableAt;

  @override
  bool operator ==(Object other) =>
      other is LastFmLovedSync &&
      other.state == state &&
      other.pausedReason == pausedReason &&
      other.total == total &&
      other.added == added &&
      other.pending == pending &&
      other.needsPick == needsPick &&
      other.notFound == notFound &&
      other.failed == failed &&
      other.lastSyncedAt == lastSyncedAt &&
      other.syncNowAvailableAt == syncNowAvailableAt;

  @override
  int get hashCode => Object.hash(
    state,
    pausedReason,
    total,
    added,
    pending,
    needsPick,
    notFound,
    failed,
    lastSyncedAt,
    syncNowAvailableAt,
  );
}

/// Si hay datos suficientes de escucha para personalizar recomendaciones
/// ("warming up" cuando aún no hay historial suficiente).
enum PersonalizationReadiness { insufficient, warming, ready }

/// Estado completo de la integración con Last.fm para el usuario actual.
class LastFmStatus {
  const LastFmStatus({
    required this.linkState,
    this.username,
    required this.readiness,
    this.errorMessage,
    this.linkedAt,
    this.pending,
    this.lastFailure,
    this.instance,
    this.manageAppsUrl,
    this.scrobbling,
    this.lovedSync,
  });

  final LastFmLinkState linkState;
  final String? username;
  final PersonalizationReadiness readiness;
  final String? errorMessage;

  /// Campos del contrato de `GET /me/integrations/lastfm`; `null`
  /// cuando no aplican al estado.
  final DateTime? linkedAt;
  final LastFmPending? pending;
  final LastFmLinkFailure? lastFailure;
  final LastFmInstance? instance;
  final String? manageAppsUrl;

  /// `null` si el servidor no lo envía (versión anterior) o no aplica.
  final LastFmScrobbling? scrobbling;

  /// `null` sin vínculo o con un servidor anterior.
  final LastFmLovedSync? lovedSync;

  LastFmStatus copyWith({
    LastFmLinkState? linkState,
    String? username,
    PersonalizationReadiness? readiness,
    String? errorMessage,
  }) {
    return LastFmStatus(
      linkState: linkState ?? this.linkState,
      username: username ?? this.username,
      readiness: readiness ?? this.readiness,
      errorMessage: errorMessage ?? this.errorMessage,
      linkedAt: linkedAt,
      pending: pending,
      lastFailure: lastFailure,
      instance: instance,
      manageAppsUrl: manageAppsUrl,
      scrobbling: scrobbling,
      lovedSync: lovedSync,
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
        other.linkedAt == linkedAt &&
        other.pending == pending &&
        other.lastFailure == lastFailure &&
        other.instance == instance &&
        other.manageAppsUrl == manageAppsUrl &&
        other.scrobbling == scrobbling &&
        other.lovedSync == lovedSync;
  }

  @override
  int get hashCode => Object.hash(
    linkState,
    username,
    readiness,
    errorMessage,
    linkedAt,
    pending,
    lastFailure,
    instance,
    manageAppsUrl,
    scrobbling,
    lovedSync,
  );

  @override
  String toString() =>
      'LastFmStatus(linkState: $linkState, '
      'readiness: $readiness)';
}
