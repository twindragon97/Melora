// Doble de transporte para pruebas de `SearchController` (M7): implementa
// `SearchRepository` sin red. Cada llamada queda registrada y la respuesta la
// decide el handler de la prueba, que puede dejarla pendiente en un
// `Completer` para ordenar las respuestas a su gusto.

import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/search_repository.dart';
import 'package:melora_client/data/api/search_responses.dart';

typedef SearchHandler =
    Future<SearchResult> Function({
      required String query,
      required SearchType type,
    });

class FakeSearchRepository implements SearchRepository {
  FakeSearchRepository(this._handler);

  final SearchHandler _handler;

  /// `(query, type)` de cada llamada, en orden.
  final List<(String, SearchType)> calls = <(String, SearchType)>[];

  @override
  Future<SearchResult> search({
    required String baseUrl,
    required String query,
    required SearchType type,
  }) {
    calls.add((query, type));
    return _handler(query: query, type: type);
  }
}

/// Respuesta mínima y vacía para [query], con el estado externo pedido.
SearchResult emptySearchResult(
  String query, {
  SearchType type = SearchType.all,
  ExternalStatus externalStatus = ExternalStatus.ok,
}) {
  return SearchSuccess(
    SearchResponse(
      query: query,
      type: type,
      topResult: null,
      tracks: const SearchBucket(onYourServer: [], notOnYourServerYet: []),
      artists: const SearchBucket(onYourServer: [], notOnYourServerYet: []),
      albums: const SearchBucket(onYourServer: [], notOnYourServerYet: []),
      externalStatus: externalStatus,
    ),
  );
}

SearchResult failingSearchResult() =>
    const SearchFailure(CatalogErrorCode.network);
