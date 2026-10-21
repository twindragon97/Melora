/// Almacén del estado de descargas del usuario (M19 C2,
/// `docs/specifications/m19-realtime.md` §3).
///
/// Una sola fuente para Downloads, la insignia y las listas. Dos ideas lo
/// sostienen:
///
/// - **Suelo por usuario.** El servidor numera cada cambio; el almacén guarda
///   la versión máxima vista y descarta la parte de estado de descarga de
///   cualquier foto, cambio o respuesta por debajo (una foto vieja que llega
///   después de la respuesta de un cancel no puede resucitar la fila).
/// - **Mapea, no recalcula.** El estado de una fila es su `row_state` tal cual.
///
/// El progreso no lleva versión: va fuera del suelo y se ordena por
/// `(attempt, progress_seq)`.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../data/api/realtime_events.dart';
import 'realtime_channel_controller.dart';
import 'session_controller.dart';

class DownloadSyncState {
  const DownloadSyncState({
    this.floor,
    this.rows = const <String, DownloadListRow>{},
    this.departed = const <String, String>{},
    this.bulks = const <Map<String, Object?>>[],
    this.summary = const DownloadRowsSummary(),
  });

  /// Versión máxima vista; `null` si aún no se ha visto ninguna.
  final int? floor;

  /// Filas vivas por la clave de `merge_download_rows` (`DownloadListRow.key`).
  final Map<String, DownloadListRow> rows;

  /// Claves que salieron de la lista, con el `row_state` final del servidor
  /// (p. ej. `available`): las listas lo superponen sobre sus filas.
  final Map<String, String> departed;

  /// Lotes tal como los manda el servidor (`bulk_reader`), por `id`.
  final List<Map<String, Object?>> bulks;
  final DownloadRowsSummary summary;

  DownloadSyncState copyWith({
    int? floor,
    Map<String, DownloadListRow>? rows,
    Map<String, String>? departed,
    List<Map<String, Object?>>? bulks,
    DownloadRowsSummary? summary,
  }) {
    return DownloadSyncState(
      floor: floor ?? this.floor,
      rows: rows ?? this.rows,
      departed: departed ?? this.departed,
      bulks: bulks ?? this.bulks,
      summary: summary ?? this.summary,
    );
  }
}

final NotifierProvider<DownloadSyncStore, DownloadSyncState>
downloadSyncStoreProvider =
    NotifierProvider<DownloadSyncStore, DownloadSyncState>(
      DownloadSyncStore.new,
    );

class DownloadSyncStore extends Notifier<DownloadSyncState> {
  StreamSubscription<RealtimeEvent>? _eventsSubscription;

  @override
  DownloadSyncState build() {
    // Lo primero: lo que se registre tras un `return` temprano no se desharía.
    ref.onDispose(() {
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
        applySnapshot(
          version: event.version,
          rows: _rows(event.rows),
          bulks: event.bulks,
          summary: DownloadRowsSummary.fromJson(event.summary),
        );
      case DownloadsChangedEvent():
        applyChanged(
          version: event.version,
          upserts: _rows(event.upserts),
          removed: <RemovedDownloadRow>[
            for (final Map<String, Object?> item in event.removed)
              RemovedDownloadRow.fromJson(item),
          ],
          bulks: event.bulks,
          summary: DownloadRowsSummary.fromJson(event.summary),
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
        );
      case RealtimeHello():
      case ReauthorizeRequiredEvent():
      case StreamClosingEvent():
        break;
    }
  }

  List<DownloadListRow> _rows(
    List<Map<String, Object?>> raw,
  ) => <DownloadListRow>[
    for (final Map<String, Object?> item in raw) DownloadListRow.fromJson(item),
  ];

  /// Decide si el estado de descarga de [version] entra. Una versión ausente
  /// es "desconocida", más baja que cualquier conocida: solo entra mientras no
  /// haya suelo, y nunca lo sube.
  bool _admits(int? version) {
    final int? floor = state.floor;
    if (floor == null) {
      return true;
    }
    return version != null && version >= floor;
  }

  int? _raisedFloor(int? version) {
    final int? floor = state.floor;
    if (version == null) {
      return floor;
    }
    return floor == null || version > floor ? version : floor;
  }

  /// Foto completa (SSE o `GET /me/downloads`): sustituye todo si entra.
  /// [bulks] nulo conserva los lotes que ya hay: la foto REST no los trae y no
  /// debe vaciar los que puso el canal.
  void applySnapshot({
    required int? version,
    required List<DownloadListRow> rows,
    required DownloadRowsSummary summary,
    List<Map<String, Object?>>? bulks,
  }) {
    if (!_admits(version)) {
      return;
    }
    state = DownloadSyncState(
      floor: _raisedFloor(version),
      rows: <String, DownloadListRow>{
        for (final DownloadListRow row in rows) row.key: row,
      },
      bulks: bulks ?? state.bulks,
      summary: summary,
    );
  }

  /// Solo los contadores (`GET /me/downloads?view=summary`, la insignia), bajo
  /// el mismo suelo. No toca filas ni lotes: esa vista no los trae.
  void applySummary({
    required int? version,
    required DownloadRowsSummary summary,
  }) {
    if (!_admits(version)) {
      return;
    }
    state = state.copyWith(floor: _raisedFloor(version), summary: summary);
  }

  /// Delta del canal. `removed` se aplica antes que `upserts`.
  void applyChanged({
    required int? version,
    required List<DownloadListRow> upserts,
    required List<RemovedDownloadRow> removed,
    required List<Map<String, Object?>> bulks,
    required DownloadRowsSummary? summary,
  }) {
    if (!_admits(version)) {
      return;
    }
    final Map<String, DownloadListRow> rows = <String, DownloadListRow>{
      ...state.rows,
    };
    final Map<String, String> departed = <String, String>{...state.departed};
    for (final RemovedDownloadRow gone in removed) {
      rows.remove(gone.key);
      departed[gone.key] = gone.rowState;
    }
    for (final DownloadListRow row in upserts) {
      rows[row.key] = row;
      departed.remove(row.key);
    }
    state = DownloadSyncState(
      floor: _raisedFloor(version),
      rows: rows,
      departed: departed,
      bulks: _mergedBulks(state.bulks, bulks),
      summary: summary ?? state.summary,
    );
  }

  /// Respuesta de una acción (cancel, download...) bajo el mismo suelo: es
  /// lo que impide que una foto anterior deshaga su efecto.
  void applyActionResponse({
    required int? version,
    List<DownloadListRow> upserts = const <DownloadListRow>[],
    List<RemovedDownloadRow> removed = const <RemovedDownloadRow>[],
  }) {
    applyChanged(
      version: version,
      upserts: upserts,
      removed: removed,
      bulks: const <Map<String, Object?>>[],
      summary: null,
    );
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
          ),
        },
      );
      return;
    }
  }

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
