// Doble de `ExternalDownloadRepository` (M7 C6): anota los `video_id` que
// recibe y responde lo que la prueba le diga, opcionalmente esperando a que
// la prueba suelte [gate] para poder tener una petición en vuelo.

import 'dart:async';

import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';

class FakeExternalDownloadRepository implements ExternalDownloadRepository {
  FakeExternalDownloadRepository(
    this.result, {
    this.gate,
    Set<String> failedBefore = const <String>{},
  }) : failedBefore = <String>{...failedBefore};

  ExternalDownloadResult result;
  final Completer<void>? gate;
  final List<String> videoIds = <String>[];

  /// El `retryFailed` con el que llegó cada petición, en el orden de
  /// [videoIds].
  final List<bool> retryFlags = <bool>[];

  /// `video_id` con un `failed` previo del usuario. Los que estén aquí se
  /// comportan como el servidor real (`search-result`, commit a9a5fed): sin
  /// `on_failed: retry` contestan `previous_failure_skipped` con
  /// `download.state = failed` y no crean job; con él, `accepted` y el fallo
  /// previo se consume. Vacío (por defecto), el doble contesta [result] a todo.
  final Set<String> failedBefore;

  @override
  Future<ExternalDownloadResult> requestDownload({
    required String baseUrl,
    required String videoId,
    bool retryFailed = false,
  }) async {
    videoIds.add(videoId);
    retryFlags.add(retryFailed);
    await gate?.future;
    if (failedBefore.contains(videoId)) {
      if (!retryFailed) {
        return previousFailureSkippedExternalDownload;
      }
      failedBefore.remove(videoId);
      return acceptedExternalDownload;
    }
    return result;
  }

  /// Respuestas de `fetchDownload`, en orden; la última se repite. Si
  /// [pollGate] existe, cada lectura espera a que la prueba lo suelte.
  List<ExternalDownloadPollResult> pollResults =
      const <ExternalDownloadPollResult>[];
  Completer<void>? pollGate;
  final List<String> polledJobIds = <String>[];

  @override
  Future<ExternalDownloadPollResult> fetchDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    final int index = polledJobIds.length;
    polledJobIds.add(jobId);
    await pollGate?.future;
    return pollResults[index < pollResults.length
        ? index
        : pollResults.length - 1];
  }
}

ExternalDownloadPollResult jobInState(String state) =>
    ExternalDownloadPollSuccess(
      DownloadInfoResponse(
        jobId: '123e4567-e89b-12d3-a456-426614174000',
        trackId: 'track-1',
        state: state,
        bytesDone: null,
        bytesTotal: null,
        percent: null,
        speedBps: null,
        etaS: null,
      ),
    );

const ExternalDownloadResult acceptedExternalDownload = ExternalDownloadSuccess(
  RequestDownloadResponse(
    result: DownloadResult.accepted,
    download: DownloadInfoResponse(
      jobId: '123e4567-e89b-12d3-a456-426614174000',
      trackId: 'track-1',
      state: 'queued',
      bytesDone: null,
      bytesTotal: null,
      percent: null,
      speedBps: null,
      etaS: null,
    ),
  ),
);

const ExternalDownloadResult previousFailureSkippedExternalDownload =
    ExternalDownloadSuccess(
      RequestDownloadResponse(
        result: DownloadResult.previousFailureSkipped,
        download: DownloadInfoResponse(
          jobId: '123e4567-e89b-12d3-a456-426614174000',
          trackId: 'track-1',
          state: 'failed',
          bytesDone: null,
          bytesTotal: null,
          percent: null,
          speedBps: null,
          etaS: null,
        ),
      ),
    );
