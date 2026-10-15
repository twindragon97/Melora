/// Controlador de las búsquedas recientes (M7 §3.1.2, D-148). No pinta nada:
/// la pantalla de búsqueda lee [RecentSearchesState].
///
/// - Carga la lista al abrir sesión y la vacía al cerrarla (son datos
///   privados del usuario).
/// - [RecentSearchesController.record] valida **sin red**: vacío tras
///   recortar, de más de [kSearchMaxQueryLength] caracteres o URL de Spotify
///   (D-30) no se graba. Quién lo llama al actuar sobre un resultado lo decide
///   la pantalla.
/// - `remove` y `clear` son optimistas: si el servidor falla se vuelve a pedir la
///   lista y mandan sus filas; si esa petición también falla, vuelve la lista
///   anterior. En ambos casos se expone el error.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_result.dart' show CatalogErrorCode;
import '../data/api/recent_searches_repository.dart';
import '../domain/session.dart';
import '../domain/spotify_import.dart' show isSpotifyPlaylistUrl;
import '../data/api/search_responses.dart' show SearchResponse;
import 'search_controller.dart'
    show
        SearchController,
        SearchState,
        SearchStatus,
        kSearchMaxQueryLength,
        searchControllerProvider;
import 'session_controller.dart';

class RecentSearchesState {
  const RecentSearchesState({this.items = const <RecentSearch>[], this.error});

  final List<RecentSearch> items;
  final CatalogErrorCode? error;
}

class RecentSearchesController extends Notifier<RecentSearchesState> {
  /// Invalida respuestas en vuelo al cerrar sesión: una lista de otro usuario
  /// nunca debe aparecer en el estado de este.
  int _generation = 0;

  /// Generación de búsqueda por la que Intro espera para grabar, o `null`.
  int? _recordOnArrivalOf;

  @override
  RecentSearchesState build() {
    ref.listen<SearchState>(searchControllerProvider, _onSearchChanged);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      final bool isAuthenticated = next.phase == ConnectionPhase.authenticated;
      if (wasAuthenticated && !isAuthenticated) {
        _generation++;
        state = const RecentSearchesState();
      } else if (!wasAuthenticated && isAuthenticated) {
        unawaited(load());
      }
    });
    if (ref.read(sessionControllerProvider).phase ==
        ConnectionPhase.authenticated) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(load);
    }
    return const RecentSearchesState();
  }

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  Future<void> load() async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final RecentSearchesResult result = await ref
        .read(recentSearchesRepositoryProvider)
        .list(baseUrl: baseUrl);
    _applyListResult(result, generation);
  }

  /// Graba [rawQuery] si cumple la regla de §3.1.2; si no, no hace nada y no
  /// toca la red. El servidor responde con la lista completa ya actualizada.
  Future<void> record(String rawQuery) async {
    final String query = rawQuery.trim();
    if (query.isEmpty ||
        query.length > kSearchMaxQueryLength ||
        isSpotifyPlaylistUrl(query)) {
      return;
    }
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final RecentSearchesResult result = await ref
        .read(recentSearchesRepositoryProvider)
        .record(baseUrl: baseUrl, query: query);
    _applyListResult(result, generation);
  }

  /// Intro (§3.1.2). Con resultados ya cargados graba enseguida; si la
  /// consulta aún espera o está en vuelo, la adelanta y graba cuando llegue la
  /// respuesta de esa misma generación, si trae alguna fila. Teclear, cambiar
  /// de chip o vaciar el campo antes de que llegue anula la espera.
  Future<void> submitCurrentSearch() {
    final SearchState search = ref.read(searchControllerProvider);
    if (search.status == SearchStatus.loading) {
      final SearchController searchController = ref.read(
        searchControllerProvider.notifier,
      );
      _recordOnArrivalOf = searchController.generation;
      searchController.flushPending();
      return Future<void>.value();
    }
    return recordCurrentSearch();
  }

  void _onSearchChanged(SearchState? previous, SearchState next) {
    final int? awaited = _recordOnArrivalOf;
    if (awaited == null) {
      return;
    }
    if (awaited != ref.read(searchControllerProvider.notifier).generation) {
      _recordOnArrivalOf = null;
    } else if (next.status != SearchStatus.loading) {
      _recordOnArrivalOf = null;
      unawaited(recordCurrentSearch());
    }
  }

  /// Graba la consulta que la pantalla de búsqueda tiene ahora, pero solo si
  /// tiene resultados cargados en pantalla (§3.1.2: nunca una búsqueda vacía).
  /// Es lo que llaman abrir un resultado e Intro.
  Future<void> recordCurrentSearch() {
    final SearchState search = ref.read(searchControllerProvider);
    final SearchResponse? response = search.response;
    if (search.status != SearchStatus.loaded ||
        response == null ||
        (response.tracks.isEmpty &&
            response.artists.isEmpty &&
            response.albums.isEmpty)) {
      return Future<void>.value();
    }
    return record(search.query);
  }

  Future<void> remove(String id) {
    final List<RecentSearch> remaining = state.items
        .where((RecentSearch item) => item.id != id)
        .toList();
    return _optimistic(
      remaining,
      (String baseUrl) => ref
          .read(recentSearchesRepositoryProvider)
          .remove(baseUrl: baseUrl, id: id),
    );
  }

  Future<void> clear() {
    return _optimistic(
      const <RecentSearch>[],
      (String baseUrl) =>
          ref.read(recentSearchesRepositoryProvider).clear(baseUrl: baseUrl),
    );
  }

  Future<void> _optimistic(
    List<RecentSearch> optimisticItems,
    Future<RecentSearchesResult> Function(String baseUrl) send,
  ) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final List<RecentSearch> previous = state.items;
    state = RecentSearchesState(items: optimisticItems);
    final RecentSearchesResult result = await send(baseUrl);
    if (!ref.mounted || generation != _generation) {
      return;
    }
    if (result is RecentSearchesFailure) {
      // No se restaura la copia entera: con dos borrados solapados la de uno
      // devolvería a la pantalla lo que el otro ya borró, o pisaría una lista
      // más nueva. Se vuelve a pedir la lista y manda el servidor.
      await load();
      if (!ref.mounted || generation != _generation) {
        return;
      }
      // Si la lista tampoco llegó (lo normal cuando falla la red), `state.items`
      // sigue siendo la optimista y mentiría. Tampoco vale reponer `previous`
      // entero: con borrados solapados ya no contiene lo que otra operación
      // quitó antes. Solo se devuelve lo que quitó ESTA operación.
      final bool listFailed = state.error != null;
      state = RecentSearchesState(
        items: listFailed
            ? _withRemovedRestored(state.items, previous, optimisticItems)
            : state.items,
        error: result.code,
      );
    }
  }

  /// [current] más lo que esta operación quitó (está en [previous] y no en
  /// [optimisticItems]), en su posición de [previous] y sin duplicar.
  List<RecentSearch> _withRemovedRestored(
    List<RecentSearch> current,
    List<RecentSearch> previous,
    List<RecentSearch> optimisticItems,
  ) {
    final Set<String> keptIds = <String>{
      for (final RecentSearch item in optimisticItems) item.id,
    };
    final List<RecentSearch> restored = List<RecentSearch>.of(current);
    for (int index = 0; index < previous.length; index++) {
      final RecentSearch item = previous[index];
      if (keptIds.contains(item.id) ||
          restored.any((RecentSearch other) => other.id == item.id)) {
        continue;
      }
      restored.insert(index.clamp(0, restored.length), item);
    }
    return restored;
  }

  void _applyListResult(RecentSearchesResult result, int generation) {
    if (!ref.mounted || generation != _generation) {
      return;
    }
    switch (result) {
      case RecentSearchesSuccess(:final items):
        state = RecentSearchesState(items: items);
      case RecentSearchesFailure(:final code):
        state = RecentSearchesState(items: state.items, error: code);
    }
  }
}

final NotifierProvider<RecentSearchesController, RecentSearchesState>
recentSearchesControllerProvider =
    NotifierProvider<RecentSearchesController, RecentSearchesState>(
      RecentSearchesController.new,
    );
