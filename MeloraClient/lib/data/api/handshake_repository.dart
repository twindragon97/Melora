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

/// Tope de tamaño para el cuerpo de la respuesta del handshake (B7, revisión
/// M2 de seguridad). Un handshake legítimo son cientos de bytes
/// (`docs/specifications/m2-handshake.md` §2.1); sin este límite, `dio`
/// bufferiza el cuerpo entero en memoria y lo decodifica como JSON antes de
/// que nadie lo mire, y `kHandshakeTimeout` no protege frente a un servidor
/// rápido o en red local que mande un cuerpo enorme. 64 KiB deja margen
/// generoso sobre un handshake real sin dejar de cortar algo claramente
/// hostil.
const int kMaxHandshakeResponseBytes = 64 * 1024;

class DioHandshakeRepository implements HandshakeRepository {
  const DioHandshakeRepository(this._dio);

  final Dio _dio;

  @override
  Future<HandshakeResult> fetchHandshake(String baseUrl) async {
    try {
      return await _fetchHandshake(baseUrl);
    } catch (_) {
      // Catch de último recurso (B1, revisión M2, capa 2): cualquier
      // excepción que no sea `DioException` -por ejemplo, un fallo de
      // parseo que escapara pese a la comprobación de tipo de arriba, o uno
      // que ocurra dentro de `_translate`/`_parseProblem` al traducir un
      // `DioException` ya capturado- se convierte en un resultado de
      // dominio, nunca escapa. Antes de esto, un solo campo del tipo
      // equivocado dejaba `SessionController.connect` colgado en `checking`
      // para siempre, porque el único `catch` de aquí era `on DioException`.
      return const HandshakeResult.failure(
        ApiError(code: kApiErrorCodeInvalidResponse),
      );
    }
  }

  Future<HandshakeResult> _fetchHandshake(String baseUrl) async {
    try {
      // B7: corta la descarga en cuanto se supera el tope, en vez de dejar
      // que `dio` bufferice un cuerpo arbitrariamente grande antes de que el
      // parseo de arriba tenga ocasión de rechazarlo. `onReceiveProgress` se
      // llama por cada trozo recibido, antes de que el transformador de
      // `dio` junte el cuerpo entero para decodificarlo (`dio`
      // `handleResponseStream`); cancelar aquí interrumpe la descarga en
      // curso, no espera a que termine.
      final CancelToken cancelToken = CancelToken();
      final Response<dynamic> response = await _dio.get<dynamic>(
        _handshakeUrl(baseUrl),
        cancelToken: cancelToken,
        onReceiveProgress: (int received, int total) {
          if (received > kMaxHandshakeResponseBytes) {
            cancelToken.cancel('handshake response exceeds the size limit');
          }
        },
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
    // `detail` es diagnóstico neutro (`ApiError`, arriba): si el servidor lo
    // manda con un tipo distinto de texto, se descarta en vez de lanzar
    // (B1, mismo patrón de comprobación de tipo que `HandshakeResponse`).
    final Object? detail = body['detail'];
    return ApiError(
      code: code,
      status: response.statusCode,
      detail: detail is String ? detail : null,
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
