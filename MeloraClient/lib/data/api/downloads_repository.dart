/// Repositorio de descargas reales (M13): `POST /me/downloads` y las otras
/// dos rutas del mismo contrato.
///
/// Mismo patrón que `matching_repository.dart`: reutiliza el `Dio` de sesión,
/// así que `SessionInterceptor` adjunta el `Bearer` y refresca el token sin
/// nada adicional aquí. Esta capa solo traduce HTTP y errores; ninguna regla
/// de negocio vive aquí.
///
/// A diferencia de `matching_repository.dart`, el contrato de descargas no
/// documenta un campo `code` en el cuerpo de error para la mayoría de casos:
/// los errores se distinguen por el estado HTTP, igual que ya hace
/// `_translate` con el `403`. La excepción es el `404`: el servidor ahora
/// manda dos códigos distintos bajo ese mismo estado (`api.route_not_found`
/// frente a `not_found`), así que ahí sí hace falta mirar el cuerpo.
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

  /// `404` con `code: "not_found"` (o sin `code`, servidor anterior a este
  /// cambio): la pista no existe.
  notFound,

  /// `404` con `code: "api.route_not_found"`: la ruta no existe en este
  /// servidor. No es un dato ausente, es un despliegue desactualizado o
  /// incompleto (el hallazgo del owner: una imagen anterior a que la ruta
  /// existiera le hizo buscar el problema en la pista durante un buen rato).
  serverRouteMissing,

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

/// El "Try again" explícito sobre una descarga propia fallida: el mismo
/// `POST /me/downloads` con `on_failed: retry`. Interfaz aparte de
/// [DownloadsRepository] para no obligar a cada doble de prueba de ese
/// contrato a conocer una política que solo usa la pantalla de Descargas.
abstract class DownloadRetryRepository {
  Future<RequestDownloadResult> retryFailedDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  });
}

/// `GET /me/downloads?view=rows`: el conjunto completo de M14 (lotes, picks,
/// fallos, filas externas, ids anulables). La vista por defecto de
/// [DownloadsRepository.listDownloads] sigue siendo solo jobs vivos, que es lo
/// que entienden los clientes ya instalados.
abstract class DownloadRowsRepository {
  Future<DownloadListResult> listDownloadRows({required String baseUrl});

  /// `GET /me/downloads?view=summary`: solo los contadores, para las
  /// insignias. Una lista de 10k filas no debe viajar en cada sondeo.
  Future<DownloadSummaryResult> listDownloadSummary({required String baseUrl});
}

sealed class DownloadSummaryResult {
  const DownloadSummaryResult();
}

class DownloadSummarySuccess extends DownloadSummaryResult {
  const DownloadSummarySuccess(this.summary, {this.version});

  final DownloadRowsSummary summary;

  /// `version` de la raíz (M19); `null` si el servidor no la manda.
  final int? version;
}

class DownloadSummaryFailure extends DownloadSummaryResult {
  const DownloadSummaryFailure(this.code);

  final DownloadsErrorCode code;
}

/// Valores de `view` de `GET /me/downloads`.
const String downloadRowsView = 'rows';
const String downloadSummaryView = 'summary';

class DioDownloadsRepository
    implements
        DownloadsRepository,
        DownloadRetryRepository,
        DownloadRowsRepository {
  const DioDownloadsRepository(this._dio);

  final Dio _dio;

  @override
  Future<DownloadListResult> listDownloadRows({required String baseUrl}) =>
      _getList(baseUrl, <String, dynamic>{'view': downloadRowsView});

  @override
  Future<DownloadSummaryResult> listDownloadSummary({
    required String baseUrl,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/downloads',
        queryParameters: <String, dynamic>{'view': downloadSummaryView},
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const DownloadSummaryFailure(DownloadsErrorCode.invalidResponse);
      }
      final Object? version = body['version'];
      return DownloadSummarySuccess(
        DownloadRowsSummary.fromJson(body),
        version: version is int ? version : null,
      );
    } on DioException catch (exception) {
      return DownloadSummaryFailure(_translate(exception));
    } catch (_) {
      return const DownloadSummaryFailure(DownloadsErrorCode.invalidResponse);
    }
  }

  @override
  Future<RequestDownloadResult> requestDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) => _postRequest(
    baseUrl: baseUrl,
    trackId: trackId,
    variantKey: variantKey,
    origin: origin,
  );

  @override
  Future<RequestDownloadResult> retryFailedDownload({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
  }) => _postRequest(
    baseUrl: baseUrl,
    trackId: trackId,
    variantKey: variantKey,
    origin: origin,
    onFailed: 'retry',
  );

  Future<RequestDownloadResult> _postRequest({
    required String baseUrl,
    required String trackId,
    required String variantKey,
    required String origin,
    String? onFailed,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/downloads',
        data: <String, dynamic>{
          'track_id': trackId,
          'variant_key': variantKey,
          'origin': origin,
          'on_failed': ?onFailed,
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
        '${_trim(baseUrl)}/api/v1/me/downloads/${Uri.encodeComponent(jobId)}/cancel',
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
  Future<DownloadListResult> listDownloads({required String baseUrl}) =>
      _getList(baseUrl, null);

  Future<DownloadListResult> _getList(
    String baseUrl,
    Map<String, dynamic>? query,
  ) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/downloads',
        queryParameters: query,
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
      404 => _translateNotFound(response),
      409 => DownloadsErrorCode.identityUnconfirmed,
      422 => DownloadsErrorCode.argumentsInconsistent,
      429 => DownloadsErrorCode.quotaExceeded,
      _ => DownloadsErrorCode.network,
    };
  }

  /// Un `404` de este contrato puede significar dos cosas distintas desde
  /// que el servidor distingue `api.route_not_found` de `not_found` en el
  /// `code` del cuerpo `problem+json`. Si el cuerpo no trae `code` -- un
  /// servidor anterior a ese cambio --, se asume `notFound`: es el único
  /// significado que ese servidor conocía para un `404` aquí.
  DownloadsErrorCode _translateNotFound(Response<dynamic> response) {
    final Map<String, dynamic>? body = _asJsonMap(response.data);
    final Object? code = body?['code'];
    if (code == 'api.route_not_found') {
      return DownloadsErrorCode.serverRouteMissing;
    }
    return DownloadsErrorCode.notFound;
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

Map<String, dynamic>? _asJsonMap(Object? data) =>
    data is Map<String, dynamic> ? data : null;

final Provider<DownloadRowsRepository> downloadRowsRepositoryProvider =
    Provider<DownloadRowsRepository>((Ref ref) {
      return DioDownloadsRepository(ref.watch(sessionDioProvider));
    });

final Provider<DownloadRetryRepository> downloadRetryRepositoryProvider =
    Provider<DownloadRetryRepository>((Ref ref) {
      return DioDownloadsRepository(ref.watch(sessionDioProvider));
    });

final Provider<DownloadsRepository> downloadsRepositoryProvider =
    Provider<DownloadsRepository>((Ref ref) {
      return DioDownloadsRepository(ref.watch(sessionDioProvider));
    });
