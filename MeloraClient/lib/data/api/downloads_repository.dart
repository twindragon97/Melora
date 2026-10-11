/// Repositorio de descargas reales (M13): `POST /me/downloads` y las otras
/// dos rutas del mismo contrato.
///
/// Mismo patrón que `matching_repository.dart`: reutiliza el `Dio` de sesión,
/// así que `SessionInterceptor` adjunta el `Bearer` y refresca el token sin
/// nada adicional aquí. Esta capa solo traduce HTTP y errores; ninguna regla
/// de negocio vive aquí.
///
/// A diferencia de `matching_repository.dart`, el contrato de descargas no
/// documenta un campo `code` en el cuerpo de error: los cinco errores se
/// distinguen solo por el estado HTTP, así que [DownloadsErrorCode] se deriva
/// de él directamente, igual que ya hace `_translate` con el `403` ahí.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'downloads_responses.dart';

/// El `origin` de una solicitud creada desde el botón Download de una pista.
/// Única variante que M13 cablea; un bulk (M14) mandará otro valor.
const String explicitDownloadOrigin = 'explicit_download';

enum DownloadsErrorCode {
  /// `403`: la cuenta no tiene `downloads.request`.
  forbidden,

  /// `404`: la pista no existe.
  notFound,

  /// `409`: la identidad de la pista no está confirmada todavía.
  identityUnconfirmed,

  /// `422`: los argumentos no son coherentes entre sí.
  argumentsInconsistent,

  /// `429`: cuota de solicitudes activas agotada.
  quotaExceeded,

  /// Sin respuesta.
  network,

  /// La respuesta llegó pero el cuerpo no encaja con el contrato.
  invalidResponse,
}

sealed class RequestDownloadResult {
  const RequestDownloadResult();
}

class RequestDownloadSuccess extends RequestDownloadResult {
  const RequestDownloadSuccess(this.response);

  final RequestDownloadResponse response;
}

class RequestDownloadFailure extends RequestDownloadResult {
  const RequestDownloadFailure(this.code);

  final DownloadsErrorCode code;
}

sealed class CancelDownloadResult {
  const CancelDownloadResult();
}

class CancelDownloadSuccess extends CancelDownloadResult {
  const CancelDownloadSuccess(this.response);

  final CancelDownloadResponse response;
}

class CancelDownloadFailure extends CancelDownloadResult {
  const CancelDownloadFailure(this.code);

  final DownloadsErrorCode code;
}

sealed class DownloadListResult {
  const DownloadListResult();
}

class DownloadListSuccess extends DownloadListResult {
  const DownloadListSuccess(this.response);

  final DownloadListResponse response;
}

class DownloadListFailure extends DownloadListResult {
  const DownloadListFailure(this.code);

  final DownloadsErrorCode code;
}

abstract class DownloadsRepository {
  /// `POST /me/downloads`.
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  });

  /// `POST /me/downloads/{job_id}/cancel`. Siempre `200` (`D-83`): no hay un
  /// caso de "no encontrado" que traducir.
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  });

  /// `GET /me/downloads`: solo las solicitudes propias.
  Future<DownloadListResult> listDownloads({required String baseUrl});
}

class DioDownloadsRepository implements DownloadsRepository {
  const DioDownloadsRepository(this._dio);

  final Dio _dio;

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/me/downloads',
        data: <String, dynamic>{
          'track_id': trackId,
          'variant_key': variantKey,
          'origin': origin,
        },
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const RequestDownloadFailure(DownloadsErrorCode.invalidResponse);
      }
      return RequestDownloadSuccess(RequestDownloadResponse.fromJson(body));
    } on DioException catch (exception) {
      return RequestDownloadFailure(_translate(exception));
    } catch (_) {
      return const RequestDownloadFailure(DownloadsErrorCode.invalidResponse);
    }
  }

  @override
  Future<CancelDownloadResult> cancelDownload({
    required String baseUrl,
    required String jobId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/me/downloads/$jobId/cancel',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);
      }
      return CancelDownloadSuccess(CancelDownloadResponse.fromJson(body));
    } on DioException catch (exception) {
      return CancelDownloadFailure(_translate(exception));
    } catch (_) {
      return const CancelDownloadFailure(DownloadsErrorCode.invalidResponse);
    }
  }

  @override
  Future<DownloadListResult> listDownloads({required String baseUrl}) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/me/downloads',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const DownloadListFailure(DownloadsErrorCode.invalidResponse);
      }
      return DownloadListSuccess(DownloadListResponse.fromJson(body));
    } on DioException catch (exception) {
      return DownloadListFailure(_translate(exception));
    } catch (_) {
      return const DownloadListFailure(DownloadsErrorCode.invalidResponse);
    }
  }

  DownloadsErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return DownloadsErrorCode.network;
    }
    return switch (response.statusCode) {
      403 => DownloadsErrorCode.forbidden,
      404 => DownloadsErrorCode.notFound,
      409 => DownloadsErrorCode.identityUnconfirmed,
      422 => DownloadsErrorCode.argumentsInconsistent,
      429 => DownloadsErrorCode.quotaExceeded,
      _ => DownloadsErrorCode.network,
    };
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

Map<String, dynamic>? _asJsonMap(Object? data) =>
    data is Map<String, dynamic> ? data : null;

final Provider<DownloadsRepository> downloadsRepositoryProvider =
    Provider<DownloadsRepository>((Ref ref) {
      return DioDownloadsRepository(ref.watch(sessionDioProvider));
    });
