/// Almacén del estado de descargas del usuario (M19 C2,
/// `docs/specifications/m19-realtime.md` §3).
///
/// Una sola fuente para Downloads, la insignia y las listas. Dos ideas lo
/// sostienen:
///
/// - **Suelo por usuario y faceta.** El servidor numera cada cambio; el almacén
///   guarda la versión máxima vista de cada faceta (filas, lotes, resumen) y
///   descarta la parte de cualquier foto, cambio o respuesta que quede por
///   debajo del suelo de esa faceta (una foto vieja que llega después de la
///   respuesta de un cancel no puede resucitar la fila). Cada respuesta solo
///   aplica, y solo sube el suelo de, las facetas que trae.
/// - **Mapea, no recalcula.** El estado de una fila es su `row_state` tal cual.
///
/// El progreso no lleva versión: va fuera del suelo y se ordena por
/// `(attempt, progress_seq)`.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../data/api/realtime_events.dart';
import '../data/api/response_artworks.dart';
import 'artwork_store.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';

class DownloadSyncState {
  const DownloadSyncState({
    this.rowsFloor,
    this.hasRowsSnapshot = false,
    this.bulksFloor,
    this.summaryFloor,
    this.rows = const <String, DownloadListRow>{},
    this.departed = const <String, String>{},
    this.externalKeys = const <String, String>{},
    this.bulks = const <Map<String, Object?>>[],
    this.summary = const DownloadRowsSummary(),
    this.structuralRevision = 0,
    this.resyncRevision = 0,
    this.pausedByYou,
  });

  /// Versión máxima vista de cada faceta; `null` si aún no se ha visto
  /// ninguna. Una respuesta solo mueve el suelo de las facetas que trae: un
  /// resumen v11 no debe descartar un cambio de filas v10 que llega después.
  final int? rowsFloor;

  /// La faceta de filas entró por una foto o un delta que traía filas. Distinto
  /// de `rowsFloor != null`: la respuesta de una acción sube el suelo sin filas.
  final bool hasRowsSnapshot;

  final int? bulksFloor;
  final int? summaryFloor;

  /// Filas vivas por la clave de `merge_download_rows` (`DownloadListRow.key`).
  final Map<String, DownloadListRow> rows;

  /// Claves que salieron de la lista, con el `row_state` final del servidor
  /// (p. ej. `available`): las listas lo superponen sobre sus filas.
  final Map<String, String> departed;

  /// Índice secundario `external_video_id -> clave` de las filas (vivas o en
  /// [departed]) que son pista local y conocen su `video_id`: una fila externa
  /// que se identificó pasa de `external|<vid>` a `track|…` y las listas, que
  /// siguen teniéndola por su `video_id`, la encuentran por aquí (M19 §2,
  /// «Identidad que cambia»).
  final Map<String, String> externalKeys;

  /// Lotes tal como los manda el servidor (`bulk_reader`), por `id`.
  final List<Map<String, Object?>> bulks;
  final DownloadRowsSummary summary;

  /// Sube cuando entran o salen filas o lotes, o llega una foto o un delta que
  /// los cambia (nunca con un tick de progreso ni con el resumen). Una foto
  /// igual a lo que ya hay (mismas filas en el mismo orden, mismos lotes e
  /// índices) no lo sube. Quien
  /// solo necesita saber si "algo estructural cambió" escucha este contador y
  /// evita recorrer el almacén en cada tick, que llega varias veces por segundo.
  final int structuralRevision;

  /// Sube con cada foto del **canal**, aunque sea igual al almacén (no con la
  /// REST ni con el progreso): el canal sólo manda foto tras perder continuidad
  /// y lo ocurrido en el hueco no está en ella (una pista completada desde otro
  /// dispositivo, las filas que salieron), así que las listas visibles vuelven
  /// a leer (M19 §3, «Modelo de `departed`», regla c).
  final int resyncRevision;

  /// El usuario tiene sus descargas en pausa, según el servidor (M15 C3, D-229):
  /// sale de la raíz de `GET /me/downloads` o de la respuesta de pausar y
  /// reanudar. `null` si el servidor no lo manda todavía; entonces no hay botón.
  final bool? pausedByYou;

  DownloadSyncState copyWith({
    int? rowsFloor,
    bool? hasRowsSnapshot,
    int? bulksFloor,
    int? summaryFloor,
    Map<String, DownloadListRow>? rows,
    Map<String, String>? departed,
    Map<String, String>? externalKeys,
    List<Map<String, Object?>>? bulks,
    DownloadRowsSummary? summary,
    bool? pausedByYou,
  }) {
    return DownloadSyncState(
      rowsFloor: rowsFloor ?? this.rowsFloor,
      hasRowsSnapshot: hasRowsSnapshot ?? this.hasRowsSnapshot,
      bulksFloor: bulksFloor ?? this.bulksFloor,
      summaryFloor: summaryFloor ?? this.summaryFloor,
      rows: rows ?? this.rows,
      departed: departed ?? this.departed,
      externalKeys: externalKeys ?? this.externalKeys,
      bulks: bulks ?? this.bulks,
      summary: summary ?? this.summary,
      structuralRevision: structuralRevision,
      resyncRevision: resyncRevision,
      pausedByYou: pausedByYou ?? this.pausedByYou,
    );
  }
}

final NotifierProvider<DownloadSyncStore, DownloadSyncState>
downloadSyncStoreProvider =
    NotifierProvider<DownloadSyncStore, DownloadSyncState>(
      DownloadSyncStore.new,
    );

class DownloadSyncStore extends Notifier<DownloadSyncState> {
  /// M16 §1.2: pasado este plazo sin aviso del job, su velocidad y ETA dejan de
  /// mostrarse. Es el mismo valor que `SPEED_STALE_S` del servidor.
  static const Duration speedStaleAfter = Duration(seconds: 5);

  StreamSubscription<RealtimeEvent>? _eventsSubscription;
  final Map<String, Timer> _speedExpiry = <String, Timer>{};

  @override
  DownloadSyncState build() {
    // Lo primero: lo que se registre tras un `return` temprano no se desharía.
    ref.onDispose(() {
      for (final Timer timer in _speedExpiry.values) {
        timer.cancel();
      }
      _speedExpiry.clear();
      unawaited(_eventsSubscription?.cancel());
      _eventsSubscription = null;
    });

    final String? userId = ref.watch(
      sessionControllerProvider.select((SessionState s) => s.user?.id),
    );
    if (userId == null) {
      return const DownloadSyncState();
    }
    // Leer el estado fuerza al canal a reconstruirse antes que `events`, que
    // devuelve el canal del usuario actual. Mirar solo el notifier evita que
    // cada cambio de conexión reinicie el suelo.
    ref.read(realtimeChannelControllerProvider);
    _eventsSubscription = ref
        .read(realtimeChannelControllerProvider.notifier)
        .events
        .listen(_onEvent);
    return const DownloadSyncState();
  }

  void _onEvent(RealtimeEvent event) {
    switch (event) {
      case DownloadsSnapshotEvent():
        final List<DownloadListRow> rows;
        final DownloadRowsSummary summary;
        try {
          rows = _rows(event.rows);
          summary = DownloadRowsSummary.fromJson(event.summary);
        } on Object catch (error) {
          _logDiscarded('downloads_snapshot', error);
          return;
        }
        applySnapshot(
          version: event.version,
          rows: rows,
          bulks: event.bulks,
          summary: summary,
          isFromChannel: true,
          pausedByYou: event.pausedByYou,
        );
      case DownloadsChangedEvent():
        final List<DownloadListRow> upserts;
        final List<RemovedDownloadRow> removed;
        final DownloadRowsSummary summary;
        try {
          upserts = _rows(event.upserts);
          removed = <RemovedDownloadRow>[
            for (final Map<String, Object?> item in event.removed)
              RemovedDownloadRow.fromJson(item),
          ];
          summary = DownloadRowsSummary.fromJson(event.summary);
        } on Object catch (error) {
          _logDiscarded('downloads_changed', error);
          return;
        }
        applyChanged(
          version: event.version,
          upserts: upserts,
          removed: removed,
          bulks: event.bulks,
          summary: summary,
          pausedByYou: event.pausedByYou,
        );
      case DownloadProgressEvent():
        applyProgress(
          jobId: event.jobId,
          attempt: event.attempt,
          progressSeq: event.progressSeq,
          phase: event.phase,
          bytesDone: event.bytesDone,
          bytesTotal: event.bytesTotal,
          percent: event.percent,
          speedBps: event.speedBps,
          etaS: event.etaS,
        );
      case AdminDownloadsQueueChangedEvent():
      case AdminDownloadsAccountChangedEvent():
      case AdminDownloadProgressEvent():
      case ArtworkChangedEvent():
      case PlaylistImportChangedEvent():
      case AccountLinkChangedEvent():
      case LastFmScrobblingChangedEvent():
      case LovedSyncChangedEvent():
      case PersonalizationStatusChangedEvent():
      case PersonalizationInvalidatedEvent():
      case RealtimeHello():
      case AccountStatusChangedEvent():
      case AccountPermissionsChangedEvent():
      case SessionRevokedEvent():
      case ReauthorizeRequiredEvent():
      case StreamClosingEvent():
        break;
    }
  }

  /// Un evento con filas malformadas se descarta entero. Solo el tipo del
  /// error: el mensaje de una `FormatException` cita texto de la red.
  void _logDiscarded(String eventName, Object error) {
    debugPrint(
      'DownloadSyncStore: evento "$eventName" descartado (${error.runtimeType})',
    );
  }

  List<DownloadListRow> _rows(
    List<Map<String, Object?>> raw,
  ) => <DownloadListRow>[
    for (final Map<String, Object?> item in raw) DownloadListRow.fromJson(item),
  ];

  /// Decide si [version] entra en una faceta con ese [floor]. Una versión
  /// ausente es "desconocida", más baja que cualquier conocida: solo entra en
  /// una faceta sin suelo, y nunca lo sube.
  static bool _admits(int? version, int? floor) {
    if (floor == null) {
      return true;
    }
    return version != null && version >= floor;
  }

  static int? _raised(int? version, int? floor) {
    if (version == null) {
      return floor;
    }
    return floor == null || version > floor ? version : floor;
  }

  /// Foto completa (SSE o `GET /me/downloads`). Cada faceta entra contra su
  /// suelo: filas y resumen siempre vienen; [bulks] nulo es "esta foto no trae
  /// lotes" (la REST), y no vacía ni mueve el suelo de los que puso el canal.
  /// Devuelve si entró la faceta de filas, la principal de la foto.
  ///
  /// [isFromChannel] distingue el `downloads.snapshot` del canal de la lectura
  /// REST de respaldo (M19 §3, «Modelo de `departed`»): la del canal vacía
  /// `departed` (una vez por conexión) y avisa a las listas con
  /// [DownloadSyncState.resyncRevision]; la REST lo conserva salvo las claves
  /// que reaparecen en sus filas.
  bool applySnapshot({
    required int? version,
    required List<DownloadListRow> rows,
    required DownloadRowsSummary summary,
    List<Map<String, Object?>>? bulks,
    bool isFromChannel = false,
    bool? pausedByYou,
  }) {
    final DownloadSyncState before = state;
    final bool rowsAdmitted = _admits(version, before.rowsFloor);
    if (rowsAdmitted) {
      _mergeArtworks(rows);
    }
    final bool bulksAdmitted =
        bulks != null && _admits(version, before.bulksFloor);
    final bool summaryAdmitted = _admits(version, before.summaryFloor);
    final Set<String> snapshotKeys = <String>{
      for (final DownloadListRow row in rows) row.key,
    };
    // Una foto no trae información de las filas que salieron: la del canal
    // cierra el puente (las listas releen), la REST lo conserva para que el
    // «Matching» de la superposición propia de una cancelación no vuelva.
    // Sólo se quita lo que reaparece en las filas.
    final Map<String, String> departed = !rowsAdmitted
        ? before.departed
        : isFromChannel
        ? const <String, String>{}
        : <String, String>{
            for (final MapEntry<String, String> gone in before.departed.entries)
              if (!snapshotKeys.contains(gone.key)) gone.key: gone.value,
          };
    final Map<String, DownloadListRow> admittedRows = rowsAdmitted
        ? <String, DownloadListRow>{
            for (final DownloadListRow row in rows)
              row.key: _keepingNewerProgress(row, before.rows[row.key]),
          }
        : before.rows;
    // El índice sigue a `departed`: una fila que sale conserva su entrada
    // mientras el puente la necesite.
    final Map<String, String> admittedExternalKeys = rowsAdmitted
        ? <String, String>{
            for (final MapEntry<String, String> entry
                in before.externalKeys.entries)
              if (departed.containsKey(entry.value)) entry.key: entry.value,
            for (final DownloadListRow row in rows)
              if (_isIndexed(row.trackId, row.externalVideoId))
                row.externalVideoId!: row.key,
          }
        : before.externalKeys;
    final List<Map<String, Object?>> admittedBulks = bulksAdmitted
        ? bulks
        : before.bulks;
    final DownloadRowsSummary admittedSummary = summaryAdmitted
        ? summary
        : before.summary;

    // Una foto igual a lo que ya hay no cambia nada salvo los suelos y el
    // resumen, que se aplica siempre (la insignia no se congela; R16-B4):
    // los mapas conservan su identidad y `structuralRevision` no sube. Ante una
    // foto igual las listas sólo releen por la foto del canal, que sube
    // `resyncRevision` siempre: lo ocurrido en el hueco no está en ella (regla c de la spec §3).
    final bool isUnchanged =
        (before.hasRowsSnapshot || !rowsAdmitted) &&
        _sameRows(admittedRows, before.rows) &&
        mapEquals(admittedExternalKeys, before.externalKeys) &&
        mapEquals(departed, before.departed) &&
        _sameJson(admittedBulks, before.bulks);
    state = DownloadSyncState(
      rowsFloor: rowsAdmitted
          ? _raised(version, before.rowsFloor)
          : before.rowsFloor,
      hasRowsSnapshot: before.hasRowsSnapshot || rowsAdmitted,
      bulksFloor: bulksAdmitted
          ? _raised(version, before.bulksFloor)
          : before.bulksFloor,
      summaryFloor: summaryAdmitted
          ? _raised(version, before.summaryFloor)
          : before.summaryFloor,
      rows: isUnchanged ? before.rows : admittedRows,
      departed: isUnchanged ? before.departed : departed,
      externalKeys: isUnchanged ? before.externalKeys : admittedExternalKeys,
      bulks: isUnchanged ? before.bulks : admittedBulks,
      summary: admittedSummary,
      structuralRevision: !isUnchanged && (rowsAdmitted || bulksAdmitted)
          ? before.structuralRevision + 1
          : before.structuralRevision,
      resyncRevision: isFromChannel
          ? before.resyncRevision + 1
          : before.resyncRevision,
      pausedByYou: rowsAdmitted
          ? (pausedByYou ?? before.pausedByYou)
          : before.pausedByYou,
    );
    if (rowsAdmitted) {
      _armSpeedExpiryForChanged(admittedRows, before.rows);
    }
    return rowsAdmitted;
  }

  /// La carátula de cada fila (`display_snapshot.artwork`) entra en el almacén
  /// de carátulas al aplicar las filas; el almacén no mira el ticket.
  void _mergeArtworks(List<DownloadListRow> rows) {
    ref
        .read(artworkStoreProvider.notifier)
        .mergeAll(artworksOfDownloadRows(rows));
  }

  static bool _sameRows(
    Map<String, DownloadListRow> next,
    Map<String, DownloadListRow> current,
  ) {
    if (identical(next, current)) {
      return true;
    }
    if (next.length != current.length) {
      return false;
    }
    // En el orden del mapa: las pantallas pintan `rows.values` tal cual y la
    // foto es lo que corrige el orden en que llegaron los deltas (R16-M3).
    final Iterator<MapEntry<String, DownloadListRow>> nextEntries =
        next.entries.iterator;
    final Iterator<MapEntry<String, DownloadListRow>> currentEntries =
        current.entries.iterator;
    while (nextEntries.moveNext() && currentEntries.moveNext()) {
      if (nextEntries.current.key != currentEntries.current.key ||
          !currentEntries.current.value.hasSameContentAs(
            nextEntries.current.value,
          )) {
        return false;
      }
    }
    return true;
  }

  /// Igualdad de valores JSON (mapas, listas y escalares): los lotes llegan
  /// tal como los manda el servidor.
  static bool _sameJson(Object? a, Object? b) {
    if (identical(a, b)) {
      return true;
    }
    if (a is Map && b is Map) {
      return a.length == b.length &&
          a.entries.every(
            (MapEntry<dynamic, dynamic> e) =>
                b.containsKey(e.key) && _sameJson(e.value, b[e.key]),
          );
    }
    if (a is List && b is List) {
      return a.length == b.length &&
          Iterable<int>.generate(
            a.length,
          ).every((int i) => _sameJson(a[i], b[i]));
    }
    return a == b;
  }

  /// Solo los contadores (`GET /me/downloads?view=summary`, la insignia), bajo
  /// el suelo del resumen. No toca filas ni lotes: esa vista no los trae, y por
  /// eso tampoco mueve sus suelos. Devuelve si entró.
  bool applySummary({
    required int? version,
    required DownloadRowsSummary summary,
  }) {
    if (!_admits(version, state.summaryFloor)) {
      return false;
    }
    state = state.copyWith(
      summaryFloor: _raised(version, state.summaryFloor),
      summary: summary,
    );
    return true;
  }

  /// Delta del canal. `removed` se aplica antes que `upserts`. Solo cuentan las
  /// facetas que trae: sin filas, [bulks] o [summary] no se mueve su suelo.
  /// [hasRowsSnapshot] solo lo pone una foto ([applySnapshot]); un delta no lo
  /// cambia: sin foto previa seria una lista parcial, y no vale como "cargado".
  /// [alwaysTouchesRows] cuenta la faceta de filas aunque no traiga ninguna (la
  /// respuesta de una cancelación): sube el suelo y descarta lo anterior.
  void applyChanged({
    required int? version,
    required List<DownloadListRow> upserts,
    required List<RemovedDownloadRow> removed,
    required List<Map<String, Object?>> bulks,
    required DownloadRowsSummary? summary,
    bool alwaysTouchesRows = false,
    bool alwaysTouchesBulks = false,
    Set<String> answeredKeys = const <String>{},
    bool? pausedByYou,
  }) {
    final DownloadSyncState before = state;
    final bool rowsAdmitted =
        (alwaysTouchesRows ||
            pausedByYou != null ||
            upserts.isNotEmpty ||
            removed.isNotEmpty) &&
        _admits(version, before.rowsFloor);
    final bool bulksAdmitted =
        (alwaysTouchesBulks || bulks.isNotEmpty) &&
        _admits(version, before.bulksFloor);
    final bool summaryAdmitted =
        summary != null && _admits(version, before.summaryFloor);

    Map<String, DownloadListRow> rows = before.rows;
    Map<String, String> departed = before.departed;
    Map<String, String> externalKeys = before.externalKeys;
    if (rowsAdmitted) {
      _mergeArtworks(upserts);
      rows = <String, DownloadListRow>{...before.rows};
      departed = <String, String>{...before.departed};
      // El índice solo se copia si algún elemento aporta un `video_id`.
      bool indexCopied = false;
      void index(String? trackId, String? videoId, String key) {
        if (!_isIndexed(trackId, videoId)) {
          return;
        }
        if (!indexCopied) {
          externalKeys = <String, String>{...before.externalKeys};
          indexCopied = true;
        }
        externalKeys[videoId!] = key;
      }

      // Un cambio de identidad no es una salida: el `removed` de `external|<vid>`
      // junto al `upsert` de la pista con ese `external_video_id` es un artefacto
      // de la fila sin pista, y su `row_state` no cuenta.
      final Set<String> upsertedVideoIds = <String>{
        for (final DownloadListRow row in upserts) ?row.externalVideoId,
      };
      for (final RemovedDownloadRow gone in removed) {
        rows.remove(gone.key);
        if (upsertedVideoIds.contains(gone.externalVideoId)) {
          continue;
        }
        departed[gone.key] = gone.rowState;
        index(gone.trackId, gone.externalVideoId, gone.key);
      }
      departed.removeWhere((String key, _) => answeredKeys.contains(key));
      for (final DownloadListRow row in upserts) {
        rows[row.key] = _keepingNewerProgress(row, before.rows[row.key]);
        departed.remove(row.key);
        index(row.trackId, row.externalVideoId, row.key);
      }
    }
    state = DownloadSyncState(
      rowsFloor: rowsAdmitted
          ? _raised(version, before.rowsFloor)
          : before.rowsFloor,
      hasRowsSnapshot: before.hasRowsSnapshot,
      bulksFloor: bulksAdmitted
          ? _raised(version, before.bulksFloor)
          : before.bulksFloor,
      summaryFloor: summaryAdmitted
          ? _raised(version, before.summaryFloor)
          : before.summaryFloor,
      rows: rows,
      departed: departed,
      externalKeys: externalKeys,
      bulks: bulksAdmitted ? _mergedBulks(before.bulks, bulks) : before.bulks,
      summary: summaryAdmitted ? summary : before.summary,
      structuralRevision: rowsAdmitted || bulksAdmitted
          ? before.structuralRevision + 1
          : before.structuralRevision,
      resyncRevision: before.resyncRevision,
      pausedByYou: rowsAdmitted
          ? (pausedByYou ?? before.pausedByYou)
          : before.pausedByYou,
    );
    if (rowsAdmitted) {
      _armSpeedExpiryForChanged(rows, before.rows);
    }
  }

  /// Respuesta de pausar o reanudar (M15 C3): sube el suelo de filas con su
  /// `version`, igual que una rotación, y la etiqueta cambia con ella. Una
  /// respuesta por debajo del suelo (el canal ya trajo algo más nuevo) no la
  /// cambia.
  void applyPauseResponse({required int? version, required bool pausedByYou}) {
    final bool isAdmitted = _admits(version, state.rowsFloor);
    applyActionResponse(version: version, rows: true, touchesBulks: true);
    if (isAdmitted) {
      state = state.copyWith(pausedByYou: pausedByYou);
    }
  }

  /// Respuesta de una acción: filas (descarga, cancelación) o lotes (lote),
  /// cada una bajo su suelo; es lo que impide que una foto anterior deshaga su
  /// efecto. [rows] marca la respuesta de una acción sobre una fila (descarga,
  /// cancelación, reintento): sube el suelo de filas con su [version] aunque no
  /// traiga ninguna. No se construye una fila a partir del cuerpo del job: el
  /// `row_state` es del servidor y aquí no se recalcula.
  ///
  /// [answeredKey] es la clave de la fila sobre la que se actuó, si quien llama
  /// la conoce: la respuesta la quita de `departed` (la acción la devuelve a la
  /// lista). Solo descargar y reintentar la pasan: la respuesta de una
  /// cancelación no, porque el `removed` del canal puede llegar antes que ella y
  /// borraría la salida (M19 C9a, A1). Sin ella no se inventa una.
  void applyActionResponse({
    required int? version,
    String? answeredKey,
    bool rows = false,
    bool touchesBulks = false,
    List<DownloadListRow> upserts = const <DownloadListRow>[],
    List<RemovedDownloadRow> removed = const <RemovedDownloadRow>[],
    List<Map<String, Object?>> bulks = const <Map<String, Object?>>[],
  }) {
    applyChanged(
      version: version,
      upserts: upserts,
      removed: removed,
      bulks: bulks,
      summary: null,
      alwaysTouchesRows: rows,
      alwaysTouchesBulks: touchesBulks,
      answeredKeys: <String>{?answeredKey, ?_identifiedKeyOf(answeredKey)},
    );
  }

  /// La fila que contesta una descarga externa (`external|<vid>`) puede estar en
  /// `departed` bajo su clave identificada: el índice `externalKeys[vid]` la
  /// resuelve, y esa entrada también debe quitarse o seguiría mandando.
  String? _identifiedKeyOf(String? answeredKey) {
    const String prefix = 'external|';
    if (answeredKey == null || !answeredKey.startsWith(prefix)) {
      return null;
    }
    return state.externalKeys[answeredKey.substring(prefix.length)];
  }

  /// Avance de un job. Sin versión, fuera del suelo; solo sobre una fila
  /// `downloading` del mismo `job_id` y con `(attempt, progress_seq)` mayor.
  void applyProgress({
    required String jobId,
    required int? attempt,
    required int? progressSeq,
    required String? phase,
    required int? bytesDone,
    required int? bytesTotal,
    required double? percent,
    int? speedBps,
    int? etaS,
  }) {
    for (final MapEntry<String, DownloadListRow> entry in state.rows.entries) {
      final DownloadListRow row = entry.value;
      if (row.jobId != jobId) {
        continue;
      }
      if (row.rowState != DownloadRowState.downloading ||
          !_isNewer(attempt, progressSeq, row.attempt, row.progressSeq)) {
        return;
      }
      state = state.copyWith(
        rows: <String, DownloadListRow>{
          ...state.rows,
          entry.key: row.withProgress(
            attempt: attempt,
            progressSeq: progressSeq,
            phase: phase,
            bytesDone: bytesDone,
            bytesTotal: bytesTotal,
            percent: percent,
            speedBps: speedBps,
            etaS: etaS,
          ),
        },
      );
      _armSpeedExpiry(jobId, attempt, progressSeq, hasSpeed: speedBps != null);
      return;
    }
  }

  /// Una fila admitida por foto o delta con velocidad también caduca: sin
  /// esto sólo caducaban las que llegaron por `applyProgress`. Sólo rearma las
  /// filas cuyo aviso cambió respecto a [before].
  void _armSpeedExpiryForChanged(
    Map<String, DownloadListRow> admitted,
    Map<String, DownloadListRow> before,
  ) {
    for (final MapEntry<String, DownloadListRow> entry in admitted.entries) {
      final DownloadListRow row = entry.value;
      final DownloadListRow? old = before[entry.key];
      if (row.jobId == null ||
          row.rowState != DownloadRowState.downloading ||
          row.speedBps == null ||
          (old != null &&
              old.jobId == row.jobId &&
              old.attempt == row.attempt &&
              old.progressSeq == row.progressSeq)) {
        continue;
      }
      _armSpeedExpiry(row.jobId!, row.attempt, row.progressSeq, hasSpeed: true);
    }
  }

  /// M16 §1.2: por SSE no llega nada si los bytes se paran, así que la
  /// velocidad recibida caduca aquí. Un aviso nuevo del job rearma el plazo.
  void _armSpeedExpiry(
    String jobId,
    int? attempt,
    int? progressSeq, {
    required bool hasSpeed,
  }) {
    _speedExpiry.remove(jobId)?.cancel();
    if (!hasSpeed) {
      return;
    }
    _speedExpiry[jobId] = Timer(speedStaleAfter, () {
      _speedExpiry.remove(jobId);
      _clearSpeed(jobId, attempt, progressSeq);
    });
  }

  /// Sólo borra si la fila sigue en el aviso que armó el plazo: una foto o un
  /// delta posterior ya trajo valores más nuevos.
  void _clearSpeed(String jobId, int? attempt, int? progressSeq) {
    for (final MapEntry<String, DownloadListRow> entry in state.rows.entries) {
      final DownloadListRow row = entry.value;
      if (row.jobId != jobId) {
        continue;
      }
      if (row.attempt != attempt || row.progressSeq != progressSeq) {
        return;
      }
      state = state.copyWith(
        rows: <String, DownloadListRow>{
          ...state.rows,
          entry.key: row.withProgress(
            attempt: row.attempt,
            progressSeq: row.progressSeq,
            phase: row.phase,
            bytesDone: row.bytesDone,
            bytesTotal: row.bytesTotal,
            percent: row.percent,
            speedBps: null,
            etaS: null,
          ),
        },
      );
      return;
    }
  }

  /// M19 §3, regla 4: una foto o un delta no hacen retroceder la barra. Si la
  /// fila de memoria descarga el mismo job y su progreso es más nuevo por la
  /// regla 5, conserva ese progreso y toma el resto de [incoming].
  static DownloadListRow _keepingNewerProgress(
    DownloadListRow incoming,
    DownloadListRow? known,
  ) {
    if (known == null ||
        incoming.jobId == null ||
        incoming.jobId != known.jobId ||
        incoming.rowState != DownloadRowState.downloading ||
        known.rowState != DownloadRowState.downloading ||
        !_isNewer(
          known.attempt,
          known.progressSeq,
          incoming.attempt,
          incoming.progressSeq,
        )) {
      return incoming;
    }
    return incoming.withProgress(
      attempt: known.attempt,
      progressSeq: known.progressSeq,
      phase: known.phase,
      bytesDone: known.bytesDone,
      bytesTotal: known.bytesTotal,
      percent: known.percent,
      speedBps: known.speedBps?.round(),
      etaS: known.etaS,
    );
  }

  /// Solo se indexan filas con pista y `video_id`: la externa ya se encuentra
  /// por `external|<vid>`, y apuntarla aquí pisaría la identidad nueva si su
  /// `removed` llegase tarde. `applyProgress` no cambia claves y no lo toca.
  static bool _isIndexed(String? trackId, String? videoId) =>
      trackId != null && videoId != null;

  /// Orden lexicográfico por `(attempt, seq)` con nulo por debajo de todo.
  static bool _isNewer(
    int? attempt,
    int? seq,
    int? knownAttempt,
    int? knownSeq,
  ) {
    final int byAttempt = (attempt ?? -1).compareTo(knownAttempt ?? -1);
    if (byAttempt != 0) {
      return byAttempt > 0;
    }
    return (seq ?? -1) > (knownSeq ?? -1);
  }

  static List<Map<String, Object?>> _mergedBulks(
    List<Map<String, Object?>> current,
    List<Map<String, Object?>> changed,
  ) {
    if (changed.isEmpty) {
      return current;
    }
    final Map<Object?, Map<String, Object?>> byId =
        <Object?, Map<String, Object?>>{
          for (final Map<String, Object?> bulk in current) bulk['id']: bulk,
        };
    for (final Map<String, Object?> bulk in changed) {
      byId[bulk['id']] = bulk;
    }
    return byId.values.toList(growable: false);
  }
}
