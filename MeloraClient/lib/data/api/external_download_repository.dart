/// Repositorio del Download de un resultado externo (M7 C6):
/// `POST /api/v1/me/downloads/search-result` con `{"video_id"}`.
///
/// Contrato: `docs/specifications/m7-search.md` §3.1.4. El éxito tiene el
/// mismo cuerpo que `POST /me/downloads`. Los errores se distinguen por el
/// `code` estable del cuerpo y **no** por el estado HTTP: tres de ellos
/// comparten 429 y tres comparten 422, y cada uno se explica distinto.
///
/// Va aparte de `downloads_repository.dart` porque ese contrato parte del
/// `track_id` de una pista del catálogo y este de un `video_id` que el
/// servidor aún no conoce (hallazgo B5): mezclarlos invita a enrutar la fila
/// externa por la acción de pista.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'downloads_responses.dart';

enum ExternalDownloadErrorCode {
  /// `403`: la cuenta no tiene `downloads.request`. El contrato no fija un
  /// `code` para este caso, así que se reconoce por el estado.
  forbidden,

  /// `422 validation_error`.
  validationError,

  /// `429 rate_limited`.
  rateLimited,

  /// `409 search_result_click_in_flight`.
  clickInFlight,

  /// `429 search_result_daily_cap_reached`.
  dailyCapReached,

  /// `429 too_many_active_requests`.
  tooManyActiveRequests,

  /// `422 video_not_official`.
  videoNotOfficial,

  /// `422 video_not_audio`: el resultado pulsado es un videoclip.
  videoNotAudio,

  /// `422 video_duration_missing`.
  videoDurationMissing,

  /// `422 video_details_incomplete`.
  videoDetailsIncomplete,

  /// `503 provider_unavailable`: el proveedor, no el servidor de Melora.
  providerUnavailable,

  /// `503 unavailable`: la base de datos del servidor.
  unavailable,

  /// `404 api.route_not_found`: servidor sin la ruta.
  serverRouteMissing,

  /// Sin respuesta.
  network,

  /// El servidor respondió pero con un código que este cliente no conoce, o
  /// con un cuerpo que no encaja con el contrato.
  invalidResponse,
}

sealed class ExternalDownloadResult {
  const ExternalDownloadResult();
}

class ExternalDownloadSuccess extends ExternalDownloadResult {
  const ExternalDownloadSuccess(this.response);

  final RequestDownloadResponse response;
}

class ExternalDownloadFailure extends ExternalDownloadResult {
  const ExternalDownloadFailure(this.code);

  final ExternalDownloadErrorCode code;
}

/// Resultado de leer un job propio (`GET /me/downloads/{job_id}`).
sealed class ExternalDownloadPollResult {
  const ExternalDownloadPollResult();
}

class ExternalDownloadPollSuccess extends ExternalDownloadPollResult {
  const ExternalDownloadPollSuccess(this.download);

  final DownloadInfoResponse download;
}

/// `404` (el job no es de este usuario o ya no existe), `401` o `403` (sesión
/// caducada, permiso retirado). No tiene sentido
/// volver a preguntar.
class ExternalDownloadPollGone extends ExternalDownloadPollResult {
  const ExternalDownloadPollGone();
}

/// Cualquier otro fallo (red, `503`, cuerpo ilegible): se reintenta en el
/// siguiente pulso.
class ExternalDownloadPollRetry extends ExternalDownloadPollResult {
  const ExternalDownloadPollRetry();
}

abstract class ExternalDownloadRepository {
  Future<ExternalDownloadResult> requestDownload({
    required String baseUrl,
    required String videoId,
    bool retryFailed = false,
  });

  /// `GET /me/downloads/{job_id}`: también devuelve los jobs terminales.
  Future<ExternalDownloadPollResult> fetchDownload({
    required String baseUrl,
    required String jobId,
  });
}

const Map<String, ExternalDownloadErrorCode>
_errorCodeByWire = <String, ExternalDownloadErrorCode>{
  'validation_error': ExternalDownloadErrorCode.validationError,
  'rate_limited': ExternalDownloadErrorCode.rateLimited,
  'search_result_click_in_flight': ExternalDownloadErrorCode.clickInFlight,
  'search_result_daily_cap_reached': ExternalDownloadErrorCode.dailyCapReached,
  'too_many_active_requests': ExternalDownloadErrorCode.tooManyActiveRequests,
  'video_not_official': ExternalDownloadErrorCode.videoNotOfficial,
  'video_not_audio': ExternalDownloadErrorCode.videoNotAudio,
  'video_duration_missing': ExternalDownloadErrorCode.videoDurationMissing,
  'video_details_incomplete': ExternalDownloadErrorCode.videoDetailsIncomplete,
  'provider_unavailable': ExternalDownloadErrorCode.providerUnavailable,
  'unavailable': ExternalDownloadErrorCode.unavailable,
  'api.route_not_found': ExternalDownloadErrorCode.serverRouteMissing,
};

class DioExternalDownloadRepository implements ExternalDownloadRepository {
  const DioExternalDownloadRepository(this._dio);

  final Dio _dio;

  @override
  Future<ExternalDownloadResult> requestDownload({
    required String baseUrl,
    required String videoId,
    bool retryFailed = false,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/downloads/search-result',
        data: <String, dynamic>{
          'video_id': videoId,
          // Sin el campo el servidor usa `skip`; sólo el Try again explícito
          // pide reencolar un fallo previo (ADR-0020 §6).
          if (retryFailed) 'on_failed': 'retry',
        },
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const ExternalDownloadFailure(
          ExternalDownloadErrorCode.invalidResponse,
        );
      }
      return ExternalDownloadSuccess(RequestDownloadResponse.fromJson(body));
    } on DioException catch (exception) {
      return ExternalDownloadFailure(_translate(exception));
    } catch (_) {
      return const ExternalDownloadFailure(
        ExternalDownloadErrorCode.invalidResponse,
      );
    }
  }

  @override
  Future<ExternalDownloadPollResult> fetchDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/downloads/$jobId',
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const ExternalDownloadPollRetry();
      }
      return ExternalDownloadPollSuccess(DownloadInfoResponse.fromJson(body));
    } on DioException catch (exception) {
      final int? status = exception.response?.statusCode;
      return status == 404 || status == 401 || status == 403
          ? const ExternalDownloadPollGone()
          : const ExternalDownloadPollRetry();
    } catch (_) {
      return const ExternalDownloadPollRetry();
    }
  }

  ExternalDownloadErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return ExternalDownloadErrorCode.network;
    }
    final Object? body = response.data;
    final Object? code = body is Map<String, dynamic> ? body['code'] : null;
    final ExternalDownloadErrorCode? byCode = code is String
        ? _errorCodeByWire[code]
        : null;
    if (byCode != null) {
      return byCode;
    }
    if (response.statusCode == 403) {
      return ExternalDownloadErrorCode.forbidden;
    }
    return ExternalDownloadErrorCode.invalidResponse;
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

final Provider<ExternalDownloadRepository> externalDownloadRepositoryProvider =
    Provider<ExternalDownloadRepository>((Ref ref) {
      return DioExternalDownloadRepository(ref.watch(sessionDioProvider));
    });
