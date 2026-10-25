/// Repositorio de la cola de descargas (M15, ADR-0028 §6): rotar un item de
/// lote, rotar un job propio, pausar y reanudar.
///
/// Mismo patrón que `downloads_repository.dart`: reutiliza el `Dio` de sesión y
/// solo traduce HTTP a resultados tipados. Los `409` se distinguen por el
/// `code` del cuerpo `problem+json` (`conflict.not_queued`,
/// `conflict.not_in_bulk`); un `409` con otro código, o sin él, es
/// [DownloadQueueErrorCode.invalidResponse] porque no tiene un significado que
/// este cliente conozca.
///
/// Los éxitos exponen `version` y `revision`: quien llama los adopta como suelo
/// del `DownloadSyncStore` (M19, regla 1). Aquí no se toca ningún almacén.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

enum DownloadQueueErrorCode {
  /// `404`: el lote o el job no es del usuario, o el item no es del lote.
  notFound,

  /// `409 conflict.not_queued`: la fila ya no está en cola. Quien llama no
  /// avisa: el canal corrige la fila.
  notQueued,

  /// `409 conflict.not_in_bulk`: la solicitud es suelta y no tiene lote.
  notInBulk,

  /// `429`: limitador compartido de los cuatro endpoints.
  rateLimited,

  /// Sin respuesta, o un estado que el contrato no prevé.
  network,

  /// La respuesta llegó pero el cuerpo no encaja con el contrato.
  invalidResponse,
}

/// `200` de los dos `rotate`: `{"revision": int, "version": int}`.
class RotateResponse {
  const RotateResponse({required this.revision, required this.version});

  final int revision;
  final int version;
}

/// `200` de `pause` y `resume`: `{"paused_by_you": bool, "version": int}`.
class PauseStateResponse {
  const PauseStateResponse({required this.pausedByYou, required this.version});

  final bool pausedByYou;
  final int version;
}

sealed class RotateResult {
  const RotateResult();
}

class RotateSuccess extends RotateResult {
  const RotateSuccess(this.response);

  final RotateResponse response;
}

class RotateFailure extends RotateResult {
  const RotateFailure(this.code);

  final DownloadQueueErrorCode code;
}

sealed class PauseResult {
  const PauseResult();
}

class PauseSuccess extends PauseResult {
  const PauseSuccess(this.response);

  final PauseStateResponse response;
}

class PauseFailure extends PauseResult {
  const PauseFailure(this.code);

  final DownloadQueueErrorCode code;
}

abstract class DownloadQueueRepository {
  /// `POST /me/bulk-downloads/{bulk_id}/rotate` con `{"track_id": ...}` o, para
  /// una pista del proveedor aun sin identificar, `{"external_video_id": ...}`
  /// (D-243): exactamente uno de los dos.
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  });

  /// `POST /me/downloads/{job_id}/rotate`, sin cuerpo.
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  });

  /// `POST /me/downloads/pause`.
  Future<PauseResult> pauseDownloads({required String baseUrl});

  /// `POST /me/downloads/resume`.
  Future<PauseResult> resumeDownloads({required String baseUrl});
}

class DioDownloadQueueRepository implements DownloadQueueRepository {
  const DioDownloadQueueRepository(this._dio);

  final Dio _dio;

  @override
  Future<RotateResult> rotateBulkItem({
    required String baseUrl,
    required String bulkId,
    String? trackId,
    String? externalVideoId,
  }) {
    assert(
      (trackId == null) != (externalVideoId == null),
      'exactamente uno de track_id y external_video_id',
    );
    return _rotate(
      '${_trim(baseUrl)}/api/v1/me/bulk-downloads/${Uri.encodeComponent(bulkId)}/rotate',
      <String, dynamic>{
        'track_id': ?trackId,
        'external_video_id': ?externalVideoId,
      },
    );
  }

  @override
  Future<RotateResult> rotateJob({
    required String baseUrl,
    required String jobId,
  }) => _rotate(
    '${_trim(baseUrl)}/api/v1/me/downloads/${Uri.encodeComponent(jobId)}/rotate',
    null,
  );

  @override
  Future<PauseResult> pauseDownloads({required String baseUrl}) =>
      _pauseOrResume('${_trim(baseUrl)}/api/v1/me/downloads/pause');

  @override
  Future<PauseResult> resumeDownloads({required String baseUrl}) =>
      _pauseOrResume('${_trim(baseUrl)}/api/v1/me/downloads/resume');

  Future<RotateResult> _rotate(String url, Map<String, dynamic>? body) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        url,
        data: body,
      );
      final Object? data = response.data;
      final Object? revision = data is Map<String, dynamic>
          ? data['revision']
          : null;
      final Object? version = data is Map<String, dynamic>
          ? data['version']
          : null;
      if (revision is! int || version is! int) {
        return const RotateFailure(DownloadQueueErrorCode.invalidResponse);
      }
      return RotateSuccess(
        RotateResponse(revision: revision, version: version),
      );
    } on DioException catch (exception) {
      return RotateFailure(_translate(exception));
    }
  }

  Future<PauseResult> _pauseOrResume(String url) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(url);
      final Object? data = response.data;
      final Object? paused = data is Map<String, dynamic>
          ? data['paused_by_you']
          : null;
      final Object? version = data is Map<String, dynamic>
          ? data['version']
          : null;
      if (paused is! bool || version is! int) {
        return const PauseFailure(DownloadQueueErrorCode.invalidResponse);
      }
      return PauseSuccess(
        PauseStateResponse(pausedByYou: paused, version: version),
      );
    } on DioException catch (exception) {
      return PauseFailure(_translate(exception));
    }
  }

  DownloadQueueErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return DownloadQueueErrorCode.network;
    }
    final Object? data = response.data;
    final Object? code = data is Map<String, dynamic> ? data['code'] : null;
    return switch (response.statusCode) {
      404 => DownloadQueueErrorCode.notFound,
      409 when code == 'conflict.not_queued' =>
        DownloadQueueErrorCode.notQueued,
      409 when code == 'conflict.not_in_bulk' =>
        DownloadQueueErrorCode.notInBulk,
      409 => DownloadQueueErrorCode.invalidResponse,
      429 => DownloadQueueErrorCode.rateLimited,
      _ => DownloadQueueErrorCode.network,
    };
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

final Provider<DownloadQueueRepository> downloadQueueRepositoryProvider =
    Provider<DownloadQueueRepository>((Ref ref) {
      return DioDownloadQueueRepository(ref.watch(sessionDioProvider));
    });
