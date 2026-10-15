// Doble de `ExternalDownloadRepository` (M7 C6): anota los `video_id` que
// recibe y responde lo que la prueba le diga, opcionalmente esperando a que
// la prueba suelte [gate] para poder tener una petición en vuelo.

import 'dart:async';

import 'package:melora_client/data/api/downloads_responses.dart';
import 'package:melora_client/data/api/external_download_repository.dart';

class FakeExternalDownloadRepository implements ExternalDownloadRepository {
  FakeExternalDownloadRepository(this.result, {this.gate});

  final ExternalDownloadResult result;
  final Completer<void>? gate;
  final List<String> videoIds = <String>[];

  @override
  Future<ExternalDownloadResult> requestDownload({
    required String baseUrl,
    required String videoId,
  }) async {
    videoIds.add(videoId);
    await gate?.future;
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
