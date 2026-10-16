/// Repositorio de `POST /api/v1/me/listens` (M8 C4, `m8-library.md` §2.3.2).
///
/// Mismo patrón que `downloads_repository.dart`: reutiliza el `Dio` de sesión
/// y solo traduce HTTP. Qué hacer con cada resultado (salir de la cola o
/// quedarse) lo decide la cola de envío, no esta capa.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

/// Lote máximo que acepta el servidor (ADR-0012 §4).
const int maxListensPerRequest = 50;

sealed class ListensSendResult {
  const ListensSendResult();
}

/// El servidor contestó `200`: un estado por cada `client_listen_id` que
/// reconoció (`recorded`, `duplicate`, `not_counted`, `rejected`...).
class ListensDelivered extends ListensSendResult {
  const ListensDelivered(this.statusByListenId);

  final Map<String, String> statusByListenId;
}

/// Red caída, `429`, `5xx` o un fallo de sesión: no se perdió nada, se
/// reintenta más tarde.
class ListensRetryLater extends ListensSendResult {
  const ListensRetryLater();
}

/// El servidor rechazó el lote entero (`400`/`413`/`422`): reenviarlo igual
/// no puede salir distinto, así que reintentar sería un bucle.
class ListensBatchRefused extends ListensSendResult {
  const ListensBatchRefused();
}

abstract class ListensRepository {
  /// [items] ya viene con la forma del cuerpo (§2.3.2), de 1 a
  /// [maxListensPerRequest] elementos.
  Future<ListensSendResult> sendListens({
    required String baseUrl,
    required List<Map<String, Object?>> items,
  });
}

class DioListensRepository implements ListensRepository {
  const DioListensRepository(this._dio);

  final Dio _dio;

  @override
  Future<ListensSendResult> sendListens({
    required String baseUrl,
    required List<Map<String, Object?>> items,
  }) async {
    try {
      final Response<dynamic> response = await _dio.post<dynamic>(
        '${_trim(baseUrl)}/api/v1/me/listens',
        data: <String, Object?>{'items': items},
      );
      return _parse(response.data);
    } on DioException catch (exception) {
      return _translate(exception);
    } catch (_) {
      return const ListensRetryLater();
    }
  }

  /// Un cuerpo que no encaja con el contrato no confirma nada: se reintenta.
  ListensSendResult _parse(Object? data) {
    final Object? results = data is Map<String, dynamic>
        ? data['results']
        : null;
    if (results is! List<dynamic>) {
      return const ListensRetryLater();
    }
    final Map<String, String> statusByListenId = <String, String>{};
    for (final Object? entry in results) {
      if (entry is Map<String, dynamic>) {
        final Object? id = entry['client_listen_id'];
        final Object? status = entry['status'];
        if (id is String && status is String) {
          statusByListenId[id] = status;
        }
      }
    }
    return ListensDelivered(statusByListenId);
  }

  ListensSendResult _translate(DioException exception) {
    return switch (exception.response?.statusCode) {
      400 || 413 || 422 => const ListensBatchRefused(),
      _ => const ListensRetryLater(),
    };
  }
}

String _trim(String baseUrl) =>
    baseUrl.endsWith('/') ? baseUrl.substring(0, baseUrl.length - 1) : baseUrl;

final Provider<ListensRepository> listensRepositoryProvider =
    Provider<ListensRepository>((Ref ref) {
      return DioListensRepository(ref.watch(sessionDioProvider));
    });
