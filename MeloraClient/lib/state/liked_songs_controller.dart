/// Lista de Liked Songs (M10 C6, `m10-saves.md` §2.5): todas las páginas de
/// `GET /me/library/tracks`, en el orden que manda el servidor (lo último que
/// gustó, arriba).
///
/// Vive aparte de `LibrarySavesController` porque su ciclo es otro: aquél
/// guarda el estado de cada pista (likes, vuelta atrás); esto guarda una lista
/// que se relee al abrir la pantalla (D-195). Quitar un like **no** muta esta
/// lista: la pantalla filtra por el estado vivo de `LibrarySavesController`,
/// así la fila desaparece al momento y, si la escritura falla, vuelve sola.
///
/// Sin sesión no hay lista: se vacía al cambiar de usuario y ninguna respuesta
/// de la sesión anterior se aplica.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/library_saves_repository.dart';
import 'session_controller.dart';

class LikedSongsState {
  const LikedSongsState({
    this.entries = const <LikedTrackEntry>[],
    this.hasLoaded = false,
    this.isLoading = false,
    this.error,
  });

  /// En el orden recibido; nunca se reordena aquí.
  final List<LikedTrackEntry> entries;

  /// Ya llegó la primera página (o no hay sesión que pedirla).
  final bool hasLoaded;

  /// Quedan páginas por pedir.
  final bool isLoading;
  final LibrarySavesErrorCode? error;
}

class LikedSongsController extends Notifier<LikedSongsState> {
  /// Sube al cambiar de usuario y con cada relectura: lo que llega de una
  /// carga anterior no se aplica.
  int _generation = 0;

  @override
  LikedSongsState build() {
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        _generation++;
        state = const LikedSongsState();
      }
    });
    return const LikedSongsState();
  }

  /// Pide todas las páginas. La primera sustituye a lo que hubiera y se pinta
  /// al llegar; las demás se añaden. Si una falla, se queda lo ya cargado y
  /// [LikedSongsState.error] lo dice.
  Future<void> reload() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      state = const LikedSongsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    state = LikedSongsState(
      entries: state.entries,
      hasLoaded: state.hasLoaded,
      isLoading: true,
    );
    String? cursor;
    bool isFirstPage = true;
    do {
      final LibrarySavesResult<LibraryPage<LikedTrackEntry>> result =
          await repository.likedTracks(baseUrl: baseUrl, cursor: cursor);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      switch (result) {
        case LibrarySavesFailure(:final code):
          state = LikedSongsState(
            entries: state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
          );
          return;
        case LibrarySavesSuccess(:final value):
          cursor = value.nextCursor;
          state = LikedSongsState(
            entries: isFirstPage
                ? value.items
                : <LikedTrackEntry>[...state.entries, ...value.items],
            hasLoaded: true,
            isLoading: cursor != null,
          );
          isFirstPage = false;
      }
    } while (cursor != null);
  }
}

final NotifierProvider<LikedSongsController, LikedSongsState>
likedSongsControllerProvider =
    NotifierProvider<LikedSongsController, LikedSongsState>(
      LikedSongsController.new,
    );
