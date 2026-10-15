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
}

const ExternalDownloadResult acceptedExternalDownload = ExternalDownloadSuccess(
  RequestDownloadResponse(
    result: DownloadResult.accepted,
    download: DownloadInfoResponse(
      jobId: 'job-1',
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
