/// Lista de artistas seguidos (M10 C11, `m10-saves.md` §2.5): todas las
/// páginas de `GET /me/library/artists`, en el orden que manda el servidor (lo
/// último seguido, arriba).
///
/// Igual que `SavedAlbumsController`: se relee al abrir el índice (D-195) y
/// dejar de seguir **no** muta esta lista; la pantalla filtra por el override
/// vivo de `LibrarySavesController`, así el artista sale al momento y, si la
/// escritura falla, vuelve solo.
///
/// Sin sesión no hay lista: se vacía al cambiar de usuario y ninguna respuesta
/// de la sesión anterior se aplica.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/library_saves_repository.dart';
import '../data/api/response_artworks.dart';
import 'artwork_store.dart';
import 'library_saves_controller.dart';
import 'session_controller.dart';

class FollowedArtistsState {
  const FollowedArtistsState({
    this.entries = const <FollowedArtistEntry>[],
    this.hasLoaded = false,
    this.isLoading = false,
    this.error,
  });

  /// En el orden recibido; nunca se reordena aquí.
  final List<FollowedArtistEntry> entries;

  /// Ya llegó la primera página (o no hay sesión que pedirla).
  final bool hasLoaded;

  /// Quedan páginas por pedir.
  final bool isLoading;
  final LibrarySavesErrorCode? error;
}

class FollowedArtistsController extends Notifier<FollowedArtistsState> {
  /// Sube al cambiar de usuario y con cada relectura: lo que llega de una
  /// carga anterior no se aplica.
  int _generation = 0;

  @override
  FollowedArtistsState build() {
    // Invalidar no crea un `Notifier` nuevo y el listener de abajo no ve el
    // cambio (la sesión invalida antes de cambiar): sin esto, la relectura de A
    // en vuelo se aplicaría al estado reconstruido.
    ref.onDispose(() => _generation++);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        _generation++;
        state = const FollowedArtistsState();
      }
    });
    return const FollowedArtistsState();
  }

  /// Pide todas las páginas. La primera sustituye a lo que hubiera y se pinta
  /// al llegar; las demás se añaden. Si una falla, se queda lo ya cargado y
  /// [FollowedArtistsState.error] lo dice.
  Future<void> reload() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      state = const FollowedArtistsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    state = FollowedArtistsState(
      entries: state.entries,
      hasLoaded: state.hasLoaded,
      isLoading: true,
    );
    String? cursor;
    bool isFirstPage = true;
    final PageCursorGuard cursorGuard = PageCursorGuard();
    do {
      final ServerReadTicket ticket = ref
          .read(librarySavesControllerProvider.notifier)
          .beginServerRead();
      final LibrarySavesResult<LibraryPage<FollowedArtistEntry>> result =
          await repository.followedArtists(baseUrl: baseUrl, cursor: cursor);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      switch (result) {
        case LibrarySavesFailure(:final code):
          state = FollowedArtistsState(
            entries: state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
          );
          return;
        case LibrarySavesSuccess(:final value):
          ref
              .read(artworkStoreProvider.notifier)
              .mergeAll(artworksOfFollowedArtists(value.items));
          // D-195: lo que el servidor dice manda sobre un override viejo.
          ref
              .read(librarySavesControllerProvider.notifier)
              .adoptServerFollowedArtists(<String, bool>{
                for (final FollowedArtistEntry entry in value.items)
                  entry.artist.id: true,
              }, ticket);
          final String? nextCursor = value.nextCursor;
          final bool isStuck =
              nextCursor != null && !cursorGuard.admits(nextCursor);
          cursor = isStuck ? null : nextCursor;
          state = FollowedArtistsState(
            entries: <FollowedArtistEntry>[
              if (!isFirstPage) ...state.entries,
              ...value.items,
            ],
            hasLoaded: true,
            isLoading: cursor != null,
            error: isStuck ? LibrarySavesErrorCode.invalidResponse : null,
          );
          isFirstPage = false;
      }
    } while (cursor != null);
  }
}

final NotifierProvider<FollowedArtistsController, FollowedArtistsState>
followedArtistsControllerProvider =
    NotifierProvider<FollowedArtistsController, FollowedArtistsState>(
      FollowedArtistsController.new,
    );
