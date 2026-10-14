/// Repositorio de búsqueda (M7 §3.1): `GET /api/v1/search?q=&type=`.
///
/// Session-only, igual que el catálogo: reutiliza el `Dio` de sesión
/// (`sessionDioProvider`), que ya adjunta el `Bearer` y refresca el token.
/// El servidor de esta ruta (S14) aún no existe cuando se escribe esto; el
/// contrato es el de `docs/specifications/m7-search.md` §3.1.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_result.dart' show CatalogErrorCode;
import 'search_responses.dart';

sealed class SearchResult {
  const SearchResult();
}

class SearchSuccess extends SearchResult {
  const SearchSuccess(this.response);

  final SearchResponse response;
}

class SearchFailure extends SearchResult {
  const SearchFailure(this.code);

  /// Se reutiliza el vocabulario de errores del catálogo: es el mismo
  /// conjunto de cubos (`network`, `unavailable`, `invalidResponse`) y no hay
  /// un cubo de búsqueda que lo distinga.
  final CatalogErrorCode code;
}

abstract class SearchRepository {
  /// [query] llega ya recortado y dentro de 1 a 200 caracteres: validarlo es
  /// cosa de quien llama (el controlador), no de la red.
  Future<SearchResult> search({
    required String baseUrl,
    required String query,
    required SearchType type,
  });
}

class DioSearchRepository implements SearchRepository {
  const DioSearchRepository(this._dio);

  final Dio _dio;

  @override
  Future<SearchResult> search({
    required String baseUrl,
    required String query,
    required SearchType type,
  }) async {
    try {
      final Response<dynamic> response = await _dio.get<dynamic>(
        '${_trim(baseUrl)}/api/v1/search',
        queryParameters: <String, dynamic>{'q': query, 'type': type.wireValue},
      );
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const SearchFailure(CatalogErrorCode.invalidResponse);
      }
      return SearchSuccess(SearchResponse.fromJson(body));
    } on DioException catch (exception) {
      return SearchFailure(_translate(exception));
    } on FormatException {
      return const SearchFailure(CatalogErrorCode.invalidResponse);
    }
  }

  String _trim(String baseUrl) => baseUrl.endsWith('/')
      ? baseUrl.substring(0, baseUrl.length - 1)
      : baseUrl;

  CatalogErrorCode _translate(DioException exception) {
    final Response<dynamic>? response = exception.response;
    if (response == null) {
      return CatalogErrorCode.network;
    }
    final Object? body = response.data;
    if (body is Map<String, dynamic> && body['code'] == 'unavailable') {
      return CatalogErrorCode.unavailable;
    }
    return CatalogErrorCode.network;
  }
}

final Provider<SearchRepository> searchRepositoryProvider =
    Provider<SearchRepository>((Ref ref) {
      return DioSearchRepository(ref.watch(sessionDioProvider));
    });
