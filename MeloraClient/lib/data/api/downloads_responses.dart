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

import '../../domain/server_artwork.dart';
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
    _ => throw FormatException(
      'RequestDownloadResponse: result desconocido ($value)',
    ),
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
      percent: _optionalPercent(json['percent']),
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
    this.version,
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
      version: _optionalInt(json['version']),
    );
  }

  final DownloadResult result;

  /// `version` de la raíz (M19): la del estado de descargas tras esta acción;
  /// `null` en un servidor que no la manda.
  final int? version;

  /// Solo presente cuando [result] es [DownloadResult.alreadyInPool].
  final TrackResponse? track;

  /// Presente en los otros tres casos.
  final DownloadInfoResponse? download;

  /// La respuesta trae un job de este usuario (`created`, `joined` o
  /// `accepted`): un worker lo hace o está a punto de tomarlo, así que la fila
  /// optimista se sondea a 2 s. Si no hay job no hay nada que seguir de cerca.
  bool get hasAcquisitionJob =>
      download != null && result != DownloadResult.previousFailureSkipped;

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
  const CancelDownloadResponse({required this.result, this.version});

  factory CancelDownloadResponse.fromJson(Map<String, dynamic> json) {
    return CancelDownloadResponse(
      result: _requireString(json, 'result', 'CancelDownloadResponse'),
      version: _optionalInt(json['version']),
    );
  }

  final String result;

  /// `version` de la raíz (M19); `null` si el servidor no la manda.
  final int? version;
}

/// Cuerpo `200` de `GET /me/downloads`: solo las solicitudes del usuario que
/// pregunta.
class DownloadListResponse {
  const DownloadListResponse({
    required this.items,
    this.rows = const <DownloadListRow>[],
    this.version,
    this.summary,
    this.pausedByYou,
  });

  factory DownloadListResponse.fromJson(Map<String, dynamic> json) {
    final Object? rawItems = json['items'];
    if (rawItems is! List) {
      throw const FormatException('DownloadListResponse: falta items');
    }
    final List<DownloadListRow> rows = rawItems
        .map(
          (Object? item) => DownloadListRow.fromJson(
            item is Map<String, dynamic>
                ? item
                : throw const FormatException(
                    'DownloadListResponse.items[]: elemento que no es un objeto',
                  ),
          ),
        )
        .toList(growable: false);
    return DownloadListResponse(
      items: <DownloadInfoResponse>[
        for (final DownloadListRow row in rows)
          if (row.asJobInfo() case final DownloadInfoResponse info) info,
      ],
      rows: rows,
      version: _optionalInt(json['version']),
      summary: switch (json['summary']) {
        final Map<String, dynamic> raw => DownloadRowsSummary.fromJson(raw),
        _ => null,
      },
      pausedByYou: json['paused_by_you'] is bool
          ? json['paused_by_you'] as bool
          : null,
    );
  }

  /// Solo las filas con job y pista (las que ya conocía M13): una fila de lote
  /// sin job o externa no cabe en [DownloadInfoResponse] y no se descarta,
  /// vive en [rows].
  final List<DownloadInfoResponse> items;

  /// Todas las filas del servidor, con ids anulables (M14 S8).
  final List<DownloadListRow> rows;

  /// Versión por usuario del estado de descargas (M19 §2); `null` si el
  /// servidor no la manda: el almacén la trata como desconocida.
  final int? version;

  /// Contadores de la raíz de `view=rows` (mismas claves que `view=summary`);
  /// `null` si el servidor no los manda.
  final DownloadRowsSummary? summary;

  /// M15: el usuario tiene sus descargas en pausa (`paused_by_you` de la raíz).
  /// `null` si el servidor no lo manda: no se asume ni pausa ni reanudado.
  final bool? pausedByYou;
}

/// Cuerpo de `GET /me/downloads?view=summary`: contadores tras deduplicar,
/// con las mismas reglas que `view=rows`. Una clave ausente cuenta 0.
class DownloadRowsSummary {
  const DownloadRowsSummary({
    this.downloading = 0,
    this.queued = 0,
    this.matching = 0,
    this.needsPick = 0,
    this.failed = 0,
  });

  factory DownloadRowsSummary.fromJson(Map<String, dynamic> json) {
    int count(String key) {
      final int? value = _optionalInt(json[key]);
      return value == null || value < 0 ? 0 : value;
    }

    return DownloadRowsSummary(
      downloading: count('downloading'),
      queued: count('queued'),
      matching: count('matching'),
      needsPick: count('needs_pick'),
      failed: count('failed'),
    );
  }

  final int downloading;
  final int queued;
  final int matching;
  final int needsPick;
  final int failed;

  /// La cifra de la insignia (spec §5): el grupo "Queued" incluye matching.
  int get activeCount => downloading + queued + matching;

  @override
  bool operator ==(Object other) =>
      other is DownloadRowsSummary &&
      other.downloading == downloading &&
      other.queued == queued &&
      other.matching == matching &&
      other.needsPick == needsPick &&
      other.failed == failed;

  @override
  int get hashCode =>
      Object.hash(downloading, queued, matching, needsPick, failed);
}

/// `row_state` de una fila de `GET /me/downloads` (M14 S8). Un valor ausente
/// o desconocido es [queued]: la lectura que no promete nada que el servidor
/// no haya dicho y que sigue contando como pendiente.
enum DownloadRowState {
  matching,
  queued,
  downloading,
  needsPick,
  failed;

  static DownloadRowState fromWire(Object? value) => switch (value) {
    'matching' => DownloadRowState.matching,
    'downloading' => DownloadRowState.downloading,
    'needs_pick' => DownloadRowState.needsPick,
    'failed' => DownloadRowState.failed,
    _ => DownloadRowState.queued,
  };
}

/// `queue_wait` de una fila en cola (M15, ADR-0028 §1): por qué espera. Un
/// valor desconocido es [waitingTurn], la lectura que no promete nada; un
/// valor ausente o que no es texto es `null`.
enum DownloadQueueWait {
  pausedByYou,
  pausedByAdmin,
  slowedDown,
  oneAtATime,
  yourLimit,
  waitingTurn,
  deferred,

  /// Solo del cliente, nunca viene del servidor: lo que enseña una fila tras
  /// «Resume all» hasta que llega su estado real (M15 U2, D-241).
  waitingToStart;

  static DownloadQueueWait? tryParse(Object? value) {
    if (value is! String) {
      return null;
    }
    return switch (value) {
      'paused_by_you' => DownloadQueueWait.pausedByYou,
      'paused_by_admin' => DownloadQueueWait.pausedByAdmin,
      'slowed_down' => DownloadQueueWait.slowedDown,
      'one_at_a_time' => DownloadQueueWait.oneAtATime,
      'your_limit' => DownloadQueueWait.yourLimit,
      'deferred' => DownloadQueueWait.deferred,
      _ => DownloadQueueWait.waitingTurn,
    };
  }
}

/// Lo que el servidor sabe de una fila sin pista de catálogo (`display_snapshot`).
class DownloadDisplaySnapshot {
  const DownloadDisplaySnapshot({
    required this.title,
    required this.artists,
    required this.durationMs,
    required this.thumbnail,
    this.artwork,
  });

  /// `null` si no es un objeto; los campos sueltos que falten se toleran.
  static DownloadDisplaySnapshot? tryParse(Object? raw) {
    if (raw is! Map<String, dynamic>) {
      return null;
    }
    final Object? artists = raw['artists'];
    return DownloadDisplaySnapshot(
      title: raw['title'] is String ? raw['title'] as String : '',
      artists: artists is List
          ? <String>[
              for (final Object? name in artists)
                if (name is String) name,
            ]
          : const <String>[],
      durationMs: _optionalInt(raw['duration']),
      thumbnail: raw['thumbnail'] is String ? raw['thumbnail'] as String : null,
      artwork: ServerArtwork.tryParse(raw['artwork']),
    );
  }

  final String title;
  final List<String> artists;
  final int? durationMs;
  final String? thumbnail;

  /// Carátula del servidor (m27 §3.1); `null` si falta o no es un objeto.
  final ServerArtwork? artwork;
}

/// Una fila de `GET /me/downloads` tal como la manda el servidor tras S8/S8b.
/// `jobId`, `trackId` y `variantKey` son nulos en filas de lote sin job y en
/// filas externas; no hay clave `track`.
class DownloadListRow {
  const DownloadListRow({
    required this.jobId,
    required this.trackId,
    required this.variantKey,
    required this.state,
    required this.rowState,
    required this.phase,
    required this.bytesDone,
    required this.bytesTotal,
    required this.percent,
    required this.speedBps,
    required this.etaS,
    required this.failureReason,
    required this.failureClass,
    required this.resolutionId,
    required this.externalVideoId,
    required this.displaySnapshot,
    this.attempt,
    this.progressSeq,
    this.queuePosition,
    this.queueWait,
    this.reprioritizable,
    this.bulkId,
  });

  factory DownloadListRow.fromJson(Map<String, dynamic> json) {
    return DownloadListRow(
      jobId: _optionalString(json['job_id']),
      trackId: _optionalString(json['track_id']),
      variantKey: _optionalString(json['variant_key']),
      state: _optionalString(json['state']) ?? '',
      rowState: DownloadRowState.fromWire(json['row_state']),
      phase: _optionalString(json['phase']),
      bytesDone: _optionalInt(json['bytes_done']),
      bytesTotal: _optionalInt(json['bytes_total']),
      percent: _optionalPercent(json['percent']),
      speedBps: _optionalDouble(json['speed_bps']),
      etaS: _optionalInt(json['eta_s']),
      failureReason: _optionalString(json['failure_reason']),
      failureClass: _optionalString(json['failure_class']),
      resolutionId: _optionalString(json['resolution_id']),
      externalVideoId: _optionalString(json['external_video_id']),
      displaySnapshot: DownloadDisplaySnapshot.tryParse(
        json['display_snapshot'],
      ),
      attempt: _optionalInt(json['attempt']),
      progressSeq: _optionalInt(json['progress_seq']),
      queuePosition: _optionalInt(json['queue_position']),
      queueWait: DownloadQueueWait.tryParse(json['queue_wait']),
      reprioritizable: json['reprioritizable'] is bool
          ? json['reprioritizable'] as bool
          : null,
      bulkId: _optionalString(json['bulk_id']),
    );
  }

  final String? jobId;
  final String? trackId;
  final String? variantKey;
  final String state;
  final DownloadRowState rowState;
  final String? phase;
  final int? bytesDone;
  final int? bytesTotal;
  final double? percent;
  final double? speedBps;
  final int? etaS;
  final String? failureReason;
  final String? failureClass;
  final String? resolutionId;
  final String? externalVideoId;
  final DownloadDisplaySnapshot? displaySnapshot;

  /// Con `progressSeq` ordenan el progreso de un job (M19 §3, regla 5).
  final int? attempt;
  final int? progressSeq;

  /// M15: puesto en la cola (`#n`) y motivo de espera. Sólo vienen con la fila
  /// en cola; `null` en un servidor que no los manda.
  final int? queuePosition;
  final DownloadQueueWait? queueWait;

  /// M15 S8: el servidor dice si tocar la fila la rota (está en la `Q` de un
  /// lote). `null` en un servidor anterior: Downloads usa entonces su
  /// heurística (`isDownloadRowRotatable`).
  final bool? reprioritizable;

  /// M15 F9: el lote que gobierna una fila diferida (sin job). Con 'trackId'
  /// es lo que hace falta para rotarla (ADR-0028 §5.1). `null` si no aplica o
  /// en un servidor anterior.
  final String? bulkId;

  /// La misma fila con el avance de un `download.progress`. Velocidad y ETA
  /// son los del evento: `null` los borra (M16 §1.3), no conserva los viejos.
  DownloadListRow withProgress({
    required int? attempt,
    required int? progressSeq,
    required String? phase,
    required int? bytesDone,
    required int? bytesTotal,
    required double? percent,
    required int? speedBps,
    required int? etaS,
  }) {
    return DownloadListRow(
      jobId: jobId,
      trackId: trackId,
      variantKey: variantKey,
      state: state,
      rowState: rowState,
      phase: phase,
      bytesDone: bytesDone,
      bytesTotal: bytesTotal,
      percent: percent,
      speedBps: speedBps?.toDouble(),
      etaS: etaS,
      failureReason: failureReason,
      failureClass: failureClass,
      resolutionId: resolutionId,
      externalVideoId: externalVideoId,
      displaySnapshot: displaySnapshot,
      attempt: attempt,
      progressSeq: progressSeq,
      queuePosition: queuePosition,
      queueWait: queueWait,
      reprioritizable: reprioritizable,
      bulkId: bulkId,
    );
  }

  /// La misma fila con otro motivo de espera (la capa optimista de U2).
  DownloadListRow withQueueWait(DownloadQueueWait? wait) =>
      _withQueue(position: queuePosition, wait: wait);

  /// La misma fila con otro puesto en la cola (la capa optimista de U3b).
  DownloadListRow withQueuePosition(int? position) =>
      _withQueue(position: position, wait: queueWait);

  /// Copia con los dos campos que las capas optimistas cambian. Los dos son
  /// obligatorios porque ambos admiten `null` y un valor por omisión no
  /// distinguiria «dejar como esta» de «poner a null».
  DownloadListRow _withQueue({
    required int? position,
    required DownloadQueueWait? wait,
  }) {
    return DownloadListRow(
      jobId: jobId,
      trackId: trackId,
      variantKey: variantKey,
      state: state,
      rowState: rowState,
      phase: phase,
      bytesDone: bytesDone,
      bytesTotal: bytesTotal,
      percent: percent,
      speedBps: speedBps,
      etaS: etaS,
      failureReason: failureReason,
      failureClass: failureClass,
      resolutionId: resolutionId,
      externalVideoId: externalVideoId,
      displaySnapshot: displaySnapshot,
      attempt: attempt,
      progressSeq: progressSeq,
      queuePosition: position,
      queueWait: wait,
      reprioritizable: reprioritizable,
      bulkId: bulkId,
    );
  }

  /// ¿Las dos filas dicen lo mismo? Campo a campo, sin `==` de valor: la
  /// identidad de una fila importa a quien la guarda en un mapa. Al añadir un
  /// campo hay que añadirlo aquí, o una foto idéntica lo ocultaría.
  bool hasSameContentAs(DownloadListRow other) {
    final DownloadDisplaySnapshot? mine = displaySnapshot;
    final DownloadDisplaySnapshot? theirs = other.displaySnapshot;
    final bool sameSnapshot = mine == null || theirs == null
        ? mine == theirs
        : mine.title == theirs.title &&
              mine.durationMs == theirs.durationMs &&
              mine.thumbnail == theirs.thumbnail &&
              _hasSameArtworkContent(mine.artwork, theirs.artwork) &&
              mine.artists.length == theirs.artists.length &&
              Iterable<int>.generate(
                mine.artists.length,
              ).every((int i) => mine.artists[i] == theirs.artists[i]);
    return sameSnapshot &&
        jobId == other.jobId &&
        trackId == other.trackId &&
        variantKey == other.variantKey &&
        state == other.state &&
        rowState == other.rowState &&
        phase == other.phase &&
        bytesDone == other.bytesDone &&
        bytesTotal == other.bytesTotal &&
        percent == other.percent &&
        speedBps == other.speedBps &&
        etaS == other.etaS &&
        failureReason == other.failureReason &&
        failureClass == other.failureClass &&
        resolutionId == other.resolutionId &&
        externalVideoId == other.externalVideoId &&
        attempt == other.attempt &&
        progressSeq == other.progressSeq &&
        queuePosition == other.queuePosition &&
        queueWait == other.queueWait &&
        reprioritizable == other.reprioritizable &&
        bulkId == other.bulkId;
  }

  /// Clave de fila del servidor (`merge_download_rows._key`).
  String get key => downloadRowKey(
    trackId: trackId,
    variantKey: variantKey,
    externalVideoId: externalVideoId,
    resolutionId: resolutionId,
  );

  /// Spec §19.1: una fila sin job no ofrece Cancel propio; se cancela desde
  /// el "Cancel download" de la lista.
  bool get canCancel => jobId != null;

  /// Reintentar pide `POST /me/downloads` con pista y variante.
  bool get canRetry =>
      rowState == DownloadRowState.failed &&
      trackId != null &&
      variantKey != null;

  DownloadInfoResponse? asJobInfo() {
    final String? job = jobId;
    final String? track = trackId;
    if (job == null || track == null) {
      return null;
    }
    return DownloadInfoResponse(
      jobId: job,
      trackId: track,
      state: state,
      bytesDone: bytesDone,
      bytesTotal: bytesTotal,
      percent: percent,
      speedBps: speedBps,
      etaS: etaS,
    );
  }
}

/// La clave con la que el servidor fusiona filas (`download_rows.py _key`):
/// `(track, track_id, variant_key)` si hay pista, si no `(external, id)`.
///
/// Un pick de importación (M20 [DM-9]) no tiene pista ni vídeo externo hasta
/// que se elige: sin [resolutionId] todos compartirían `external|` y la lista
/// se quedaría con uno solo.
String downloadRowKey({
  required String? trackId,
  required String? variantKey,
  required String? externalVideoId,
  String? resolutionId,
}) {
  if (trackId != null) {
    return 'track|$trackId|${variantKey ?? ''}';
  }
  if (externalVideoId == null && resolutionId != null) {
    return 'resolution|$resolutionId';
  }
  return 'external|${externalVideoId ?? ''}';
}

/// Una entrada de `removed` (M19 §2): la fila ya no está, y [rowState] es el
/// estado final que dice el servidor (p. ej. `available`), no uno calculado.
class RemovedDownloadRow {
  const RemovedDownloadRow({
    required this.trackId,
    required this.variantKey,
    required this.externalVideoId,
    required this.rowState,
    this.resolutionId,
  });

  factory RemovedDownloadRow.fromJson(Map<String, dynamic> json) {
    return RemovedDownloadRow(
      trackId: _optionalString(json['track_id']),
      variantKey: _optionalString(json['variant_key']),
      externalVideoId: _optionalString(json['external_video_id']),
      rowState: _optionalString(json['row_state']) ?? '',
      resolutionId: _optionalString(json['resolution_id']),
    );
  }

  final String? trackId;
  final String? variantKey;
  final String? externalVideoId;
  final String rowState;

  /// Sólo en el `removed` de un pick de importación (M20 §9.6): sin él la
  /// clave saldría `external|` y la fila viva `resolution|<id>` no se quitaría.
  final String? resolutionId;

  String get key => downloadRowKey(
    trackId: trackId,
    variantKey: variantKey,
    externalVideoId: externalVideoId,
    resolutionId: resolutionId,
  );
}

// --- Helpers de parseo, igual de estrictos que los de `catalog_responses.dart` ---

String _requireString(Map<String, dynamic> json, String field, String context) {
  final Object? value = json[field];
  if (value is String) {
    return value;
  }
  throw FormatException('$context: falta o no es texto ($field)');
}

String? _optionalString(Object? value) => value is String ? value : null;

int? _optionalInt(Object? value) => value is int ? value : null;

/// Un valor no finito (`1e400` llega como infinito) se trata como ausente.
double? _optionalDouble(Object? value) {
  if (value is! num || !value.toDouble().isFinite) {
    return null;
  }
  return value.toDouble();
}

/// El servidor manda 0-100; lo que se salga de ahí se recorta.
double? _optionalPercent(Object? value) =>
    _optionalDouble(value)?.clamp(0.0, 100.0);

/// R-M5: el contenido de una carátula es su id, su estado y su blurhash. `url`
/// y `expires_at` cambian en cada renovación del ticket y no cuentan; si
/// contaran, cada renovación parecería un cambio de contenido.
bool _hasSameArtworkContent(ServerArtwork? mine, ServerArtwork? theirs) {
  if (mine == null || theirs == null) {
    return mine == theirs;
  }
  return mine.artworkId == theirs.artworkId &&
      mine.state == theirs.state &&
      mine.blurhash == theirs.blurhash;
}
