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
/// Download pinta la fila al momento ([LikedSongsController.applyDownloadResult]);
/// el resto del curso de una descarga lo superpone el almacén del canal
/// (M19), sin que esta lista pida nada.
///
/// Sin sesión no hay lista: se vacía al cambiar de usuario y ninguna respuesta
/// de la sesión anterior se aplica.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/active_bulk.dart' show ActiveBulk;
import '../data/api/downloads_responses.dart';
import '../data/api/library_saves_repository.dart';
import '../data/api/response_artworks.dart';
import '../domain/user.dart';
import 'artwork_store.dart';
import 'coalesced_reread.dart';
import 'library_saves_controller.dart';
import 'server_catalog_controller.dart' show rowAfterDownload;
import 'session_controller.dart';

class LikedSongsState {
  const LikedSongsState({
    this.entries = const <LikedTrackEntry>[],
    this.hasLoaded = false,
    this.isLoading = false,
    this.error,
    this.activeBulk,
    this.supportsBulkDownload = false,
  });

  /// En el orden recibido; nunca se reordena aquí.
  final List<LikedTrackEntry> entries;

  /// Ya llegó la primera página (o no hay sesión que pedirla).
  final bool hasLoaded;

  /// Quedan páginas por pedir.
  final bool isLoading;
  final LibrarySavesErrorCode? error;

  /// Lote de "Download all" en curso de la lista entera (M14 C4b). El servidor
  /// lo repite en cada página; aquí se guarda el de la primera.
  final ActiveBulk? activeBulk;

  /// `track_list.supports_bulk_download` de la primera página; sin él, sin botón.
  final bool supportsBulkDownload;
}

class LikedSongsController extends Notifier<LikedSongsState> {
  /// Sube al cambiar de usuario y con cada relectura: lo que llega de una
  /// carga anterior no se aplica.
  int _generation = 0;

  /// Sube **sólo** al cambiar de usuario. Una relectura no puede tirar la
  /// respuesta de un Download que estaba en vuelo, así que no sirve
  /// [_generation] para esto.
  int _sessionGeneration = 0;

  /// Cada [refreshHeader] sube éste: una respuesta vieja no pisa a una nueva.
  int _headerSequence = 0;

  @override
  LikedSongsState build() {
    ref.onDispose(_forgetSession);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      if (previous?.user?.id != next.user?.id) {
        _forgetSession();
        state = const LikedSongsState();
      }
    });
    return const LikedSongsState();
  }

  /// Olvida lo que era del usuario que se va. Corre también al invalidarse el
  /// provider (`ref.onDispose`): invalidar no crea un `Notifier` nuevo, y la
  /// invalidación de [SessionController] va antes del cambio de estado, así que
  /// el listener de arriba no lo ve. Las generaciones sólo suben.
  void _forgetSession() {
    _isRereadDeferred = false;
    _generation++;
    _sessionGeneration++;
  }

  /// Generación de sesión: quien va a esperar una respuesta del servidor la
  /// captura antes del `await` y la devuelve a [applyDownloadResult].
  int get sessionGeneration => _sessionGeneration;

  /// Pide todas las páginas. La primera sustituye a lo que hubiera y se pinta
  /// al llegar; las demás se añaden. Si una falla, se queda lo ya cargado y
  /// [LikedSongsState.error] lo dice. «Lo ya cargado» nunca es menos de lo que
  /// había antes de releer: si la relectura se corta en una página a partir de
  /// la segunda y llevaba menos filas que la lista anterior, vuelve la anterior
  /// entera.
  Future<void> reload() async {
    await _reloadPages();
    // Con otro `reload` en vuelo, lo atiende el último en terminar.
    if (ref.mounted && _isRereadDeferred && !state.isLoading) {
      _isRereadDeferred = false;
      unawaited(refreshInPlace());
    }
  }

  Future<void> _reloadPages() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      state = const LikedSongsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    final List<LikedTrackEntry> previousEntries = state.entries;
    state = LikedSongsState(
      entries: state.entries,
      hasLoaded: state.hasLoaded,
      isLoading: true,
      activeBulk: state.activeBulk,
      supportsBulkDownload: state.supportsBulkDownload,
    );
    String? cursor;
    bool isFirstPage = true;
    final PageCursorGuard cursorGuard = PageCursorGuard();
    do {
      final String? pageCursor = cursor;
      final ServerReadTicket ticket = _saves.beginServerRead();
      final LibrarySavesResult<LibraryPage<LikedTrackEntry>> result =
          await repository.likedTracks(baseUrl: baseUrl, cursor: pageCursor);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      switch (result) {
        case LibrarySavesFailure(:final code):
          final bool shouldRestorePrevious =
              !isFirstPage && previousEntries.length > state.entries.length;
          state = LikedSongsState(
            entries: shouldRestorePrevious ? previousEntries : state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
            activeBulk: state.activeBulk,
            supportsBulkDownload: state.supportsBulkDownload,
          );
          return;
        case LibrarySavesSuccess(:final value):
          ref
              .read(artworkStoreProvider.notifier)
              .mergeAll(artworksOfLikedTracks(value.items));
          _adoptLikes(value.items, ticket);
          final String? nextCursor = value.nextCursor;
          final bool isStuck =
              nextCursor != null && !cursorGuard.admits(nextCursor);
          cursor = isStuck ? null : nextCursor;
          final List<LikedTrackEntry> kept = isFirstPage
              ? const <LikedTrackEntry>[]
              : state.entries;
          state = LikedSongsState(
            entries: <LikedTrackEntry>[...kept, ...value.items],
            hasLoaded: true,
            isLoading: cursor != null,
            error: isStuck ? LibrarySavesErrorCode.invalidResponse : null,
            activeBulk: isFirstPage ? value.activeBulk : state.activeBulk,
            supportsBulkDownload: isFirstPage
                ? value.supportsBulkDownload
                : state.supportsBulkDownload,
          );
          isFirstPage = false;
      }
    } while (cursor != null);
  }

  /// Relectura **silenciosa** para el aviso de «loved» (R103): pide todas las
  /// páginas en local sin tocar [LikedSongsState.entries] y, al terminar, las
  /// sustituye de una vez. Con Liked abierta la lista no encoge ni salta el
  /// scroll mientras carga, que es lo que hacía [reload] a cada aviso.
  ///
  /// Si una página falla, o el cursor se atasca, se queda la lista anterior
  /// intacta y sin error visible: la próxima relectura lo arregla. Avisos
  /// seguidos se encadenan (una en vuelo y una pendiente, como
  /// [CoalescedReread]) en vez de cortarse: ninguna relectura queda sin
  /// terminar. Un cambio de usuario o un [reload] que empiece mientras tanto
  /// descartan la respuesta (cualquiera de los dos sube [_generation]).
  Future<void> refreshInPlace() => _silentReread.request();

  late final CoalescedReread _silentReread = CoalescedReread(_rereadInPlace);

  /// Un aviso llegó mientras un [reload] seguía en vuelo: [_rereadInPlace] no
  /// escribe entonces (el `reload` añade páginas sobre `state.entries` y se
  /// duplicarían filas, R112) y el `reload` la repite al terminar.
  bool _isRereadDeferred = false;

  /// Sube con cada [applyDownloadResult]: si cambia durante una relectura, lo
  /// que ésta trae es anterior a ese resultado y se vuelve a pedir (R113).
  int _downloadResultCount = 0;

  Future<void> _rereadInPlace() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    // Antes que `hasLoaded`: un aviso que llega durante el primer `reload`,
    // antes de su primera página, también se pospone (R117).
    if (state.isLoading) {
      _isRereadDeferred = true;
      return;
    }
    if (!state.hasLoaded) {
      return;
    }
    final int generation = _generation;
    final int downloadResultCount = _downloadResultCount;
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    final List<LikedTrackEntry> collected = <LikedTrackEntry>[];
    final PageCursorGuard cursorGuard = PageCursorGuard();
    ActiveBulk? activeBulk;
    bool supportsBulkDownload = false;
    String? cursor;
    bool isFirstPage = true;
    do {
      final ServerReadTicket ticket = _saves.beginServerRead();
      final LibrarySavesResult<LibraryPage<LikedTrackEntry>> result =
          await repository.likedTracks(baseUrl: baseUrl, cursor: cursor);
      if (!ref.mounted || generation != _generation) {
        return;
      }
      if (result is! LibrarySavesSuccess<LibraryPage<LikedTrackEntry>>) {
        return;
      }
      final LibraryPage<LikedTrackEntry> page = result.value;
      final String? nextCursor = page.nextCursor;
      if (nextCursor != null && !cursorGuard.admits(nextCursor)) {
        return;
      }
      _adoptLikes(page.items, ticket);
      if (isFirstPage) {
        activeBulk = page.activeBulk;
        supportsBulkDownload = page.supportsBulkDownload;
        isFirstPage = false;
      }
      collected.addAll(page.items);
      cursor = nextCursor;
    } while (cursor != null);
    if (state.isLoading) {
      _isRereadDeferred = true;
      return;
    }
    if (downloadResultCount != _downloadResultCount) {
      // Se descarta en vez de reaplicar los resultados: el servidor ya refleja
      // la descarga y la siguiente lectura la trae. `request()` en curso la
      // deja pendiente y se ejecuta una vez al terminar ésta.
      unawaited(_silentReread.request());
      return;
    }
    ref
        .read(artworkStoreProvider.notifier)
        .mergeAll(artworksOfLikedTracks(collected));
    state = LikedSongsState(
      entries: collected,
      hasLoaded: true,
      activeBulk: activeBulk,
      supportsBulkDownload: supportsBulkDownload,
    );
  }

  /// Relee sólo lo que la cabecera saca de la lista entera —`active_bulk` y
  /// `supports_bulk_download`, que el servidor repite en cada página— con una
  /// petición de una fila. No toca [LikedSongsState.entries], las páginas ni
  /// [_generation]: durante un «Download all» de miles de pistas la cabecera se
  /// relee cada pocos segundos y [reload] pediría toda la lista cada vez, además
  /// de cortar la relectura que estuviera en curso. Si una relectura completa
  /// empieza mientras tanto, la respuesta de ésta ya no se aplica.
  Future<void> refreshHeader() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final int sequence = ++_headerSequence;
    final LibrarySavesResult<LibraryPage<LikedTrackEntry>> result = await ref
        .read(librarySavesRepositoryProvider)
        .likedTracks(baseUrl: baseUrl, limit: 1);
    if (!ref.mounted ||
        generation != _generation ||
        sequence != _headerSequence) {
      return;
    }
    // Un fallo no se muestra: la cabecera conserva lo que tenía y el siguiente
    // cambio del almacén vuelve a intentarlo.
    if (result case LibrarySavesSuccess(:final value)) {
      state = LikedSongsState(
        entries: state.entries,
        hasLoaded: state.hasLoaded,
        isLoading: state.isLoading,
        error: state.error,
        activeBulk: value.activeBulk,
        supportsBulkDownload: value.supportsBulkDownload,
      );
    }
  }

  LibrarySavesController get _saves =>
      ref.read(librarySavesControllerProvider.notifier);

  /// Lo que el servidor dice de cada fila de la página pasa a
  /// `LibrarySavesController` (D-195): el override de un like quitado o dado
  /// desde otro dispositivo no puede ocultar o mostrar la fila hasta cerrar
  /// sesión.
  /// Estar en esta lista es un like por definición, como ya da por hecho la
  /// pantalla (`rowSaysLiked: true`), no lo que diga el `user_state` de la fila.
  void _adoptLikes(List<LikedTrackEntry> items, ServerReadTicket ticket) {
    _saves.adoptServerLiked(<String, bool>{
      for (final LikedTrackEntry entry in items) entry.row.track.id: true,
    }, ticket);
  }

  /// Pinta en **todas** las filas de [trackId] el estado que acaba de devolver
  /// `POST /me/downloads`, sin volver a pedir nada. Es el equivalente de Liked
  /// de `PlaylistsController.applyDownloadResult`.
  ///
  void applyDownloadResult(
    String trackId,
    RequestDownloadResponse response, {
    required int sessionGeneration,
  }) {
    if (sessionGeneration != _sessionGeneration) {
      return;
    }
    // Antes de la salida temprana: la pista puede estar sólo en una página que
    // una relectura en curso ya trae congelada (R116).
    _downloadResultCount++;
    if (!state.entries.any(
      (LikedTrackEntry entry) => entry.row.track.id == trackId,
    )) {
      return;
    }
    final Set<Permission> permissions = ref
        .read(sessionControllerProvider)
        .permissions;
    state = _withEntries(<LikedTrackEntry>[
      for (final LikedTrackEntry entry in state.entries)
        if (entry.row.track.id == trackId)
          LikedTrackEntry(
            addedAt: entry.addedAt,
            row: rowAfterDownload(entry.row, response, permissions),
          )
        else
          entry,
    ]);
  }

  LikedSongsState _withEntries(List<LikedTrackEntry> entries) {
    return LikedSongsState(
      entries: entries,
      hasLoaded: state.hasLoaded,
      isLoading: state.isLoading,
      error: state.error,
      activeBulk: state.activeBulk,
      supportsBulkDownload: state.supportsBulkDownload,
    );
  }
}

final NotifierProvider<LikedSongsController, LikedSongsState>
likedSongsControllerProvider =
    NotifierProvider<LikedSongsController, LikedSongsState>(
      LikedSongsController.new,
    );
