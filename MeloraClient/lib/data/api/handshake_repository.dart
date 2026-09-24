/// Repositorio del handshake (`GET /api/v1/server`,
/// `docs/specifications/m2-handshake.md` §2 y §3.1). Traduce HTTP a
/// [HandshakeResult]; no decide fases de conexión ni ninguna otra regla de
/// negocio (ADR-0016 punto 3), eso es de `SessionController`.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../../app/layout_resolver.dart';
import 'api_client.dart';
import 'api_error.dart';
import 'handshake_response.dart';
import 'handshake_result.dart';

abstract class HandshakeRepository {
  Future<HandshakeResult> fetchHandshake(String baseUrl);
}

class DioHandshakeRepository implements HandshakeRepository {
  const DioHandshakeRepository(this._dio);

  final Dio _dio;

  @override
  Future<HandshakeResult> fetchHandshake(String baseUrl) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        _handshakeUrl(baseUrl),
      );
      final Map<String, dynamic>? body = _asJsonMap(response.data);
      if (body == null) {
        // 200, pero la forma no es la de un handshake: hay algo ahí, pero no
        // es un servidor Melora reconocible (§3.2, fila 2).
        return const HandshakeResult.failure(
          ApiError(code: kApiErrorCodeInvalidResponse),
        );
      }
      return HandshakeResult.success(HandshakeResponse.fromJson(body));
    } on DioException catch (exception) {
      return HandshakeResult.failure(_translate(exception));
    }
  }

  String _handshakeUrl(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/server';
  }

  ApiError _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      // Sin respuesta: no resuelve, no conecta, TLS inválido, tiempo de
      // espera agotado (§3.2, penúltima fila).
      return const ApiError(code: kApiErrorCodeNetwork);
    }
    final ApiError? problem = _parseProblem(response);
    if (problem != null) {
      return problem;
    }
    // Respuesta de error sin `problem+json` interpretable (por ejemplo, un
    // 5xx genérico de un proxy delante del servidor): error de dominio con
    // el `status`, nunca un éxito silencioso (ADR-0016 punto 4).
    return ApiError(code: kApiErrorCodeNetwork, status: response.statusCode);
  }

  ApiError? _parseProblem(Response<dynamic> response) {
    final Map<String, dynamic>? body = _asJsonMap(response.data);
    final Object? code = body?['code'];
    if (body == null || code is! String) {
      return null;
    }
    return ApiError(
      code: code,
      status: response.statusCode,
      detail: body['detail'] as String?,
    );
  }

  /// `dio` ya decodifica JSON a `Map` en el caso normal; esto solo cubre el
  /// caso defensivo de un servidor que responda un cuerpo JSON como texto
  /// plano, o algo que no sea JSON en absoluto.
  Map<String, dynamic>? _asJsonMap(dynamic data) {
    if (data is Map<String, dynamic>) {
      return data;
    }
    return null;
  }
}

/// `Dio` se construye una vez, con la plataforma real resuelta por
/// [LayoutResolver] (único sitio que consulta la plataforma real).
final Provider<HandshakeRepository> handshakeRepositoryProvider =
    Provider<HandshakeRepository>((Ref ref) {
      return DioHandshakeRepository(
        createMeloraDio(platformName: LayoutResolver.platformName()),
      );
    });
