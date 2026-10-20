// Dobles compartidos por las pruebas del Download dentro de una playlist
// (controlador y pantalla): un servidor con una pista repetida y un
// planificador de sondeo manual.

import 'dart:async';

import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/playlists_repository.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/domain/track_list.dart';

import 'fake_playlists_repository.dart';
import 'playlist_rows.dart';

/// Servidor con una playlist de tres ítems, dos de ellos la misma pista (t1).
/// La disponibilidad de cada pista es mutable: es lo que el sondeo debe ver
/// cambiar.
class PlaylistWithDuplicateServer extends FakePlaylistsRepository {
  final Map<String, Availability> availabilityOf = <String, Availability>{
    't1': Availability.notAvailable,
    't2': Availability.notAvailable,
  };
  final List<(String, String)> items = <(String, String)>[
    ('i1', 't1'),
    ('i2', 't2'),
    ('i3', 't1'),
  ];
  int detailReads = 0;

  /// Lo que el servidor anuncia en `available_actions` de cada fila.
  List<TrackAction> rowActions = const <TrackAction>[];
  bool rowsAreLiked = false;

  /// El siguiente GET toma su foto al enviarse y responde cuando se completa.
  Completer<void>? holdGet;
  PlaylistsErrorCode? failNextGet;

  @override
  Future<PlaylistsResult<PlaylistDetail>> get({
    required String baseUrl,
    required String playlistId,
  }) async {
    detailReads++;
    final PlaylistsSuccess<PlaylistDetail> snapshot =
        PlaylistsSuccess<PlaylistDetail>(
          PlaylistDetail(
            summary: PlaylistSummary(
              id: playlistId,
              name: 'Gym',
              description: null,
              trackCount: items.length,
              createdAt: DateTime.utc(2026, 10, 1),
              updatedAt: DateTime.utc(2026, 10, 2),
              revision: 3,
            ),
            totalDurationMs: 0,
            items: <PlaylistEntry>[
              for (final (String itemId, String trackId) in items)
                buildPlaylistEntry(
                  itemId,
                  trackId,
                  availability: availabilityOf[trackId]!,
                  availableActions: rowActions,
                  isLiked: rowsAreLiked,
                ),
            ],
          ),
          revision: 3,
        );
    final Completer<void>? held = holdGet;
    if (held != null) {
      holdGet = null;
      await held.future;
    }
    final PlaylistsErrorCode? failure = failNextGet;
    if (failure != null) {
      failNextGet = null;
      return PlaylistsFailure<PlaylistDetail>(failure);
    }
    return snapshot;
  }
}

/// Planificador manual: guarda lo programado para que la prueba lo dispare.
class ManualPollScheduler {
  final List<({Duration delay, void Function() fire})> scheduled =
      <({Duration delay, void Function() fire})>[];

  void call(Duration delay, void Function() onElapsed) =>
      scheduled.add((delay: delay, fire: onElapsed));

  /// Dispara el último tick programado. No espera al GET que provoque: bajo
  /// `testWidgets` `pumpEventQueue` se cuelga (reloj falso), así que cada
  /// prueba deja correr la cola como le corresponda.
  void fireLast() => scheduled.last.fire();

  /// Dispara todos, también los de generación vieja: ninguno debe hacer red.
  void fireAll() {
    for (final ({Duration delay, void Function() fire}) tick
        in List<({Duration delay, void Function() fire})>.of(scheduled)) {
      tick.fire();
    }
  }
}

/// Una `queued` que no corresponde a un job vivo del usuario (p. ej. un
/// intento omitido por un fallo anterior): no justifica el sondeo de 2 s.
const RequestDownloadResponse queuedWithoutJobResponse = RequestDownloadResponse(
  result: DownloadResult.previousFailureSkipped,
  download: DownloadInfoResponse(
    jobId: 'job-0',
    trackId: 't1',
    state: 'queued',
    bytesDone: null,
    bytesTotal: null,
    percent: null,
    speedBps: null,
    etaS: null,
  ),
);

const RequestDownloadResponse queuedDownloadResponse = RequestDownloadResponse(
  result: DownloadResult.created,
  download: DownloadInfoResponse(
    jobId: 'job-1',
    trackId: 't1',
    state: 'queued',
    bytesDone: null,
    bytesTotal: null,
    percent: null,
    speedBps: null,
    etaS: null,
  ),
);
