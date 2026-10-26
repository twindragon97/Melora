/// Controlador de «Recently played» de Home (M8 C10, `m8-library.md` §2.4.2).
///
/// - Carga al abrir sesión y se vacía al cerrarla (datos privados).
/// - Refresco: lo pide el propio estante cada vez que Home se monta
///   ([RecentlyPlayedController.refresh]); es lo más simple y cubre «volver a
///   Home tras escuchar algo». No escucha al reproductor.
/// - Un error nunca borra lo ya cargado.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/catalog_result.dart' show CatalogErrorCode;
import '../data/api/recently_played_repository.dart';
import '../data/api/response_artworks.dart';
import '../domain/recent_context.dart';
import '../domain/session.dart';
import 'artwork_store.dart';
import 'listen_outbox.dart' show listenRecordedCountProvider;
import 'session_controller.dart';

class RecentlyPlayedState {
  const RecentlyPlayedState({
    this.items = const <RecentContext>[],
    this.isLoading = false,
    this.error,
  });

  final List<RecentContext> items;
  final bool isLoading;
  final CatalogErrorCode? error;
}

class RecentlyPlayedController extends Notifier<RecentlyPlayedState> {
  /// Invalida respuestas en vuelo al cerrar sesión: la de otro usuario nunca
  /// entra.
  int _generation = 0;

  @override
  RecentlyPlayedState build() {
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      final bool isAuthenticated = next.phase == ConnectionPhase.authenticated;
      if (wasAuthenticated && !isAuthenticated) {
        _generation++;
        state = const RecentlyPlayedState();
      } else if (!wasAuthenticated && isAuthenticated) {
        unawaited(_fetch());
      }
    });
    // Una escucha nueva ya está en el servidor: se vuelve a pedir el estante,
    // una vez por entrega.
    ref.listen<int>(listenRecordedCountProvider, (int? previous, int next) {
      if (ref.read(sessionControllerProvider).phase ==
          ConnectionPhase.authenticated) {
        unawaited(_fetch());
      }
    });
    if (ref.read(sessionControllerProvider).phase ==
        ConnectionPhase.authenticated) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(_fetch);
    }
    return const RecentlyPlayedState();
  }

  /// Vuelve a pedir el estante salvo que ya haya una petición en vuelo.
  Future<void> refresh() {
    if (state.isLoading) {
      return Future<void>.value();
    }
    return _fetch();
  }

  Future<void> _fetch() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    final int generation = ++_generation;
    state = RecentlyPlayedState(items: state.items, isLoading: true);
    final RecentlyPlayedResult result = await ref
        .read(recentlyPlayedRepositoryProvider)
        .fetch(baseUrl: baseUrl);
    if (!ref.mounted || generation != _generation) {
      return;
    }
    switch (result) {
      case RecentlyPlayedSuccess(:final items):
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfRecentContexts(items));
        state = RecentlyPlayedState(items: items);
      case RecentlyPlayedFailure(:final code):
        state = RecentlyPlayedState(items: state.items, error: code);
    }
  }
}

final NotifierProvider<RecentlyPlayedController, RecentlyPlayedState>
recentlyPlayedControllerProvider =
    NotifierProvider<RecentlyPlayedController, RecentlyPlayedState>(
      RecentlyPlayedController.new,
    );
