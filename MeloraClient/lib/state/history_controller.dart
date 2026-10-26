/// Controlador del historial real (M8 C5, `m8-library.md` §2.4.1). No pinta
/// nada: C6 y C7 leen [HistoryState] y agrupan con `groupHistoryByLocalDay`.
///
/// Es el controlador **real**; el historial de atrezo de `library_controller`
/// sigue ahí hasta C8 y no se mezcla con este.
///
/// - Carga la primera página al abrir sesión y se vacía al cerrarla (datos
///   privados del usuario).
/// - Paginación por cursor opaco: [HistoryController.loadMore] pide la
///   siguiente página mientras haya `nextCursor`; `null` es el final.
/// - Un error nunca borra lo ya cargado: se expone en [HistoryState.error].
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_result.dart' show CatalogErrorCode;
import '../data/api/history_repository.dart';
import '../data/api/response_artworks.dart';
import '../domain/history_entry.dart';
import '../domain/session.dart';
import 'artwork_store.dart';
import 'listen_outbox.dart' show listenRecordedCountProvider;
import 'server_catalog_controller.dart' show trackListItemFromResponse;
import 'library_saves_controller.dart';
import 'session_controller.dart';

class HistoryState {
  const HistoryState({
    this.entries = const <HistoryEntry>[],
    this.nextCursor,
    this.isLoading = false,
    this.hasLoaded = false,
    this.error,
  });

  final List<HistoryEntry> entries;

  /// Cursor de la siguiente página; `null` si no hay más (o aún no se cargó).
  final String? nextCursor;
  final bool isLoading;

  /// `true` tras la primera respuesta correcta desde que se abrió sesión.
  /// Distingue «cargando por primera vez» de «historial vacío».
  final bool hasLoaded;
  final CatalogErrorCode? error;

  bool get hasMore => nextCursor != null;

  HistoryState copyWith({
    List<HistoryEntry>? entries,
    String? nextCursor,
    bool clearCursor = false,
    bool? isLoading,
    bool? hasLoaded,
    CatalogErrorCode? error,
    bool clearError = false,
  }) {
    return HistoryState(
      entries: entries ?? this.entries,
      nextCursor: clearCursor ? null : (nextCursor ?? this.nextCursor),
      isLoading: isLoading ?? this.isLoading,
      hasLoaded: hasLoaded ?? this.hasLoaded,
      error: clearError ? null : (error ?? this.error),
    );
  }
}

class HistoryController extends Notifier<HistoryState> {
  /// Invalida respuestas en vuelo al cerrar sesión o al recargar: una página
  /// de otro usuario, o más vieja que la última recarga, nunca entra.
  int _generation = 0;

  @override
  HistoryState build() {
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      final bool isAuthenticated = next.phase == ConnectionPhase.authenticated;
      if (wasAuthenticated && !isAuthenticated) {
        _generation++;
        state = const HistoryState();
      } else if (!wasAuthenticated && isAuthenticated) {
        unawaited(reload());
      }
    });
    // Una escucha nueva ya está en el servidor: se recarga la primera página,
    // una vez por entrega. Sin sesión no hay nada que recargar.
    ref.listen<int>(listenRecordedCountProvider, (int? previous, int next) {
      if (ref.read(sessionControllerProvider).phase ==
          ConnectionPhase.authenticated) {
        unawaited(reload());
      }
    });
    if (ref.read(sessionControllerProvider).phase ==
        ConnectionPhase.authenticated) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(reload);
    }
    return const HistoryState();
  }

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  /// Vuelve a pedir la primera página. Si falla, lo cargado se queda.
  Future<void> reload() => _fetch(cursor: null);

  /// Pide la página siguiente. No hace nada si no hay más o ya hay una
  /// petición en vuelo.
  Future<void> loadMore() {
    final String? cursor = state.nextCursor;
    if (cursor == null || state.isLoading) {
      return Future<void>.value();
    }
    return _fetch(cursor: cursor);
  }

  Future<void> _fetch({required String? cursor}) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = ++_generation;
    state = state.copyWith(isLoading: true, clearError: true);
    final ServerReadTicket ticket = ref
        .read(librarySavesControllerProvider.notifier)
        .beginServerRead();
    final HistoryResult result = await ref
        .read(historyRepositoryProvider)
        .fetchPage(baseUrl: baseUrl, cursor: cursor);
    if (!ref.mounted || generation != _generation) {
      return;
    }
    switch (result) {
      case HistorySuccess(:final page):
        // D-195: el like de cada fila lo manda el servidor sobre un override
        // viejo.
        ref
            .read(librarySavesControllerProvider.notifier)
            .adoptServerLiked(<String, bool>{
              for (final HistoryItemResponse item in page.items)
                item.row.track.id: item.row.userState.isLiked,
            }, ticket);
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfHistoryItems(page.items));
        final List<HistoryEntry> incoming = page.items
            .map(_entryFromResponse)
            .toList(growable: false);
        state = HistoryState(
          entries: cursor == null
              ? _withoutRepeats(incoming)
              : _withoutRepeats(<HistoryEntry>[...state.entries, ...incoming]),
          nextCursor: page.nextCursor,
          hasLoaded: true,
        );
      case HistoryFailure(:final code):
        state = state.copyWith(isLoading: false, error: code);
    }
  }

  /// Una escucha nueva entre dos páginas no se repite por el cursor (§2.4.1),
  /// pero quien reintenta tras un fallo ambiguo no debe ver la misma fila dos
  /// veces: `listen_id` es único.
  List<HistoryEntry> _withoutRepeats(List<HistoryEntry> entries) {
    final Set<String> seen = <String>{};
    return <HistoryEntry>[
      for (final HistoryEntry entry in entries)
        if (seen.add(entry.listenId)) entry,
    ];
  }

  HistoryEntry _entryFromResponse(HistoryItemResponse response) {
    return HistoryEntry(
      listenId: response.listenId,
      playedAt: response.playedAt,
      item: trackListItemFromResponse(response.row),
      contextKind: response.contextKind,
      contextId: response.contextId,
    );
  }
}

final NotifierProvider<HistoryController, HistoryState>
historyControllerProvider = NotifierProvider<HistoryController, HistoryState>(
  HistoryController.new,
);
