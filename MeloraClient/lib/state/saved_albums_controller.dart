/// Lista de álbumes guardados (M10 C10, `m10-saves.md` §2.5): todas las
/// páginas de `GET /me/library/albums`, en el orden que manda el servidor (lo
/// último guardado, arriba).
///
/// Vive aparte de `LibrarySavesController` por la misma razón que
/// `LikedSongsController`: aquél guarda el estado de cada álbum (override y
/// vuelta atrás); esto guarda una lista que se relee al abrir el índice
/// (D-195). Quitar «Saved» **no** muta esta lista: la pantalla filtra por el
/// override vivo, así el álbum sale al momento y, si la escritura falla,
/// vuelve solo. Sin sondeo: un álbum no tiene estados de descarga propios.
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

class SavedAlbumsState {
  const SavedAlbumsState({
    this.entries = const <SavedAlbumEntry>[],
    this.hasLoaded = false,
    this.isLoading = false,
    this.error,
  });

  /// En el orden recibido; nunca se reordena aquí.
  final List<SavedAlbumEntry> entries;

  /// Ya llegó la primera página (o no hay sesión que pedirla).
  final bool hasLoaded;

  /// Quedan páginas por pedir.
  final bool isLoading;
  final LibrarySavesErrorCode? error;
}

class SavedAlbumsController extends Notifier<SavedAlbumsState> {
  /// Sube al cambiar de usuario y con cada relectura: lo que llega de una
  /// carga anterior no se aplica.
  int _generation = 0;

  @override
  SavedAlbumsState build() {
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
        state = const SavedAlbumsState();
      }
    });
    return const SavedAlbumsState();
  }

  /// Pide todas las páginas. La primera sustituye a lo que hubiera y se pinta
  /// al llegar; las demás se añaden. Si una falla, se queda lo ya cargado y
  /// [SavedAlbumsState.error] lo dice.
  Future<void> reload() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      state = const SavedAlbumsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    state = SavedAlbumsState(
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
      final LibrarySavesResult<LibraryPage<SavedAlbumEntry>> result =
          await repository.savedAlbums(baseUrl: baseUrl, cursor: cursor);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      switch (result) {
        case LibrarySavesFailure(:final code):
          state = SavedAlbumsState(
            entries: state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
          );
          return;
        case LibrarySavesSuccess(:final value):
          ref
              .read(artworkStoreProvider.notifier)
              .mergeAll(artworksOfSavedAlbums(value.items));
          // D-195: lo que el servidor dice manda sobre un override viejo.
          ref
              .read(librarySavesControllerProvider.notifier)
              .adoptServerSavedAlbums(<String, bool>{
                for (final SavedAlbumEntry entry in value.items)
                  entry.album.id: true,
              }, ticket);
          // La copia guardada también responde por su browseId: sin esto, un
          // «quitar» hecho desde la página de YouTube Music dejaría su override
          // en false y ocultaría la tarjeta aunque el servidor ya la devuelva.
          ref
              .read(librarySavesControllerProvider.notifier)
              .adoptServerSavedExternalAlbums(<String, bool>{
                for (final SavedAlbumEntry entry in value.items)
                  if (entry.album.browseId case final String browseId)
                    browseId: true,
              }, ticket);
          final String? nextCursor = value.nextCursor;
          final bool isStuck =
              nextCursor != null && !cursorGuard.admits(nextCursor);
          cursor = isStuck ? null : nextCursor;
          state = SavedAlbumsState(
            entries: <SavedAlbumEntry>[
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

final NotifierProvider<SavedAlbumsController, SavedAlbumsState>
savedAlbumsControllerProvider =
    NotifierProvider<SavedAlbumsController, SavedAlbumsState>(
      SavedAlbumsController.new,
    );
