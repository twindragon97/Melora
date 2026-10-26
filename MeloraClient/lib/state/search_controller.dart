/// Controlador de la búsqueda (M7 §3.1, D-146). No pinta nada: la pantalla
/// (C4) lee [SearchState].
///
/// - Consulta **al teclear**, tras una espera ([kSearchDebounce]): cada
///   pulsación reinicia la espera.
/// - **Una respuesta vieja nunca pisa a una nueva.** Cada consulta toma un
///   número de generación; al volver, si la generación ya no es la vigente
///   (se tecleó otra cosa, se cambió de chip, se vació el campo o cerró la
///   sesión), la respuesta se descarta sin tocar el estado.
/// - `q` se recorta; vacío o de más de [kSearchMaxQueryLength] caracteres no
///   consulta (el servidor respondería 422).
/// - Cambiar de chip consulta enseguida, sin espera: no es teclear.
library;

import 'dart:async';

import 'package:flutter/foundation.dart'
    show ErrorDescription, FlutterError, FlutterErrorDetails;
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_responses.dart' show TrackListItemResponse;
import '../data/api/catalog_result.dart' show CatalogErrorCode;
import '../data/api/search_repository.dart';
import '../data/api/search_responses.dart';
import '../data/api/response_artworks.dart' show artworksOfSearch;
import '../domain/session.dart';
import 'artwork_store.dart';
import 'external_download_controller.dart'
    show externalDownloadCompletionsProvider;
import 'library_saves_controller.dart';
import 'session_controller.dart';

/// Espera entre la última pulsación y la consulta. 300 ms es el orden de
/// magnitud habitual de los buscadores con consulta al teclear: lo bastante
/// corto para no notarse, lo bastante largo para no lanzar una por letra.
const Duration kSearchDebounce = Duration(milliseconds: 300);

/// Tope de `q` tras recortar (§3.1). Si S14 lo ajusta, se cambia aquí.
const int kSearchMaxQueryLength = 200;

/// `idle`: no hay consulta válida (campo vacío o demasiado largo).
/// `loading`: hay consulta válida pendiente o en vuelo; [SearchState.response]
/// puede conservar la anterior mientras tanto. `loaded` / `error`: terminó.
enum SearchStatus { idle, loading, loaded, error }

class SearchState {
  const SearchState({
    required this.query,
    required this.type,
    required this.status,
    this.response,
    this.error,
  });

  const SearchState.initial()
    : query = '',
      type = SearchType.all,
      status = SearchStatus.idle,
      response = null,
      error = null;

  /// Texto ya recortado.
  final String query;
  final SearchType type;
  final SearchStatus status;
  final SearchResponse? response;
  final CatalogErrorCode? error;

  /// Se carga la respuesta de otro tipo que la que se conserva (cambio de chip
  /// con la anterior aún en pantalla): sus secciones no valen para el chip
  /// nuevo y la pantalla debe pintar carga, no «sin resultados».
  bool get isLoadingOtherType =>
      status == SearchStatus.loading &&
      response != null &&
      response!.type != type;

  /// La pantalla puede avisar de que el texto no se consulta por largo.
  bool get isQueryTooLong => query.length > kSearchMaxQueryLength;

  /// `external.status` de la última respuesta, o `null` si aún no hay.
  ExternalStatus? get externalStatus => response?.externalStatus;

  SearchState copyWith({
    String? query,
    SearchType? type,
    SearchStatus? status,
    SearchResponse? response,
    bool clearResponse = false,
    CatalogErrorCode? error,
    bool clearError = false,
  }) {
    return SearchState(
      query: query ?? this.query,
      type: type ?? this.type,
      status: status ?? this.status,
      response: clearResponse ? null : (response ?? this.response),
      error: clearError ? null : (error ?? this.error),
    );
  }
}

class SearchController extends Notifier<SearchState> {
  Timer? _debounceTimer;
  int _generation = 0;

  /// Recarga silenciosa más reciente: una respuesta de una anterior, que llega
  /// tarde, no pisa a la última.
  int _refreshSequence = 0;

  @override
  SearchState build() {
    ref.onDispose(() => _debounceTimer?.cancel());
    // Lo buscado es del usuario que lo tecleó: al terminar la sesión se
    // vacía, y cualquier consulta en vuelo queda invalidada.
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      if (wasAuthenticated && next.phase != ConnectionPhase.authenticated) {
        _invalidatePending();
        state = const SearchState.initial();
      }
    });
    // Una descarga externa terminada: la misma consulta se pide otra vez, una,
    // para que la fila pase a «On your server».
    ref.listen<int>(externalDownloadCompletionsProvider, (
      int? previous,
      int next,
    ) {
      if (state.status == SearchStatus.loaded) {
        unawaited(_run(_generation, refreshSequence: ++_refreshSequence));
      }
    });
    return const SearchState.initial();
  }

  /// El campo de búsqueda cambió. Programa la consulta tras [kSearchDebounce].
  void setQuery(String rawQuery) {
    final String query = rawQuery.trim();
    if (query == state.query) {
      // Un espacio al final no es otra consulta.
      return;
    }
    _invalidatePending();
    if (!_isQueryable(query)) {
      state = SearchState(
        query: query,
        type: state.type,
        status: SearchStatus.idle,
      );
      return;
    }
    state = state.copyWith(
      query: query,
      status: SearchStatus.loading,
      clearError: true,
    );
    final int generation = _generation;
    _debounceTimer = Timer(kSearchDebounce, () => unawaited(_run(generation)));
  }

  /// Generación de la consulta vigente: cambia al teclear, cambiar de chip,
  /// vaciar el campo o cerrar sesión. Quien espera una respuesta concreta la
  /// guarda para saber si sigue siendo la suya.
  int get generation => _generation;

  /// Intro: si la consulta aún espera su debounce, la adelanta sin cambiar de
  /// generación. Si ya está en vuelo o terminó, no hace nada.
  void flushPending() {
    if (_debounceTimer?.isActive != true) {
      return;
    }
    _debounceTimer!.cancel();
    _debounceTimer = null;
    unawaited(_run(_generation));
  }

  /// Cambia el chip. Si hay consulta válida, consulta ya, sin espera.
  void setType(SearchType type) {
    if (type == state.type) {
      return;
    }
    _invalidatePending();
    if (!_isQueryable(state.query)) {
      state = state.copyWith(type: type);
      return;
    }
    state = state.copyWith(
      type: type,
      status: SearchStatus.loading,
      clearError: true,
    );
    unawaited(_run(_generation));
  }

  bool _isQueryable(String query) =>
      query.isNotEmpty && query.length <= kSearchMaxQueryLength;

  /// Cancela la espera y deja sin vigencia cualquier consulta en vuelo.
  void _invalidatePending() {
    _debounceTimer?.cancel();
    _debounceTimer = null;
    _generation++;
  }

  /// Sin servidor o con un error inesperado: `network` es el código genérico
  /// de "no hay respuesta utilizable".
  void _failIfCurrent(int generation) {
    if (!ref.mounted || generation != _generation) {
      return;
    }
    state = state.copyWith(
      status: SearchStatus.error,
      error: CatalogErrorCode.network,
      clearResponse: true,
    );
  }

  /// [refreshSequence] != null: recarga silenciosa de lo que ya se ve; si
  /// falla, la lista se queda como estaba y no se pasa por `loading`.
  Future<void> _run(int generation, {int? refreshSequence}) async {
    final bool keepOnFailure = refreshSequence != null;
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      if (!keepOnFailure) {
        _failIfCurrent(generation);
      }
      return;
    }
    final String query = state.query;
    final SearchType type = state.type;

    final ServerReadTicket ticket = ref
        .read(librarySavesControllerProvider.notifier)
        .beginServerRead();
    final SearchResult result;
    try {
      result = await ref
          .read(searchRepositoryProvider)
          .search(baseUrl: baseUrl, query: query, type: type);
    } catch (error, stackTrace) {
      // El repositorio traduce los fallos esperados a `SearchFailure`; esto es
      // un defecto. Se cierra el estado para no dejar la pantalla cargando y se
      // informa al manejador de errores de Flutter en vez de callarlo.
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: error,
          stack: stackTrace,
          library: 'search_controller',
          context: ErrorDescription('while running a search'),
        ),
      );
      if (!keepOnFailure) {
        _failIfCurrent(generation);
      }
      return;
    }

    if (!ref.mounted ||
        generation != _generation ||
        (keepOnFailure && refreshSequence != _refreshSequence)) {
      return;
    }
    switch (result) {
      case SearchSuccess(:final response):
        // El servidor responde 200 con `external.status` distinto de `ok` si el
        // proveedor está limitado: una recarga silenciosa no cambia por eso la
        // lista visible.
        if (keepOnFailure && response.externalStatus != ExternalStatus.ok) {
          return;
        }
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfSearch(response));
        // D-195: el like de cada fila local lo manda el servidor sobre un
        // override viejo. Las externas no tienen like: no están en el catálogo.
        ref
            .read(librarySavesControllerProvider.notifier)
            .adoptServerLiked(<String, bool>{
              for (final TrackListItemResponse item
                  in response.tracks.onYourServer)
                item.track.id: item.userState.isLiked,
            }, ticket);
        state = state.copyWith(
          status: SearchStatus.loaded,
          response: response,
          clearError: true,
        );
      case SearchFailure(:final code):
        if (keepOnFailure) {
          return;
        }
        state = state.copyWith(
          status: SearchStatus.error,
          error: code,
          clearResponse: true,
        );
    }
  }
}

final NotifierProvider<SearchController, SearchState> searchControllerProvider =
    NotifierProvider<SearchController, SearchState>(SearchController.new);
