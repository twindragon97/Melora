/// Repositorio de `GET /api/v1/admin/status/storage` (M16 S3/C3, spec §2).
///
/// Solo lo pide quien tiene `server.status.read`. La tarjeta «Server free
/// space» no enseña errores: cualquier fallo (403, 503 `storage_unavailable`,
/// red, cuerpo raro) se traduce a `null` y la tarjeta muestra «—». Nunca se
/// inventa un número (D-37).
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;

class ServerStorageReading {
  const ServerStorageReading({required this.freeBytes, this.totalBytes});

  final int freeBytes;

  /// `null` si el servidor no lo mandó o no es válido: la tarjeta de Downloads
  /// solo necesita el libre; la pantalla Storage enseña «of …» solo con él.
  final int? totalBytes;
}

/// `null` si falta `free_bytes` o no es un entero no negativo.
ServerStorageReading? parseServerStorage(Object? body) {
  if (body is! Map<String, dynamic>) {
    return null;
  }
  final Object? free = body['free_bytes'];
  if (free is! int || free < 0) {
    return null;
  }
  final Object? total = body['total_bytes'];
  return ServerStorageReading(
    freeBytes: free,
    totalBytes: total is int && total > 0 ? total : null,
  );
}

abstract class ServerStorageRepository {
  /// La lectura, o `null` si el servidor no pudo darla.
  Future<ServerStorageReading?> fetchStorage({required String baseUrl});
}

class DioServerStorageRepository implements ServerStorageRepository {
  const DioServerStorageRepository(this._dio);

  final Dio _dio;

  @override
  Future<ServerStorageReading?> fetchStorage({required String baseUrl}) async {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '$trimmed/api/v1/admin/status/storage',
      );
      return parseServerStorage(response.data);
    } on DioException {
      return null;
    }
  }
}

final Provider<ServerStorageRepository> serverStorageRepositoryProvider =
    Provider<ServerStorageRepository>((Ref ref) {
      return DioServerStorageRepository(ref.watch(sessionDioProvider));
    });
