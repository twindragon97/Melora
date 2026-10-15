/// Repositorio de "Needs your pick" (M12): las tres rutas de
/// `interfaces/http/routes/matching.py`.
///
/// Mismo patrón que `catalog_repository.dart`: reutiliza el `Dio` de sesión, así
/// que `SessionInterceptor` adjunta el `Bearer` y refresca el token sin nada
/// adicional aquí. Esta capa solo traduce HTTP y `problem+json`; ninguna regla
/// de negocio vive aquí.
///
/// Las tres rutas exigen el permiso `downloads.request`, que es retirable por
/// usuario (ADR-0006 §1). Por eso [MatchingErrorCode.forbidden] existe como
/// código propio: "no puedes pedir descargas" es un estado real de la cuenta,
/// no un fallo de red, y la pantalla tiene que poder decirlo.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'matching_responses.dart';

enum MatchingErrorCode {
  /// `404 not_found`: la pista o el expediente no existen **o no son tuyos**.
  /// El servidor no distingue las dos cosas a propósito (ADR-0011 §2), y este
  /// cliente tampoco debe intentar deducirlo.
  notFound,

  /// `403`: la cuenta no tiene `downloads.request`.
  forbidden,

  /// `409 not_pending`: alguien ya eligió. Otro dispositivo, u otra pestaña.
  notPending,

  /// `409 version_taken_by_other_track`: esa versión ya es de otra pista del
  /// servidor (ADR-0020 §4.1.6). El cuerpo trae el estado real del expediente.
  versionTakenByOtherTrack,

  /// `422 candidate_not_offered`: ese vídeo no es uno de los candidatos.
  candidateNotOffered,

  /// `503 unavailable`.
  unavailable,

  /// Sin respuesta, o un error sin `problem+json` interpretable.
  network,

  /// `200`, pero el cuerpo no encaja con el contrato.
  invalidResponse,
}

sealed class ResolutionRequestResult {
  const ResolutionRequestResult();
}

class ResolutionRequestSuccess extends ResolutionRequestResult {
  const ResolutionRequestSuccess(this.response);

  final ResolutionRequestResponse response;
}

class ResolutionRequestFailure extends ResolutionRequestResult {
  const ResolutionRequestFailure(this.code);

  final MatchingErrorCode code;
}

sealed class ResolutionReadResult {
  const ResolutionReadResult();
}

class ResolutionReadSuccess extends ResolutionReadResult {
  const ResolutionReadSuccess(this.response);

  final ResolutionResponse response;
}

class ResolutionReadFailure extends ResolutionReadResult {
  const ResolutionReadFailure(this.code);

  final MatchingErrorCode code;
}

sealed class ChoiceResult {
  const ChoiceResult();
}

class ChoiceSuccess extends ChoiceResult {
  const ChoiceSuccess(this.response);

  final ChoiceResponse response;
}

class ChoiceFailure extends ChoiceResult {
  const ChoiceFailure(this.code, {this.state});

  final MatchingErrorCode code;

  /// Estado real del expediente, si el error lo trae (`needs_choice` o
  /// `expired` en `version_taken_by_other_track`).
  final String? state;
}

abstract class MatchingRepository {
  /// `POST /api/v1/tracks/{track_id}/resolution`.
  ///
  /// Puede tardar: el servidor consulta YouTube Music dentro de la petición
  /// (`matching/service.py`), entre dos y seis llamadas. Quien llame tiene que
  /// enseñar que está trabajando.
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  });

  /// `GET /api/v1/resolutions/{id}`.
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  });

  /// `POST /api/v1/resolutions/{id}/choice`.
  ///
  /// [videoId] en `null` es "ninguna de éstas" (§13.3 punto 4): no afirma
  /// ninguna identidad.
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  });
}

class DioMatchingRepository implements MatchingRepository {
  const DioMatchingRepository(this._dio);

  final Dio _dio;

  @override
  Future<ResolutionRequestResult> requestResolution({
    required String baseUrl,
    required String trackId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/tracks/$trackId/resolution',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const ResolutionRequestFailure(
          MatchingErrorCode.invalidResponse,
        );
      }
      return ResolutionRequestSuccess(ResolutionRequestResponse.fromJson(body));
    } on DioException catch (exception) {
      return ResolutionRequestFailure(_translate(exception));
    } catch (_) {
      return const ResolutionRequestFailure(MatchingErrorCode.invalidResponse);
    }
  }

  @override
  Future<ResolutionReadResult> readResolution({
    required String baseUrl,
    required String resolutionId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/resolutions/$resolutionId',
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const ResolutionReadFailure(MatchingErrorCode.invalidResponse);
      }
      return ResolutionReadSuccess(ResolutionResponse.fromJson(body));
    } on DioException catch (exception) {
      return ResolutionReadFailure(_translate(exception));
    } catch (_) {
      return const ResolutionReadFailure(MatchingErrorCode.invalidResponse);
    }
  }

  @override
  Future<ChoiceResult> choose({
    required String baseUrl,
    required String resolutionId,
    required String? videoId,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/resolutions/$resolutionId/choice',
        // `{"video_id": null}` y `{}` significan lo mismo para el servidor, y
        // se manda la clave explícita para que el cuerpo diga lo que quiere
        // decir en los registros de red.
        data: <String, dynamic>{'video_id': videoId},
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        return const ChoiceFailure(MatchingErrorCode.invalidResponse);
      }
      return ChoiceSuccess(ChoiceResponse.fromJson(body));
    } on DioException catch (exception) {
      final Object? serverState = _asJsonMap(
        exception.response?.data,
      )?['state'];
      return ChoiceFailure(
        _translate(exception),
        state: serverState is String ? serverState : null,
      );
    } catch (_) {
      return const ChoiceFailure(MatchingErrorCode.invalidResponse);
    }
  }

  MatchingErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return MatchingErrorCode.network;
    }
    // El `403` de la guarda de permisos no siempre trae un `code` que este
    // cliente conozca, así que se mira también el estado: perder "no tienes
    // permiso" dentro del cubo de red haría que la pantalla ofreciera
    // reintentar algo que nunca va a funcionar.
    if (response.statusCode == 403) {
      return MatchingErrorCode.forbidden;
    }
    final Map<String, dynamic>? body = _asJsonMap(response.data);
    final Object? code = body?['code'];
    if (code is! String) {
      return MatchingErrorCode.network;
    }
    switch (code) {
      case 'not_found':
        return MatchingErrorCode.notFound;
      case 'not_pending':
        return MatchingErrorCode.notPending;
      case 'version_taken_by_other_track':
        return MatchingErrorCode.versionTakenByOtherTrack;
      case 'candidate_not_offered':
        return MatchingErrorCode.candidateNotOffered;
      case 'unavailable':
        return MatchingErrorCode.unavailable;
      default:
        // Cualquier código que este cliente no reconozca todavía: fallo
        // genérico, nunca un cubo inventado (ADR-0011 §5).
        return MatchingErrorCode.network;
    }
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

Map<String, dynamic>? _asJsonMap(Object? data) =>
    data is Map<String, dynamic> ? data : null;

final Provider<MatchingRepository> matchingRepositoryProvider =
    Provider<MatchingRepository>((Ref ref) {
      return DioMatchingRepository(ref.watch(sessionDioProvider));
    });
