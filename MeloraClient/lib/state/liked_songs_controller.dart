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
/// Las descargas se ven en vivo (M10 C7, D-161 extendido): Download pinta la
/// fila al momento ([LikedSongsController.applyDownloadResult]) y la pantalla
/// abierta sondea mientras haya filas en curso. Como la lista va paginada, el
/// sondeo vuelve a pedir **sólo las páginas con filas vivas, con el cursor con
/// que se pidieron**, y actualiza únicamente las filas que ya tiene (por
/// `item_id`): altas y bajas se ven al reabrir.
///
/// Sin sesión no hay lista: se vacía al cambiar de usuario y ninguna respuesta
/// de la sesión anterior se aplica.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/active_bulk.dart' show ActiveBulk;
import '../data/api/downloads_responses.dart';
import '../data/api/library_saves_repository.dart';
import '../domain/track_list.dart';
import '../domain/user.dart';
import 'library_saves_controller.dart';
import 'server_catalog_controller.dart'
    show
        albumPollSchedulerProvider,
        pollBackoffDelay,
        kAlbumPollInterval,
        kLivePollInterval,
        rowAfterDownload,
        trackListItemFromResponse;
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

/// Dónde cayó una página en [LikedSongsState.entries] y con qué cursor se
/// pidió (`null` la primera): lo que hace falta para volver a pedirla sola.
typedef _LoadedPage = ({String? cursor, int start, int end});

/// Lo último que devolvió `POST /me/downloads` para una pista, con el número de
/// Download que lo produjo.
typedef _AppliedDownload = ({int epoch, RequestDownloadResponse response});

class LikedSongsController extends Notifier<LikedSongsState> {
  /// Sube al cambiar de usuario y con cada relectura: lo que llega de una
  /// carga anterior no se aplica.
  int _generation = 0;

  /// Sube **sólo** al cambiar de usuario. Una relectura no puede tirar la
  /// respuesta de un Download que estaba en vuelo, así que no sirve
  /// [_generation] para esto.
  int _sessionGeneration = 0;

  /// Las páginas de [LikedSongsState.entries], en orden; se rehace en cada
  /// relectura y mantiene el mismo largo que la lista.
  List<_LoadedPage> _pages = <_LoadedPage>[];

  /// Cuenta los Download aplicados. Un GET que salió antes de uno trae esa
  /// pista en su estado anterior: se le vuelve a aplicar el resultado en vez de
  /// dejar que la fila retroceda.
  int _downloadEpoch = 0;
  final Map<String, _AppliedDownload> _appliedDownloads =
      <String, _AppliedDownload>{};

  /// Filas vivas que el servidor ya no devolvió en su página (se quitó el like,
  /// o la lista se desplazó): nadie las va a completar y no cuentan para seguir
  /// sondeando. Se vacía al releer.
  final Set<String> _vanishedItemIds = <String>{};

  /// Pantallas de Liked abiertas. Sin ninguna no hay sondeo.
  int _watchers = 0;

  /// Con la app en segundo plano ningún tick hace red.
  bool _pollingPaused = false;

  /// El planificador inyectable no devuelve un `Timer` cancelable: "cancelar"
  /// es subir la generación, y un tick con una vieja se ignora al llegar.
  int _pollGeneration = 0;

  /// Generación del tick que espera ahora, o `null` si ninguno: sólo es válido
  /// mientras siga igual a [_pollGeneration] (cualquier otra subida lo invalida).
  int? _pendingPollTick;

  /// Cada [refreshHeader] sube éste: una respuesta vieja no pisa a una nueva.
  int _headerSequence = 0;
  int _consecutivePollErrors = 0;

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
  /// el listener de arriba no lo ve. Sin esto, las páginas de A quedaban contra
  /// una lista vacía y `attachPolling` hacía `sublist` fuera de rango. Las
  /// generaciones sólo suben. `_watchers` no se toca: es de las pantallas.
  void _forgetSession() {
    _generation++;
    _sessionGeneration++;
    _pollGeneration++;
    _pollingPaused = false;
    _consecutivePollErrors = 0;
    _pages = <_LoadedPage>[];
    _appliedDownloads.clear();
    _vanishedItemIds.clear();
  }

  /// Generación de sesión: quien va a esperar una respuesta del servidor la
  /// captura antes del `await` y la devuelve a [applyDownloadResult].
  int get sessionGeneration => _sessionGeneration;

  /// Pide todas las páginas. La primera sustituye a lo que hubiera y se pinta
  /// al llegar; las demás se añaden. Si una falla, se queda lo ya cargado y
  /// [LikedSongsState.error] lo dice. «Lo ya cargado» nunca es menos de lo que
  /// había antes de releer: si la relectura se corta en una página a partir de
  /// la segunda y llevaba menos filas que la lista anterior, vuelve la anterior
  /// entera (con sus páginas, que son las que sabe sondear).
  Future<void> reload() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    final int generation = ++_generation;
    if (baseUrl == null) {
      _pages = <_LoadedPage>[];
      state = const LikedSongsState(hasLoaded: true);
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    _vanishedItemIds.clear();
    final List<LikedTrackEntry> previousEntries = state.entries;
    final List<_LoadedPage> previousPages = _pages;
    final int epochAtStart = _downloadEpoch;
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
      final int epochWhenSent = _downloadEpoch;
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
          if (shouldRestorePrevious) {
            _pages = previousPages;
          }
          state = LikedSongsState(
            // Un Download aplicado durante la relectura no llegó a la lista
            // anterior: se le reaplica.
            entries: shouldRestorePrevious
                ? _withDownloadsSince(epochAtStart, previousEntries)
                : state.entries,
            hasLoaded: state.hasLoaded,
            error: code,
            activeBulk: state.activeBulk,
            supportsBulkDownload: state.supportsBulkDownload,
          );
          _scheduleNextPollIfNeeded();
          return;
        case LibrarySavesSuccess(:final value):
          _adoptLikes(value.items, ticket);
          final String? nextCursor = value.nextCursor;
          final bool isStuck =
              nextCursor != null && !cursorGuard.admits(nextCursor);
          cursor = isStuck ? null : nextCursor;
          final List<LikedTrackEntry> kept = isFirstPage
              ? const <LikedTrackEntry>[]
              : state.entries;
          final List<LikedTrackEntry> items = _withDownloadsSince(
            epochWhenSent,
            value.items,
          );
          _pages = <_LoadedPage>[
            if (!isFirstPage) ..._pages,
            (
              cursor: pageCursor,
              start: kept.length,
              end: kept.length + items.length,
            ),
          ];
          state = LikedSongsState(
            entries: <LikedTrackEntry>[...kept, ...items],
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
    _scheduleNextPollIfNeeded();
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
      // Sin canal, un lote que aparece ahora debe poner en marcha el sondeo de
      // las filas, como hacía la relectura completa.
      if (value.activeBulk != null && _pendingPollTick != _pollGeneration) {
        _scheduleNextPollIfNeeded();
      }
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
      for (final LikedTrackEntry entry in items)
        entry.row.track.id: true,
    }, ticket);
  }

  /// Pinta en **todas** las filas de [trackId] el estado que acaba de devolver
  /// `POST /me/downloads`, sin volver a pedir nada. Es el equivalente de Liked
  /// de `PlaylistsController.applyDownloadResult`.
  ///
  /// Sube la época de Download aunque la pista no esté (aún) en la lista: una
  /// relectura en vuelo puede traerla con el estado anterior.
  void applyDownloadResult(
    String trackId,
    RequestDownloadResponse response, {
    required int sessionGeneration,
  }) {
    if (sessionGeneration != _sessionGeneration) {
      return;
    }
    _downloadEpoch++;
    _appliedDownloads[trackId] = (epoch: _downloadEpoch, response: response);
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
    _scheduleNextPollIfNeeded();
  }

  /// A las filas de [items] cuya pista recibió un Download después de que
  /// saliera el GET (en la época [epochWhenSent]) se les reaplica ese resultado.
  List<LikedTrackEntry> _withDownloadsSince(
    int epochWhenSent,
    List<LikedTrackEntry> items,
  ) {
    if (_appliedDownloads.isEmpty) {
      return items;
    }
    final Set<Permission> permissions = ref
        .read(sessionControllerProvider)
        .permissions;
    return <LikedTrackEntry>[
      for (final LikedTrackEntry entry in items)
        if ((_appliedDownloads[entry.row.track.id]?.epoch ?? 0) > epochWhenSent)
          LikedTrackEntry(
            addedAt: entry.addedAt,
            row: rowAfterDownload(
              entry.row,
              _appliedDownloads[entry.row.track.id]!.response,
              permissions,
            ),
          )
        else
          entry,
    ];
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

  /// La llama la pantalla de Liked al abrirse. No pide nada por sí sola: si la
  /// lista cargada ya tiene filas vivas, arma el primer tick.
  void attachPolling() {
    if (_watchers == 0) {
      _consecutivePollErrors = 0;
    }
    _watchers++;
    // Una pantalla abriéndose prueba que hay algo en primer plano.
    _pollingPaused = false;
    _scheduleNextPollIfNeeded();
  }

  /// La llama la pantalla al cerrarse. Con la última, los ticks pendientes
  /// quedan invalidados.
  void detachPolling() {
    if (_watchers > 0) {
      _watchers--;
    }
    if (_watchers == 0) {
      _pollGeneration++;
    }
  }

  void pausePolling() {
    _pollingPaused = true;
    _pollGeneration++;
  }

  /// Al volver a primer plano el dato visible es viejo: se pide de inmediato y
  /// el propio GET decide si hace falta otro tick.
  void resumePolling() {
    if (!_pollingPaused) {
      return;
    }
    _pollingPaused = false;
    if (_watchers > 0 && _pagesToPoll().isNotEmpty) {
      unawaited(_pollLivePages());
    }
  }

  bool get _isPolling => _watchers > 0 && !_pollingPaused;

  List<_LoadedPage> _pagesWithLiveRows() {
    return <_LoadedPage>[
      for (final _LoadedPage page in _pages)
        if (hasLiveAcquisitionRows(<TrackListItem>[
          for (final LikedTrackEntry entry in state.entries.sublist(
            page.start,
            page.end,
          ))
            if (!_vanishedItemIds.contains(entry.row.itemId))
              trackListItemFromResponse(entry.row),
        ]))
          page,
    ];
  }

  /// Las páginas que el sondeo vuelve a pedir: las de filas vivas o, con un lote
  /// activo y ninguna fila viva todavía, la primera, que es la que avisa de que
  /// `active_bulk` cayó (mismo criterio que `PlaylistsController._hasLiveRows`).
  List<_LoadedPage> _pagesToPoll() {
    final List<_LoadedPage> live = _pagesWithLiveRows();
    if (live.isNotEmpty) {
      return live;
    }
    final bool hasActiveBulk = state.activeBulk?.state.isActive ?? false;
    return hasActiveBulk && _pages.isNotEmpty
        ? <_LoadedPage>[_pages.first]
        : const <_LoadedPage>[];
  }

  /// Sin filas vivas no hay temporizador; y nunca más de un tick vivo, porque
  /// [_schedulePollTick] invalida el anterior.
  void _scheduleNextPollIfNeeded() {
    if (!_isPolling || _pagesToPoll().isEmpty) {
      return;
    }
    final bool isRunning = _pagesWithLiveRows().any(
      (_LoadedPage page) => hasRunningAcquisitionRows(<TrackListItem>[
        for (final LikedTrackEntry entry in state.entries.sublist(
          page.start,
          page.end,
        ))
          if (!_vanishedItemIds.contains(entry.row.itemId))
            trackListItemFromResponse(entry.row),
      ]),
    );
    _schedulePollTick(isRunning ? kLivePollInterval : kAlbumPollInterval);
  }

  /// Tras un fallo sólo se reprograma si la última foto conocida seguía viva (un
  /// error de lectura no resucita un sondeo ya parado), con espaciado creciente.
  void _scheduleNextPollAfterError() {
    if (!_isPolling || _pagesToPoll().isEmpty) {
      return;
    }
    _consecutivePollErrors++;
    _schedulePollTick(pollBackoffDelay(_consecutivePollErrors));
  }

  void _schedulePollTick(Duration delay) {
    _pollGeneration++;
    final int tickGeneration = _pollGeneration;
    _pendingPollTick = tickGeneration;
    ref.read(albumPollSchedulerProvider)(
      delay,
      () => _onPollTick(tickGeneration),
    );
  }

  void _onPollTick(int tickGeneration) {
    if (tickGeneration == _pendingPollTick) {
      _pendingPollTick = null;
    }
    if (!ref.mounted || tickGeneration != _pollGeneration || !_isPolling) {
      return;
    }
    unawaited(_pollLivePages());
  }

  /// Vuelve a pedir, una a una, las páginas con filas vivas. Una respuesta de
  /// una relectura o sesión anterior no se aplica; la que salió antes de un
  /// Download se corrige con el resultado de éste.
  ///
  /// No sondea durante una relectura: `_pages` se rehace con la primera página
  /// y un sondeo que hubiera salido con las páginas de la apertura anterior
  /// volvería con rangos que ya no corresponden a la lista (`RangeError` o
  /// filas marcadas como desaparecidas sin estarlo). La relectura rearma el
  /// sondeo al terminar, y uno que ya estuviera en vuelo cuando empezó se
  /// descarta por la generación.
  ///
  /// Una excepción tras un `await` no puede dejar morir la cadena de ticks (como
  /// el sondeo de playlists): se informa y se reprograma con espera creciente.
  Future<void> _pollLivePages() async {
    try {
      await _requestLivePages();
    } on Object catch (error, stackTrace) {
      FlutterError.reportError(
        FlutterErrorDetails(
          exception: error,
          stack: stackTrace,
          library: 'liked_songs_controller',
          context: ErrorDescription('while polling Liked Songs'),
        ),
      );
      if (ref.mounted && _isPolling) {
        _consecutivePollErrors++;
        _schedulePollTick(pollBackoffDelay(_consecutivePollErrors));
      }
    }
  }

  Future<void> _requestLivePages() async {
    final String? baseUrl = ref.read(sessionControllerProvider).server?.url;
    if (baseUrl == null || state.isLoading) {
      return;
    }
    final LibrarySavesRepository repository = ref.read(
      librarySavesRepositoryProvider,
    );
    final int generation = _generation;
    for (final _LoadedPage page in _pagesToPoll()) {
      final int epochWhenSent = _downloadEpoch;
      final ServerReadTicket ticket = _saves.beginServerRead();
      final LibrarySavesResult<LibraryPage<LikedTrackEntry>> result =
          await repository.likedTracks(baseUrl: baseUrl, cursor: page.cursor);
      if (!ref.mounted || generation != _generation) {
        // La relectura que la invalidó rearma el sondeo al terminar.
        return;
      }
      switch (result) {
        case LibrarySavesFailure():
          // Ningún fallo corta el sondeo para siempre (como en playlists, donde
          // sólo `notFound` es final y Liked no tiene ese caso): un 403 puntual
          // no debe dejar la fila en «Queued».
          _scheduleNextPollAfterError();
          return;
        case LibrarySavesSuccess(:final value):
          _adoptLikes(value.items, ticket);
          _refreshPage(
            page,
            _withDownloadsSince(epochWhenSent, value.items),
            // Todas las páginas repiten `active_bulk`; la ausencia en la
            // primera significa que el lote terminó.
            firstPageBulk: page.cursor == null ? value.activeBulk : null,
            firstPageSupportsBulk: value.supportsBulkDownload,
            isFirstPage: page.cursor == null,
          );
      }
    }
    _consecutivePollErrors = 0;
    _scheduleNextPollIfNeeded();
  }

  /// Sustituye, por `item_id`, las filas que ya había en [page]: ni reordena ni
  /// añade. Una fila que el servidor ya no devuelve se anota en
  /// [_vanishedItemIds].
  void _refreshPage(
    _LoadedPage page,
    List<LikedTrackEntry> fresh, {
    required ActiveBulk? firstPageBulk,
    required bool firstPageSupportsBulk,
    required bool isFirstPage,
  }) {
    final Map<String, LikedTrackEntry> freshByItemId =
        <String, LikedTrackEntry>{
          for (final LikedTrackEntry entry in fresh) entry.row.itemId: entry,
        };
    final List<LikedTrackEntry> entries = List<LikedTrackEntry>.of(
      state.entries,
    );
    for (int index = page.start; index < page.end; index++) {
      final LikedTrackEntry current = entries[index];
      final LikedTrackEntry? updated = freshByItemId[current.row.itemId];
      if (updated == null) {
        _vanishedItemIds.add(current.row.itemId);
      } else {
        entries[index] = LikedTrackEntry(
          addedAt: current.addedAt,
          row: updated.row,
        );
      }
    }
    state = LikedSongsState(
      entries: entries,
      hasLoaded: state.hasLoaded,
      isLoading: state.isLoading,
      error: state.error,
      activeBulk: isFirstPage ? firstPageBulk : state.activeBulk,
      supportsBulkDownload: isFirstPage
          ? firstPageSupportsBulk
          : state.supportsBulkDownload,
    );
  }
}

final NotifierProvider<LikedSongsController, LikedSongsState>
likedSongsControllerProvider =
    NotifierProvider<LikedSongsController, LikedSongsState>(
      LikedSongsController.new,
    );
