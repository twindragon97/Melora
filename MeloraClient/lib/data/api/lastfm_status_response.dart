/// Parser del cuerpo de `GET /api/v1/me/integrations/lastfm`
/// (`docs/specifications/m21-lastfm-link.md` §1.1).
///
/// El estado lo decide **sólo** la cadena `state`, nunca la presencia de una
/// clave: un campo nuevo del servidor ya rompió una vez al cliente instalado
/// por elegir el tipo así. Tolerante: claves extra ignoradas, tipos
/// inesperados caen a `null` y un `state` desconocido es
/// [LastFmLinkState.unknown], sin lanzar.
library;

import '../../domain/lastfm.dart';

LastFmStatus parseLastFmStatus(Map<String, dynamic> json) {
  return LastFmStatus(
    linkState: switch (json['state']) {
      'not_configured' => LastFmLinkState.notConfigured,
      'not_linked' => LastFmLinkState.notLinked,
      'pending' => LastFmLinkState.pending,
      'linked' => LastFmLinkState.linked,
      'auth_error' => LastFmLinkState.authError,
      _ => LastFmLinkState.unknown,
    },
    username: _string(json['username']),
    readiness: _readiness(json['personalization']),
    linkedAt: _dateTime(json['linked_at']),
    pending: _pending(json['pending']),
    lastFailure: _failure(json['last_failure']),
    instance: _instance(json['instance']),
    manageAppsUrl: _string(json['manage_apps_url']),
    scrobbling: _scrobbling(json['scrobbling']),
  );
}

/// `personalization.state` (M23a). Clave ausente (servidor antiguo), tipo
/// inesperado o valor desconocido caen a `insufficient`, sin lanzar.
PersonalizationReadiness _readiness(Object? value) {
  if (value is! Map<String, dynamic>) {
    return PersonalizationReadiness.insufficient;
  }
  return switch (value['state']) {
    'warming' => PersonalizationReadiness.warming,
    'ready' => PersonalizationReadiness.ready,
    _ => PersonalizationReadiness.insufficient,
  };
}

/// Ausente, `null`, no-mapa o con algún recuento que no sea entero >= 0 da
/// `null`: un servidor anterior no envía la clave y no debe romper al cliente.
LastFmScrobbling? _scrobbling(Object? value) {
  if (value is! Map<String, dynamic>) {
    return null;
  }
  final int? unconfirmed = _count(value['unconfirmed']);
  final int? discarded = _count(value['discarded']);
  final int? undelivered = _count(value['undelivered']);
  if (unconfirmed == null || discarded == null || undelivered == null) {
    return null;
  }
  return LastFmScrobbling(
    unconfirmed: unconfirmed,
    discarded: discarded,
    undelivered: undelivered,
  );
}

int? _count(Object? value) => value is int && value >= 0 ? value : null;

LastFmPending? _pending(Object? value) {
  if (value is! Map<String, dynamic>) {
    return null;
  }
  final String? authorizeUrl = _string(value['authorize_url']);
  final DateTime? expiresAt = _dateTime(value['expires_at']);
  if (authorizeUrl == null || expiresAt == null) {
    return null;
  }
  return LastFmPending(
    authorizeUrl: authorizeUrl,
    expiresAt: expiresAt,
    callbackAvailable: value['callback_available'] == true,
  );
}

LastFmInstance? _instance(Object? value) {
  if (value is! Map<String, dynamic>) {
    return null;
  }
  final Object? missing = value['missing_settings'];
  return LastFmInstance(
    isConfigured: value['state'] == 'configured',
    missingSettings: missing is List
        ? missing.whereType<String>().toList(growable: false)
        : null,
  );
}

LastFmLinkFailure? _failure(Object? value) {
  if (value is! String) {
    return null;
  }
  return switch (value) {
    'expired' => LastFmLinkFailure.expired,
    'already_linked_elsewhere' => LastFmLinkFailure.alreadyLinkedElsewhere,
    'rejected' => LastFmLinkFailure.rejected,
    'provider_error' => LastFmLinkFailure.providerError,
    _ => LastFmLinkFailure.unknown,
  };
}

String? _string(Object? value) => value is String ? value : null;

DateTime? _dateTime(Object? value) =>
    value is String ? DateTime.tryParse(value) : null;
