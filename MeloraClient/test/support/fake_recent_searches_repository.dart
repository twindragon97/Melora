// Doble de `RecentSearchesRepository` (M7 §3.1.2) sin red. Guarda una lista en
// memoria con la semántica del servidor (más reciente primero, tope 10, sube
// la repetida) y registra las llamadas. `failNext` hace fallar la siguiente
// operación; `gate` (si se pone) la deja pendiente hasta completarlo.

import 'dart:async';

import 'package:melora_client/data/api/catalog_result.dart';
import 'package:melora_client/data/api/recent_searches_repository.dart';

class FakeRecentSearchesRepository implements RecentSearchesRepository {
  FakeRecentSearchesRepository({List<RecentSearch> initial = const []})
    : items = List<RecentSearch>.of(initial);

  List<RecentSearch> items;

  /// Operaciones recibidas, en orden: `list`, `record:<q>`, `remove:<id>`,
  /// `clear`.
  final List<String> calls = <String>[];

  bool failNext = false;

  /// Hace fallar toda `list` mientras esté puesto.
  bool failList = false;

  /// Por id: `remove` de ese id espera a su puerta y, si está en [failRemoveIds],
  /// falla sin tocar la lista. Permite solapar dos borrados.
  final Map<String, Completer<void>> removeGates = <String, Completer<void>>{};
  final Set<String> failRemoveIds = <String>{};
  Completer<void>? gate;
  int _nextId = 1;

  Future<RecentSearchesResult> _run(
    RecentSearchesResult Function() apply,
  ) async {
    final Completer<void>? pending = gate;
    if (pending != null) {
      await pending.future;
    }
    if (failNext) {
      failNext = false;
      return const RecentSearchesFailure(CatalogErrorCode.network);
    }
    return apply();
  }

  @override
  Future<RecentSearchesResult> list({required String baseUrl}) {
    calls.add('list');
    if (failList) {
      return Future<RecentSearchesResult>.value(
        const RecentSearchesFailure(CatalogErrorCode.network),
      );
    }
    return _run(() => RecentSearchesSuccess(List.of(items)));
  }

  @override
  Future<RecentSearchesResult> record({
    required String baseUrl,
    required String query,
  }) {
    calls.add('record:$query');
    return _run(() {
      items.removeWhere(
        (RecentSearch item) => item.query.toLowerCase() == query.toLowerCase(),
      );
      items.insert(0, RecentSearch(id: 'fake-${_nextId++}', query: query));
      if (items.length > kRecentSearchesLimit) {
        items = items.sublist(0, kRecentSearchesLimit);
      }
      return RecentSearchesSuccess(List.of(items));
    });
  }

  @override
  Future<RecentSearchesResult> remove({
    required String baseUrl,
    required String id,
  }) async {
    calls.add('remove:$id');
    await removeGates[id]?.future;
    if (failRemoveIds.contains(id)) {
      return const RecentSearchesFailure(CatalogErrorCode.network);
    }
    return _run(() {
      items.removeWhere((RecentSearch item) => item.id == id);
      return const RecentSearchesSuccess(<RecentSearch>[]);
    });
  }

  @override
  Future<RecentSearchesResult> clear({required String baseUrl}) {
    calls.add('clear');
    return _run(() {
      items.clear();
      return const RecentSearchesSuccess(<RecentSearch>[]);
    });
  }
}
