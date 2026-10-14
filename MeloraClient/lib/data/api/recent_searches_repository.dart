/// Búsquedas recientes (M7 §3.1.2, D-148): modelo y repositorio.
///
/// Mismo patrón que `search_repository.dart`: session-only, reutiliza el
/// `Dio` de sesión y traduce los fallos al vocabulario de errores del
/// catálogo. El servidor (S19) aún no existe cuando se escribe esto; el
/// contrato es el de `docs/specifications/m7-search.md` §3.1.2.
library;

import 'package:dio/dio.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'auth_repository.dart' show sessionDioProvider;
import 'catalog_result.dart' show CatalogErrorCode;

/// Tope de elementos que devuelve el servidor (§3.1.2). Se aplica también al
/// parsear: una respuesta con más no debe llenar la pantalla.
const int kRecentSearchesLimit = 10;

class RecentSearch {
  const RecentSearch({required this.id, required this.query});

  final String id;

  /// Texto plano tal y como lo guardó el usuario. Nunca se interpreta.
  final String query;

  @override
  bool operator ==(Object other) =>
      other is RecentSearch && other.id == id && other.query == query;

  @override
  int get hashCode => Object.hash(id, query);
}

/// Parsea `{"items": [...]}`. Una entrada rota (no es objeto, `id` o `query`
/// ausentes, no textuales o vacíos) se descarta sin tirar la lista entera.
/// Lanza [FormatException] si el cuerpo no tiene `items` como lista.
List<RecentSearch> parseRecentSearches(Map<String, dynamic> body) {
  final Object? rawItems = body['items'];
  if (rawItems is! List<dynamic>) {
    throw const FormatException('RecentSearches: falta items o no es lista');
  }
  final List<RecentSearch> items = <RecentSearch>[];
  for (final Object? raw in rawItems) {
    if (raw is! Map<String, dynamic>) {
      continue;
    }
    final Object? id = raw['id'];
    final Object? query = raw['query'];
    if (id is! String || id.isEmpty || query is! String || query.isEmpty) {
      continue;
    }
    items.add(RecentSearch(id: id, query: query));
    if (items.length == kRecentSearchesLimit) {
      break;
    }
  }
  return items;
}

sealed class RecentSearchesResult {
  const RecentSearchesResult();
}

class RecentSearchesSuccess extends RecentSearchesResult {
  const RecentSearchesSuccess(this.items);

  /// Lista vigente tras la operación. En `remove` y `clear` el servidor
  /// responde 204 sin lista y aquí va vacía: quien llama no debe leerla.
  final List<RecentSearch> items;
}

class RecentSearchesFailure extends RecentSearchesResult {
  const RecentSearchesFailure(this.code);

  final CatalogErrorCode code;
}

abstract class RecentSearchesRepository {
  Future<RecentSearchesResult> list({required String baseUrl});

  /// [query] llega ya recortado y dentro de 1 a 200 caracteres: validarlo es
  /// cosa del controlador. Devuelve la lista entera ya actualizada.
  Future<RecentSearchesResult> record({
    required String baseUrl,
    required String query,
  });

  Future<RecentSearchesResult> remove({
    required String baseUrl,
    required String id,
  });

  Future<RecentSearchesResult> clear({required String baseUrl});
}

class DioRecentSearchesRepository implements RecentSearchesRepository {
  const DioRecentSearchesRepository(this._dio);

  final Dio _dio;

  @override
  Future<RecentSearchesResult> list({required String baseUrl}) {
    return _withList(() => _dio.get<dynamic>(_collection(baseUrl)));
  }

  @override
  Future<RecentSearchesResult> record({
    required String baseUrl,
    required String query,
  }) {
    return _withList(
      () => _dio.post<dynamic>(
        _collection(baseUrl),
        data: <String, dynamic>{'query': query},
      ),
    );
  }

  @override
  Future<RecentSearchesResult> remove({
    required String baseUrl,
    required String id,
  }) {
    return _withoutBody(
      () => _dio.delete<dynamic>(
        '${_collection(baseUrl)}/${Uri.encodeComponent(id)}',
      ),
    );
  }

  @override
  Future<RecentSearchesResult> clear({required String baseUrl}) {
    return _withoutBody(() => _dio.delete<dynamic>(_collection(baseUrl)));
  }

  Future<RecentSearchesResult> _withList(
    Future<Response<dynamic>> Function() send,
  ) async {
    try {
      final Response<dynamic> response = await send();
      final Object? body = response.data;
      if (body is! Map<String, dynamic>) {
        return const RecentSearchesFailure(CatalogErrorCode.invalidResponse);
      }
      return RecentSearchesSuccess(parseRecentSearches(body));
    } on DioException catch (exception) {
      return RecentSearchesFailure(_translate(exception));
    } on FormatException {
      return const RecentSearchesFailure(CatalogErrorCode.invalidResponse);
    }
  }

  Future<RecentSearchesResult> _withoutBody(
    Future<Response<dynamic>> Function() send,
  ) async {
    try {
      await send();
      return const RecentSearchesSuccess(<RecentSearch>[]);
    } on DioException catch (exception) {
      return RecentSearchesFailure(_translate(exception));
    }
  }

  String _collection(String baseUrl) {
    final String trimmed = baseUrl.endsWith('/')
        ? baseUrl.substring(0, baseUrl.length - 1)
        : baseUrl;
    return '$trimmed/api/v1/me/recent-searches';
  }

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

final Provider<RecentSearchesRepository> recentSearchesRepositoryProvider =
    Provider<RecentSearchesRepository>((Ref ref) {
      return DioRecentSearchesRepository(ref.watch(sessionDioProvider));
    });
