/// Modelos de las rutas de descargas reales de M13
/// (`interfaces/http/routes/downloads.py`).
///
/// Mismo patrón que `matching_responses.dart`: parseo tolerante a mano, sin
/// generación de código. `track` en `already_in_pool` tiene la misma forma
/// que el recurso compartido de catálogo (`TrackResponse`, M6), así que se
/// reutiliza en vez de duplicar su parseo.
///
/// `speed_bps` y `eta_s` de [DownloadInfoResponse] vienen **siempre `null`**
/// en M13: ningún worker escribe deltas entre dos lecturas todavía.
///
/// `percent` **no**, y la versión anterior de este comentario lo afirmaba mal.
/// El servidor lo deriva de `bytes_done`/`bytes_total` (`_percent` en
/// `routes/downloads.py`), y el worker sí llena las dos columnas: medido en la
/// base tras una descarga real, `bytes_done = bytes_total = 4705534`, o sea
/// `percent = 100.0`. Lo que es cierto es que **al pedir** llega `null`,
/// porque un job recién nacido no tiene `bytes_total` todavía -- pero
/// `GET /me/downloads` sobre un job en marcha puede traer un número real.
///
/// Pintar el progreso es M16. Hasta entonces este cliente no interpola ni
/// promedia, y `applyDownloadResult` borra `downloadProgress` en vez de
/// apoyarse en que `percent` venga vacío (`D-37`): la regla es no inventar un
/// progreso, no suponer que el servidor no manda ninguno.
library;

import '../../domain/track.dart' show Availability;
import 'catalog_responses.dart' show TrackResponse;

/// Mapea `download.state` (ADR-0005 §2) a la `Availability` que le toca
/// pintar a la fila, con el mismo agrupamiento que usa el propio servidor
/// para proyectar su fila (`interfaces/http/track_row.py`, `OwnJobPhase`):
/// `requested`/`resolving` -> `matching`, `queued`/`paused` -> `queued`,
/// `downloading`/`validating` -> `downloading`. `awaiting_pick` es un pick
/// de **fuente** (D-70) que ningún camino de M13 produce todavía, pero se
/// traduce a `needsPick` igualmente para no dejar un valor del contrato sin
/// destino. Un `state` que este cliente no reconoce cae en `matching`: es
/// la lectura conservadora de "hay un job en marcha, fase desconocida" --
/// nunca `notAvailable`, que borraría de la vista una solicitud que el
/// servidor sí aceptó.
Availability availabilityFromJobState(String state) => switch (state) {
  'requested' || 'resolving' => Availability.matching,
  'awaiting_pick' => Availability.needsPick,
  'queued' || 'paused' => Availability.queued,
  'downloading' || 'validating' => Availability.downloading,
  'available' => Availability.available,
  'failed' => Availability.failed,
  'cancelled' => Availability.notAvailable,
  _ => Availability.matching,
};

/// Las cinco formas en que puede terminar pedir una descarga. Cerrado a
/// propósito: un valor que este cliente no reconoce no tiene un significado
/// seguro al que caer -- a diferencia de [MatchBand](`matching_responses.dart`),
/// aquí no hay un lado conservador, así que un `result` desconocido se trata
/// como respuesta inválida, no como un quinto caso silencioso.
enum DownloadResult {
  /// La pista ya estaba en la pool compartida: no se creó ningún job.
  alreadyInPool,

  /// Ya había una descarga en marcha (de este usuario o de otro): el
  /// `download` que llega es la misma que ya existía, no una nueva.
  joined,

  /// Se creó una solicitud de descarga nueva.
  created,

  /// `POST /me/downloads/search-result` (auditoría H1): el servidor acepta la
  /// petición sin decir si creó el job o se unió al de otro usuario, porque
  /// esa diferencia delataba la actividad ajena.
  accepted,

  /// A este usuario ya le había fallado antes, y la política es no
  /// reintentarla sola: hace falta un "Try again" explícito que este
  /// milestone no cablea todavía.
  previousFailureSkipped;

  static DownloadResult _fromWire(String value) => switch (value) {
    'already_in_pool' => DownloadResult.alreadyInPool,
    'joined' => DownloadResult.joined,
    'created' => DownloadResult.created,
    'accepted' => DownloadResult.accepted,
    'previous_failure_skipped' => DownloadResult.previousFailureSkipped,
    _ => throw FormatException('RequestDownloadResponse: result desconocido ($value)'),
  };
}

/// El job de descarga que llega en `joined`, `created` y
/// `previous_failure_skipped`.
class DownloadInfoResponse {
  const DownloadInfoResponse({
    required this.jobId,
    required this.trackId,
    required this.state,
    required this.bytesDone,
    required this.bytesTotal,
    required this.percent,
    required this.speedBps,
    required this.etaS,
  });

  factory DownloadInfoResponse.fromJson(Map<String, dynamic> json) {
    return DownloadInfoResponse(
      jobId: _requireString(json, 'job_id', 'DownloadInfoResponse'),
      // El servidor puede resolver a la pista superviviente de una fusión
      // (ADR-0011): este campo es el `track_id` **vigente**, que puede no
      // coincidir con el que se mandó en la petición.
      trackId: _requireString(json, 'track_id', 'DownloadInfoResponse'),
      // `JobState` del job (ADR-0005 §2), siempre presente
      // (`routes/downloads.py _download_body`): es lo que permite pintar la
      // fila con el estado real sin volver a preguntar nada (hallazgo del
      // owner, M13).
      state: _requireString(json, 'state', 'DownloadInfoResponse'),
      bytesDone: _optionalInt(json['bytes_done']),
      bytesTotal: _optionalInt(json['bytes_total']),
      percent: _optionalDouble(json['percent']),
      speedBps: _optionalDouble(json['speed_bps']),
      etaS: _optionalInt(json['eta_s']),
    );
  }

  final String jobId;
  final String trackId;
  final String state;
  final int? bytesDone;
  final int? bytesTotal;
  final double? percent;
  final double? speedBps;
  final int? etaS;
}

/// Cuerpo `200`/`201` de `POST /me/downloads`.
class RequestDownloadResponse {
  const RequestDownloadResponse({
    required this.result,
    this.track,
    this.download,
  });

  factory RequestDownloadResponse.fromJson(Map<String, dynamic> json) {
    final DownloadResult result = DownloadResult._fromWire(
      _requireString(json, 'result', 'RequestDownloadResponse'),
    );
    final Object? trackJson = json['track'];
    final Object? downloadJson = json['download'];
    return RequestDownloadResponse(
      result: result,
      track: trackJson is Map<String, dynamic>
          ? TrackResponse.fromJson(trackJson)
          : null,
      download: downloadJson is Map<String, dynamic>
          ? DownloadInfoResponse.fromJson(downloadJson)
          : null,
    );
  }

  final DownloadResult result;

  /// Solo presente cuando [result] es [DownloadResult.alreadyInPool].
  final TrackResponse? track;

  /// Presente en los otros tres casos.
  final DownloadInfoResponse? download;

  /// La `Availability` que la fila de esta pista debe pintar **en el
  /// instante en que el servidor respondió**, sin pedir nada más (hallazgo
  /// del owner, M13): antes de esto la fila se quedaba en `notAvailable`
  /// aunque el `download` ya confirmara lo contrario.
  ///
  /// `alreadyInPool` no trae `download` (solo `track`), así que es el único
  /// caso que no pasa por [availabilityFromJobState]. Los otros tres
  /// siempre traen `download` según el contrato; si llegara sin él (que no
  /// debería), `matching` es la misma lectura conservadora que usa
  /// [availabilityFromJobState] para un `state` desconocido.
  Availability get rowAvailability {
    if (result == DownloadResult.alreadyInPool) {
      return Availability.available;
    }
    final DownloadInfoResponse? info = download;
    return info == null
        ? Availability.matching
        : availabilityFromJobState(info.state);
  }
}

/// Cuerpo `200` de `POST /me/downloads/{job_id}/cancel`.
///
/// `D-83`: siempre `{"result": "cancelled"}`, también si el job no existe o
/// no es del usuario -- el servidor no distingue las dos cosas a propósito,
/// y este cliente tampoco lo intenta.
class CancelDownloadResponse {
  const CancelDownloadResponse({required this.result});

  factory CancelDownloadResponse.fromJson(Map<String, dynamic> json) {
    return CancelDownloadResponse(
      result: _requireString(json, 'result', 'CancelDownloadResponse'),
    );
  }

  final String result;
}

/// Cuerpo `200` de `GET /me/downloads`: solo las solicitudes del usuario que
/// pregunta.
class DownloadListResponse {
  const DownloadListResponse({required this.items});

  factory DownloadListResponse.fromJson(Map<String, dynamic> json) {
    final Object? rawItems = json['items'];
    if (rawItems is! List) {
      throw const FormatException('DownloadListResponse: falta items');
    }
    return DownloadListResponse(
      items: rawItems
          .map(
            (Object? item) => DownloadInfoResponse.fromJson(
              item is Map<String, dynamic>
                  ? item
                  : throw const FormatException(
                      'DownloadListResponse.items[]: elemento que no es un objeto',
                    ),
            ),
          )
          .toList(growable: false),
    );
  }

  final List<DownloadInfoResponse> items;
}

// --- Helpers de parseo, igual de estrictos que los de `catalog_responses.dart` ---

String _requireString(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is String) {
    return value;
  }
  throw FormatException('$context: falta o no es texto ($field)');
}

int? _optionalInt(Object? value) => value is int ? value : null;

double? _optionalDouble(Object? value) => value is num ? value.toDouble() : null;
