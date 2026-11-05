/// Controlador de las playlists del usuario, respaldado por el servidor
/// (M9 C3, `m9-playlists.md` §2.2.3 y §2.4). Sustituye a las playlists de
/// atrezo de `library_controller.dart`.
///
/// - **Recarga al abrir** (D-182): [PlaylistsController.reload] y
///   [PlaylistsController.openDetail] piden al servidor cada vez.
/// - **Optimista con vuelta atrás**: quitar, mover, editar y borrar cambian el
///   estado al momento; si el servidor falla se restaura lo anterior y se
///   recarga lo que el servidor tenga.
/// - **Adopta la revisión de cada respuesta de escritura**: sin eso, arrastrar
///   y luego guardar mandaría un `If-Match` viejo y daría un conflicto falso.
/// - **409 de revisión**: se sube [PlaylistsState.conflictCount], el controlador avisa con un
///   toast (una vez por evento, haya o no pantalla montada) y se recarga; nunca se reintenta solo.
/// - **409 `track_already_present`** no se trata aquí: se devuelve al
///   llamador, que decide si repite con `allowDuplicate`.
/// - Sin sesión no hay estado: se vacía al cerrarla y las respuestas en vuelo
///   de la sesión anterior no entran (generación, como `history_controller`).
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/downloads_responses.dart';
import '../data/api/playlists_repository.dart';
import '../data/api/response_artworks.dart';
import 'artwork_store.dart';
import '../domain/session.dart';
import '../domain/user.dart';
import '../ui/strings/app_strings.dart';
import 'server_catalog_controller.dart' show rowAfterDownload;
import 'library_saves_controller.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

/// Detalle cargado de una playlist, con la revisión que se mandará en
/// `If-Match`.
class PlaylistDetailState {
  const PlaylistDetailState({
    this.detail,
    this.revision,
    this.isLoading = false,
    this.error,
  });

  final PlaylistDetail? detail;

  /// Última revisión que el servidor anunció para esta playlist.
  final int? revision;
  final bool isLoading;
  final PlaylistsErrorCode? error;

  PlaylistDetailState copyWith({
    PlaylistDetail? detail,
    int? revision,
    bool? isLoading,
    PlaylistsErrorCode? error,
    bool clearError = false,
  }) {
    return PlaylistDetailState(
      detail: detail ?? this.detail,
      revision: revision ?? this.revision,
      isLoading: isLoading ?? this.isLoading,
      error: clearError ? null : (error ?? this.error),
    );
  }
}

class PlaylistsState {
  const PlaylistsState({
    this.playlists = const <PlaylistSummary>[],
    this.details = const <String, PlaylistDetailState>{},
    this.isLoading = false,
    this.hasLoaded = false,
    this.error,
    this.conflictCount = 0,
    this.lastConflictPlaylistId,
    this.deletedIds = const <String>{},
  });

  /// Resúmenes en el orden del servidor («recientes»).
  final List<PlaylistSummary> playlists;
  final Map<String, PlaylistDetailState> details;
  final bool isLoading;

  /// Distingue «cargando por primera vez» de «sin playlists».
  final bool hasLoaded;
  final PlaylistsErrorCode? error;

  /// Cuántos 409 de revisión ha habido. Sólo sube: nadie tiene que bajarlo.
  final int conflictCount;

  /// Playlist del último 409. Junto a [conflictCount] (global) dice **cuál**
  /// cambió en otro sitio: un editor sólo debe reaccionar al suyo.
  final String? lastConflictPlaylistId;

  /// Borradas en esta sesión: su pantalla dice «no existe» sin esperar a que
  /// la lista se recargue. No se deduce de la ausencia en [playlists], que puede
  /// estar desfasada (una playlist de otro dispositivo sigue siendo válida).
  final Set<String> deletedIds;

  PlaylistsState copyWith({
    List<PlaylistSummary>? playlists,
    Map<String, PlaylistDetailState>? details,
    bool? isLoading,
    bool? hasLoaded,
    PlaylistsErrorCode? error,
    bool clearError = false,
    int? conflictCount,
    String? lastConflictPlaylistId,
    Set<String>? deletedIds,
  }) {
    return PlaylistsState(
      playlists: playlists ?? this.playlists,
      details: details ?? this.details,
      isLoading: isLoading ?? this.isLoading,
      hasLoaded: hasLoaded ?? this.hasLoaded,
      error: clearError ? null : (error ?? this.error),
      conflictCount: conflictCount ?? this.conflictCount,
      lastConflictPlaylistId:
          lastConflictPlaylistId ?? this.lastConflictPlaylistId,
      deletedIds: deletedIds ?? this.deletedIds,
    );
  }
}

/// Cuántas veces se reintenta el GET de recarga tras un fallo si otra escritura
/// lo descarta, antes de rendirse y restaurar.
const int _maxDetailFetches = 3;

enum _DetailFetch { applied, discarded, failed }

class _WriteFailure {
  const _WriteFailure({
    required this.before,
    required this.reloadList,
    this.hasLaterSuccess = false,
  });

  final PlaylistsState before;
  final bool reloadList;

  /// Otra escritura de la misma fila salió bien después del fallo: restaurar
  /// `before` la desharía.
  final bool hasLaterSuccess;
}

class PlaylistsController extends Notifier<PlaylistsState> {
  /// Sube al cerrar sesión: una respuesta de otro usuario nunca entra.
  int _generation = 0;
  final Map<String, Future<void>> _writeChains = <String, Future<void>>{};

  /// Sube cuando una escritura de la playlist se encola y cuando termina. Un
  /// GET que salió antes de un cambio así trae un estado viejo y se descarta.
  final Map<String, int> _writeEpochs = <String, int>{};
  final Map<String, int> _pendingWrites = <String, int>{};

  /// Escrituras fallidas cuya recarga espera a que la cola de la playlist
  /// se vacíe: recargar a mitad pisaría las optimistas que aún están en cola.
  final Map<String, _WriteFailure> _failures = <String, _WriteFailure>{};

  /// Playlists con un 409 cuyo GET aún no ha corrido: la revisión local es
  /// vieja y las escrituras con `If-Match` no salen (nunca se reintenta solo).
  final Set<String> _unresolvedConflicts = <String>{};

  /// Playlists sin detalle cuyo GET se descartó mientras había escrituras en
  /// cola: se vuelven a pedir al vaciarse la fila.
  final Set<String> _refetchOnDrain = <String>{};

  /// Playlists con detalle cerrado que tuvieron algún éxito de ítem: al
  /// vaciarse la fila se relee la lista (una vez por vaciado) para que su
  /// mosaico se actualice.
  final Set<String> _reloadListOnDrain = <String>{};

  @override
  PlaylistsState build() {
    ref.onDispose(_forgetSession);
    ref.listen<SessionState>(sessionControllerProvider, (
      SessionState? previous,
      SessionState next,
    ) {
      final bool wasAuthenticated =
          previous?.phase == ConnectionPhase.authenticated;
      final bool isAuthenticated = next.phase == ConnectionPhase.authenticated;
      if (wasAuthenticated && !isAuthenticated) {
        _forgetSession();
        state = const PlaylistsState();
      } else if (!wasAuthenticated && isAuthenticated) {
        unawaited(reload());
      }
    });
    if (ref.read(sessionControllerProvider).phase ==
        ConnectionPhase.authenticated) {
      // No se puede cambiar el estado durante build.
      Future<void>.microtask(reload);
    }
    return const PlaylistsState();
  }

  /// Olvida lo que era del usuario que se va. Corre también al invalidarse el
  /// provider (`ref.onDispose`): invalidar no crea un `Notifier` nuevo, y la
  /// invalidación de [SessionController] va antes del cambio de estado, así que
  /// el listener no lo ve. La generación sólo sube. Las colas de escritura
  /// (`_writeChains`, `_pendingWrites`, `_writeEpochs`) no se vacían: las
  /// escrituras en vuelo restan de `_pendingWrites` al terminar y la
  /// generación ya las deja sin efecto.
  void _forgetSession() {
    _generation++;
    _failures.clear();
    _unresolvedConflicts.clear();
    _refetchOnDrain.clear();
    _reloadListOnDrain.clear();
  }

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;
  PlaylistsRepository get _repository => ref.read(playlistsRepositoryProvider);

  /// Resumen de [playlistId] en la lista, o `null`.
  PlaylistSummary? summaryOf(String playlistId) {
    for (final PlaylistSummary summary in state.playlists) {
      if (summary.id == playlistId) {
        return summary;
      }
    }
    return null;
  }

  /// Vuelve a pedir la lista. Si falla, lo cargado se queda.
  Future<void> reload() async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _generation;
    final Map<String, int> epochsWhenSent = Map<String, int>.of(_writeEpochs);
    state = state.copyWith(isLoading: true, clearError: true);
    final PlaylistsResult<List<PlaylistSummary>> result = await _repository
        .list(baseUrl: baseUrl);
    if (!_isCurrent(generation)) {
      return;
    }
    switch (result) {
      case PlaylistsSuccess(:final value):
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfPlaylistSummaries(value));
        state = state.copyWith(
          playlists: <PlaylistSummary>[
            for (final PlaylistSummary listed in value)
              if (state.deletedIds.contains(listed.id))
                ...const <PlaylistSummary>[]
              else if (_hasWrittenSince(epochsWhenSent, listed.id))
                summaryOf(listed.id) ?? listed
              else
                listed,
          ],
          isLoading: false,
          hasLoaded: true,
        );
      case PlaylistsFailure(:final code):
        state = state.copyWith(isLoading: false, error: code);
    }
  }

  /// Pide el detalle al abrir la playlist (D-182). Un error no borra lo ya
  /// cargado; un 404 sí lo marca para que la pantalla diga que ya no existe.
  Future<void> openDetail(String playlistId) async {
    await _fetchDetail(playlistId);
  }

  /// Generación de sesión de este controlador: quien va a esperar una respuesta
  /// del servidor la captura antes del `await` y la devuelve a
  /// [applyDownloadResult], para que la respuesta de un usuario no se pinte en
  /// los detalles de otro.
  int get sessionGeneration => _generation;

  /// Si [generation], capturada con [sessionGeneration], sigue siendo la de la
  /// sesión actual.
  bool isSessionCurrent(int generation) => _isCurrent(generation);

  /// Pinta en **todas** las filas de [trackId] de **todos** los detalles
  /// cargados el estado que acaba de devolver `POST /me/downloads`, sin volver
  /// a pedir nada. Es el equivalente de playlist de
  /// `ServerCatalogController.applyDownloadResult`: sin esto la fila se
  /// quedaba en su primer estado hasta salir y volver a entrar.
  ///
  /// La misma pista puede estar dos veces en una playlist (D-175) y en varias:
  /// se recorren todas las entradas, no la primera. Cada playlist tocada sube su
  /// época de escrituras, para que un GET enviado antes del Download y
  /// respondido después no devuelva la fila a su estado anterior.
  void applyDownloadResult(
    String trackId,
    RequestDownloadResponse response, {
    required int sessionGeneration,
  }) {
    if (!_isCurrent(sessionGeneration)) {
      return;
    }
    final Set<Permission> permissions = ref
        .read(sessionControllerProvider)
        .permissions;
    final Map<String, PlaylistDetailState> details =
        <String, PlaylistDetailState>{...state.details};
    final List<String> touched = <String>[];
    state.details.forEach((String playlistId, PlaylistDetailState loaded) {
      final PlaylistDetail? detail = loaded.detail;
      if (detail == null ||
          !detail.items.any(
            (PlaylistEntry entry) => entry.row.track.id == trackId,
          )) {
        return;
      }
      details[playlistId] = loaded.copyWith(
        detail: detail.copyWith(
          items: <PlaylistEntry>[
            for (final PlaylistEntry entry in detail.items)
              entry.row.track.id == trackId
                  ? PlaylistEntry(
                      itemId: entry.itemId,
                      addedAt: entry.addedAt,
                      row: rowAfterDownload(entry.row, response, permissions),
                    )
                  : entry,
          ],
        ),
      );
      touched.add(playlistId);
    });
    if (touched.isEmpty) {
      return;
    }
    touched.forEach(_noteWrite);
    state = state.copyWith(details: details);
  }

  /// [onlyWhenIdle] (la recuperación) descarta la respuesta si hay escrituras
  /// en cola: aplicarla pisaría sus cambios optimistas.
  Future<_DetailFetch> _fetchDetail(
    String playlistId, {
    bool onlyWhenIdle = false,
  }) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return _DetailFetch.failed;
    }
    final int generation = _generation;
    final Map<String, int> epochsWhenSent = Map<String, int>.of(_writeEpochs);
    final ServerReadTicket likesTicket = ref
        .read(librarySavesControllerProvider.notifier)
        .beginServerRead();
    _setDetail(
      playlistId,
      (PlaylistDetailState current) =>
          current.copyWith(isLoading: true, clearError: true),
    );
    final PlaylistsResult<PlaylistDetail> result = await _repository.get(
      baseUrl: baseUrl,
      playlistId: playlistId,
    );
    if (!_isCurrent(generation)) {
      return _DetailFetch.discarded;
    }
    if (_hasWrittenSince(epochsWhenSent, playlistId) ||
        (onlyWhenIdle && _hasPendingWrites(playlistId))) {
      // Salió antes de que una escritura se encolara o terminara: lo que trae
      // (ítems y revisión) ya está viejo.
      _setDetail(
        playlistId,
        (PlaylistDetailState current) => current.copyWith(isLoading: false),
      );
      // Con escrituras en cola el detalle pedido se pierde aunque ya hubiera
      // otro cargado (p. ej. el refresco tras añadir): se pide al vaciar.
      if (_hasPendingWrites(playlistId)) {
        _refetchOnDrain.add(playlistId);
        return _DetailFetch.discarded;
      }
      if (state.details[playlistId]?.detail != null) {
        return _DetailFetch.discarded;
      }
      // Sin detalle la pantalla sigue cargando: hay que volver a pedirlo.
      return _fetchDetail(playlistId, onlyWhenIdle: onlyWhenIdle);
    }
    switch (result) {
      case PlaylistsSuccess(:final value, :final revision):
        ref
            .read(artworkStoreProvider.notifier)
            .mergeAll(artworksOfPlaylistDetail(value));
        // D-195: el like de cada fila lo manda el servidor sobre un override
        // viejo.
        ref
            .read(librarySavesControllerProvider.notifier)
            .adoptServerLiked(<String, bool>{
              for (final PlaylistEntry entry in value.items)
                entry.row.track.id: entry.row.userState.isLiked,
            }, likesTicket);
        _setDetail(
          playlistId,
          (PlaylistDetailState current) => PlaylistDetailState(
            detail: value,
            revision: revision ?? value.summary.revision,
          ),
        );
        _replaceSummary(value.summary);
        return _DetailFetch.applied;
      case PlaylistsFailure(:final code):
        _setDetail(
          playlistId,
          (PlaylistDetailState current) =>
              current.copyWith(isLoading: false, error: code),
        );
        return _DetailFetch.failed;
    }
  }

  /// Crea una playlist, con [initialTrackId] dentro si se da («New playlist»
  /// de la hoja). El resultado vuelve al llamador para navegar o avisar.
  Future<PlaylistsResult<PlaylistSummary>> create({
    required String name,
    String? description,
    String? initialTrackId,
  }) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return const PlaylistsFailure<PlaylistSummary>(
        PlaylistsErrorCode.network,
      );
    }
    final int generation = _generation;
    final PlaylistsResult<PlaylistSummary> result = await _repository.create(
      baseUrl: baseUrl,
      name: name,
      description: description,
      initialTrackId: initialTrackId,
    );
    if (_isCurrent(generation) && result is PlaylistsSuccess<PlaylistSummary>) {
      _adoptCreated(result.value);
    }
    return result;
  }

  /// «Save as playlist» de un mix (m23c §6). La lista de la Biblioteca recibe
  /// la copia por el mismo camino que [create]; un reintento con la misma
  /// clave devuelve una playlist que ya puede estar en la lista y no se
  /// duplica.
  Future<PlaylistsResult<PlaylistSummary>> saveMixAsPlaylist({
    required String mixId,
    required int mixGeneration,
    required String localDate,
    required String idempotencyKey,
  }) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return const PlaylistsFailure<PlaylistSummary>(
        PlaylistsErrorCode.network,
      );
    }
    final int generation = _generation;
    final PlaylistsResult<PlaylistSummary> result = await _repository
        .saveMixAsPlaylist(
          baseUrl: baseUrl,
          mixId: mixId,
          generation: mixGeneration,
          localDate: localDate,
          idempotencyKey: idempotencyKey,
        );
    if (!_isCurrent(generation)) {
      return const PlaylistsFailure<PlaylistSummary>(
        PlaylistsErrorCode.sessionChanged,
      );
    }
    if (result is PlaylistsSuccess<PlaylistSummary>) {
      _adoptCreated(result.value);
    }
    return result;
  }

  void _adoptCreated(PlaylistSummary created) {
    ref
        .read(artworkStoreProvider.notifier)
        .mergeAll(artworksOfPlaylistSummaries(<PlaylistSummary>[created]));
    state = state.copyWith(
      playlists: <PlaylistSummary>[
        created,
        for (final PlaylistSummary known in state.playlists)
          if (known.id != created.id) known,
      ],
    );
    // El contador «Playlists N» del hub sale del resumen del servidor.
    unawaited(
      ref.read(librarySavesControllerProvider.notifier).reloadSummary(),
    );
  }

  /// El «Save» del editor: [name] y [description] (`(value: null)` la borra).
  /// Devuelve `null` si salió bien, o el código del fallo.
  Future<PlaylistsErrorCode?> update(
    String playlistId, {
    String? name,
    ({String? value})? description,
  }) async {
    if (name == null && description == null) {
      // El servidor rechaza un PATCH vacío (422): no hay nada que guardar.
      return null;
    }
    final String? baseUrl = _baseUrl;
    final int? revisionWhenQueued = _revisionOf(playlistId);
    if (baseUrl == null || revisionWhenQueued == null) {
      return PlaylistsErrorCode.network;
    }
    final PlaylistsState before = state;
    _applyOptimistic(playlistId, (PlaylistDetail detail) {
      final PlaylistSummary summary = detail.summary;
      return detail.copyWith(
        summary: summary.copyWith(name: name, description: description),
      );
    });
    final int generation = _generation;
    return _enqueueWrite<PlaylistsErrorCode?>(playlistId, () async {
      if (!_isCurrent(generation)) {
        return null;
      }
      if (_unresolvedConflicts.contains(playlistId)) {
        return PlaylistsErrorCode.revisionConflict;
      }
      final PlaylistsResult<PlaylistSummary> result = await _repository.update(
        baseUrl: baseUrl,
        playlistId: playlistId,
        ifMatchRevision: _revisionOf(playlistId) ?? revisionWhenQueued,
        name: name,
        description: description,
      );
      if (!_isCurrent(generation)) {
        return null;
      }
      _noteWrite(playlistId);
      switch (result) {
        case PlaylistsSuccess(:final value, :final revision):
          _noteSuccess(playlistId);
          ref
              .read(artworkStoreProvider.notifier)
              .mergeAll(artworksOfPlaylistSummaries(<PlaylistSummary>[value]));
          _replaceSummary(value);
          _adoptRevision(playlistId, revision ?? value.revision);
          return null;
        case PlaylistsFailure(:final code):
          return _failWrite(before, playlistId, code);
      }
    });
  }

  /// Borra la playlist (borrado blando en el servidor). Optimista: sale de la
  /// lista al momento y vuelve si el servidor falla.
  Future<PlaylistsErrorCode?> delete(String playlistId) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return PlaylistsErrorCode.network;
    }
    final PlaylistsState before = state;
    state = state.copyWith(
      deletedIds: <String>{...state.deletedIds, playlistId},
      playlists: <PlaylistSummary>[
        for (final PlaylistSummary summary in state.playlists)
          if (summary.id != playlistId) summary,
      ],
      details: <String, PlaylistDetailState>{
        for (final MapEntry<String, PlaylistDetailState> entry
            in state.details.entries)
          if (entry.key != playlistId) entry.key: entry.value,
      },
    );
    final int generation = _generation;
    final PlaylistsResult<void> result = await _repository.delete(
      baseUrl: baseUrl,
      playlistId: playlistId,
    );
    if (!_isCurrent(generation)) {
      return null;
    }
    switch (result) {
      case PlaylistsSuccess():
        unawaited(
          ref.read(librarySavesControllerProvider.notifier).reloadSummary(),
        );
        return null;
      case PlaylistsFailure(:final code):
        // Una 404 significa que ya no estaba: el estado optimista es el bueno,
        // y el contador del resumen también cambia.
        if (code == PlaylistsErrorCode.notFound) {
          unawaited(
            ref.read(librarySavesControllerProvider.notifier).reloadSummary(),
          );
          return code;
        }
        await _rollBack(before, playlistId, code);
        return code;
    }
  }

  /// Añade [trackId] al final. No es optimista: la posición y el `item_id` los
  /// pone el servidor. Con la pista ya presente devuelve
  /// [PlaylistsErrorCode.trackAlreadyPresent] sin tocar nada.
  Future<PlaylistsResult<PlaylistItemAdded>> addItem(
    String playlistId,
    String trackId, {
    bool allowDuplicate = false,
  }) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return const PlaylistsFailure<PlaylistItemAdded>(
        PlaylistsErrorCode.network,
      );
    }
    final PlaylistsState before = state;
    final int generation = _generation;
    return _enqueueWrite<
      PlaylistsResult<PlaylistItemAdded>
    >(playlistId, () async {
      if (!_isCurrent(generation)) {
        return const PlaylistsFailure<PlaylistItemAdded>(
          PlaylistsErrorCode.sessionChanged,
        );
      }
      // Sin `If-Match`: añadir no depende de la posición y la revisión local
      // puede venir de un detalle viejo (m9-playlists.md §2.2.3).
      final PlaylistsResult<PlaylistItemAdded> result = await _repository
          .addItem(
            baseUrl: baseUrl,
            playlistId: playlistId,
            trackId: trackId,
            allowDuplicate: allowDuplicate,
          );
      if (!_isCurrent(generation)) {
        // La UI de la sesión siguiente no debe anunciar el resultado de ésta.
        return const PlaylistsFailure<PlaylistItemAdded>(
          PlaylistsErrorCode.sessionChanged,
        );
      }
      _noteWrite(playlistId);
      switch (result) {
        case PlaylistsSuccess(:final revision):
          _noteSuccess(playlistId);
          _adoptRevision(playlistId, revision);
          final PlaylistSummary? summary = summaryOf(playlistId);
          if (summary != null) {
            _replaceSummary(_withTrackCount(summary, summary.trackCount + 1));
          }
          // El detalle cargado ya no refleja el servidor: se recarga si estaba
          // abierto en alguna pantalla. Espera al vaciado de la fila para no
          // pisar los cambios optimistas de las escrituras que siguen en cola.
          _refreshOnDrain(playlistId);
        case PlaylistsFailure(:final code):
          if (code == PlaylistsErrorCode.revisionConflict) {
            _noteConflict(playlistId, before);
          }
      }
      return result;
    });
  }

  /// Quita **ese** ítem (no todas las apariciones de la pista).
  Future<PlaylistsErrorCode?> removeItem(
    String playlistId,
    String itemId,
  ) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return PlaylistsErrorCode.network;
    }
    final PlaylistsState before = state;
    _applyOptimistic(playlistId, (PlaylistDetail detail) {
      final PlaylistDetail edited = _editedRows(detail, removedId: itemId);
      // Quitar un hueco baja también «N pending»; `before` lo restaura si se
      // revierte.
      final int removedGaps =
          detail.unresolvedItems.length - edited.unresolvedItems.length;
      return edited.copyWith(
        summary: _withTrackCount(detail.summary, edited.items.length).copyWith(
          unresolvedCount: (detail.summary.unresolvedCount - removedGaps).clamp(
            0,
            detail.summary.unresolvedCount,
          ),
        ),
      );
    });
    final int generation = _generation;
    return _enqueueWrite<PlaylistsErrorCode?>(playlistId, () async {
      if (!_isCurrent(generation)) {
        return null;
      }
      // Sin `If-Match`: el ítem se identifica por su id estable.
      final PlaylistsResult<void> result = await _repository.removeItem(
        baseUrl: baseUrl,
        playlistId: playlistId,
        itemId: itemId,
      );
      if (!_isCurrent(generation)) {
        return null;
      }
      _noteWrite(playlistId);
      switch (result) {
        case PlaylistsSuccess(:final revision):
          _noteSuccess(playlistId);
          _adoptRevision(playlistId, revision);
          _refreshOnDrain(playlistId);
          return null;
        case PlaylistsFailure(:final code):
          return _failWrite(before, playlistId, code);
      }
    });
  }

  /// Mueve el ítem a [toIndex] (posición final, 0-based).
  Future<PlaylistsErrorCode?> moveItem(
    String playlistId,
    String itemId,
    int toIndex,
  ) async {
    final String? baseUrl = _baseUrl;
    final int? revisionWhenQueued = _revisionOf(playlistId);
    if (baseUrl == null || revisionWhenQueued == null) {
      return PlaylistsErrorCode.network;
    }
    final PlaylistsState before = state;
    _applyOptimistic(
      playlistId,
      (PlaylistDetail detail) =>
          _editedRows(detail, movedId: itemId, toIndex: toIndex),
    );
    final int generation = _generation;
    return _enqueueWrite<PlaylistsErrorCode?>(playlistId, () async {
      if (!_isCurrent(generation)) {
        return null;
      }
      if (_unresolvedConflicts.contains(playlistId)) {
        return PlaylistsErrorCode.revisionConflict;
      }
      final PlaylistsResult<void> result = await _repository.moveItem(
        baseUrl: baseUrl,
        playlistId: playlistId,
        itemId: itemId,
        toIndex: toIndex,
        ifMatchRevision: _revisionOf(playlistId) ?? revisionWhenQueued,
      );
      if (!_isCurrent(generation)) {
        return null;
      }
      _noteWrite(playlistId);
      switch (result) {
        case PlaylistsSuccess(:final revision):
          _noteSuccess(playlistId);
          _adoptRevision(playlistId, revision);
          _refreshOnDrain(playlistId);
          return null;
        case PlaylistsFailure(:final code):
          return _failWrite(before, playlistId, code);
      }
    });
  }

  /// Tras un éxito de ítem, anota qué se releerá al vaciarse la fila: el
  /// detalle si está abierto, la lista si no (el mosaico sale de ella).
  void _refreshOnDrain(String playlistId) {
    if (state.details.containsKey(playlistId)) {
      _refetchOnDrain.add(playlistId);
    } else {
      _reloadListOnDrain.add(playlistId);
    }
  }

  /// Serializa las escrituras de una playlist: cada una lee la revisión al
  /// empezar, cuando la anterior ya adoptó la suya. Sin esto, dos escrituras
  /// seguidas salen con el mismo `If-Match` y la segunda recibe un 409 falso.
  Future<T> _enqueueWrite<T>(String playlistId, Future<T> Function() write) {
    _noteWrite(playlistId);
    _pendingWrites[playlistId] = (_pendingWrites[playlistId] ?? 0) + 1;
    final Future<void> previous =
        _writeChains[playlistId] ?? Future<void>.value();
    final Completer<T> outcome = Completer<T>();
    // El llamador recibe el resultado en cuanto llega; la recuperación sólo
    // retiene la fila, no a quien escribió.
    _writeChains[playlistId] = previous.then((_) async {
      try {
        outcome.complete(await write());
      } catch (error, stackTrace) {
        outcome.completeError(error, stackTrace);
      }
      final int remaining = _pendingWrites[playlistId]! - 1;
      _pendingWrites[playlistId] = remaining;
      if (remaining == 0) {
        try {
          await _recoverFromFailures(playlistId);
        } catch (error) {
          // Sin datos del error: puede traer rutas o ids del servidor.
          debugPrint('playlists: recuperación fallida (${error.runtimeType})');
        }
      }
    });
    return outcome.future;
  }

  void _noteWrite(String playlistId) {
    _writeEpochs[playlistId] = (_writeEpochs[playlistId] ?? 0) + 1;
  }

  bool _hasWrittenSince(Map<String, int> epochsWhenSent, String playlistId) {
    return (_writeEpochs[playlistId] ?? 0) != (epochsWhenSent[playlistId] ?? 0);
  }

  /// Ningún fallo restaura una foto ni recarga a mitad de la fila: recargar
  /// pisaría las optimistas que aún están en cola. Se anota la playlist y, cuando
  /// su cola se vacía, se vuelve a pedir al servidor. Un 409 además avisa al
  /// momento, pero su recarga también espera.
  Future<PlaylistsErrorCode> _failWrite(
    PlaylistsState before,
    String playlistId,
    PlaylistsErrorCode code,
  ) async {
    if (code == PlaylistsErrorCode.revisionConflict) {
      _noteConflict(playlistId, before);
      return code;
    }
    _recordFailure(
      playlistId,
      before,
      reloadList: code != PlaylistsErrorCode.network,
    );
    return code;
  }

  void _recordFailure(
    String playlistId,
    PlaylistsState before, {
    required bool reloadList,
  }) {
    final _WriteFailure? earlier = _failures[playlistId];
    _failures[playlistId] = _WriteFailure(
      before: earlier?.before ?? before,
      reloadList: (earlier?.reloadList ?? false) || reloadList,
      hasLaterSuccess: earlier?.hasLaterSuccess ?? false,
    );
  }

  /// Un éxito tras un fallo pendiente: la foto del fallo ya no sirve para
  /// restaurar.
  void _noteSuccess(String playlistId) {
    final _WriteFailure? failure = _failures[playlistId];
    if (failure == null) {
      return;
    }
    _failures[playlistId] = _WriteFailure(
      before: failure.before,
      reloadList: failure.reloadList,
      hasLaterSuccess: true,
    );
  }

  void _noteConflict(String playlistId, PlaylistsState before) {
    state = state.copyWith(
      conflictCount: state.conflictCount + 1,
      lastConflictPlaylistId: playlistId,
    );
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.playlistChangedElsewhere);
    _unresolvedConflicts.add(playlistId);
    _recordFailure(playlistId, before, reloadList: true);
  }

  bool _hasPendingWrites(String playlistId) =>
      (_pendingWrites[playlistId] ?? 0) > 0;

  /// Una escritura se encoló mientras se recuperaba: lo recogerá el siguiente
  /// vaciado de la fila, cuando su cambio optimista ya esté confirmado.
  void _deferRecovery(String playlistId, _WriteFailure failure) {
    final _WriteFailure? newer = _failures[playlistId];
    _failures[playlistId] = _WriteFailure(
      before: failure.before,
      reloadList: newer?.reloadList ?? false,
      hasLaterSuccess:
          failure.hasLaterSuccess || (newer?.hasLaterSuccess ?? false),
    );
  }

  Future<void> _recoverFromFailures(String playlistId) async {
    final _WriteFailure? failure = _failures.remove(playlistId);
    final bool shouldReloadList = _reloadListOnDrain.remove(playlistId);
    if (failure == null) {
      if (_refetchOnDrain.remove(playlistId)) {
        await _fetchDetail(playlistId, onlyWhenIdle: true);
      } else if (shouldReloadList) {
        await reload();
      }
      return;
    }
    _refetchOnDrain.remove(playlistId);
    final int generation = _generation;
    if (failure.reloadList || shouldReloadList) {
      await reload();
    }
    if (!_isCurrent(generation)) {
      return;
    }
    if (_hasPendingWrites(playlistId)) {
      _deferRecovery(playlistId, failure);
      return;
    }
    if (!state.details.containsKey(playlistId)) {
      _unresolvedConflicts.remove(playlistId);
      return;
    }
    for (int attempt = 0; attempt < _maxDetailFetches; attempt++) {
      final _DetailFetch fetch = await _fetchDetail(
        playlistId,
        onlyWhenIdle: true,
      );
      if (!_isCurrent(generation)) {
        return;
      }
      if (fetch == _DetailFetch.applied) {
        _unresolvedConflicts.remove(playlistId);
        return;
      }
      if (_hasPendingWrites(playlistId)) {
        _deferRecovery(playlistId, failure);
        return;
      }
      if (fetch == _DetailFetch.failed) {
        break;
      }
    }
    _unresolvedConflicts.remove(playlistId);
    // Con un éxito posterior en la fila, restaurar desharía ese cambio: se deja
    // lo optimista y el siguiente `openDetail` lo corrige.
    if (!failure.hasLaterSuccess) {
      _restoreConfirmed(failure.before, playlistId);
    }
  }

  /// Último recurso si el servidor no responde: devuelve **sólo** esta
  /// playlist a lo que tenía antes del fallo, sin bajar la revisión ya
  /// adoptada y sin tocar las demás.
  void _restoreConfirmed(PlaylistsState before, String playlistId) {
    final PlaylistDetailState? earlier = before.details[playlistId];
    if (earlier == null) {
      return;
    }
    _setDetail(
      playlistId,
      (PlaylistDetailState current) => PlaylistDetailState(
        detail: earlier.detail,
        revision: _highest(current.revision, earlier.revision),
        error: current.error,
      ),
    );
    final PlaylistDetail? detail = earlier.detail;
    if (detail != null) {
      final int? revision = state.details[playlistId]?.revision;
      _replaceSummary(
        revision == null
            ? detail.summary
            : _withRevision(detail.summary, revision),
      );
    }
  }

  int? _highest(int? first, int? second) {
    if (first == null || second == null) {
      return first ?? second;
    }
    return first > second ? first : second;
  }

  bool _isCurrent(int generation) => ref.mounted && generation == _generation;

  int? _revisionOf(String playlistId) {
    return state.details[playlistId]?.revision ??
        summaryOf(playlistId)?.revision;
  }

  void _setDetail(
    String playlistId,
    PlaylistDetailState Function(PlaylistDetailState current) change,
  ) {
    final PlaylistDetailState current =
        state.details[playlistId] ?? const PlaylistDetailState();
    state = state.copyWith(
      details: <String, PlaylistDetailState>{
        ...state.details,
        playlistId: change(current),
      },
    );
  }

  void _applyOptimistic(
    String playlistId,
    PlaylistDetail Function(PlaylistDetail detail) change,
  ) {
    final PlaylistDetail? detail = state.details[playlistId]?.detail;
    if (detail == null) {
      return;
    }
    final PlaylistDetail changed = change(detail);
    _setDetail(
      playlistId,
      (PlaylistDetailState current) => current.copyWith(detail: changed),
    );
    _replaceSummary(changed.summary);
  }

  void _replaceSummary(PlaylistSummary summary) {
    state = state.copyWith(
      playlists: <PlaylistSummary>[
        for (final PlaylistSummary listed in state.playlists)
          if (listed.id == summary.id) summary else listed,
      ],
    );
  }

  /// Guarda [revision] en el detalle y en el resumen de la lista.
  void _adoptRevision(String playlistId, int? revision) {
    if (revision == null) {
      return;
    }
    if (state.details.containsKey(playlistId)) {
      _setDetail(
        playlistId,
        (PlaylistDetailState current) =>
            current.copyWith(revision: _highest(current.revision, revision)),
      );
    }
    final PlaylistSummary? summary = summaryOf(playlistId);
    if (summary != null) {
      _replaceSummary(
        _withRevision(summary, _highest(summary.revision, revision)!),
      );
    }
  }

  /// Vuelta atrás tras un fallo: restaura lo que había y recarga lo que el
  /// servidor tenga. Un 409 de revisión además levanta el aviso.
  Future<void> _rollBack(
    PlaylistsState before,
    String playlistId,
    PlaylistsErrorCode code,
  ) async {
    _restorePlaylist(before, playlistId);
    if (code == PlaylistsErrorCode.revisionConflict) {
      await _handleConflict(playlistId);
      return;
    }
    if (code != PlaylistsErrorCode.network) {
      await Future.wait<void>(<Future<void>>[
        reload(),
        if (before.details.containsKey(playlistId)) openDetail(playlistId),
      ]);
    }
  }

  /// Devuelve **sólo** [playlistId] a lo que había en [before]: su resumen en
  /// su sitio de la lista y su detalle. Lo demás se queda como está, porque
  /// otras playlists pueden haber cambiado mientras el borrado estaba en vuelo.
  void _restorePlaylist(PlaylistsState before, String playlistId) {
    final int index = before.playlists.indexWhere(
      (PlaylistSummary summary) => summary.id == playlistId,
    );
    final List<PlaylistSummary> playlists = <PlaylistSummary>[
      for (final PlaylistSummary summary in state.playlists)
        if (summary.id != playlistId) summary,
    ];
    if (index >= 0) {
      playlists.insert(
        index.clamp(0, playlists.length),
        before.playlists[index],
      );
    }
    final PlaylistDetailState? detail = before.details[playlistId];
    state = state.copyWith(
      playlists: playlists,
      details: detail == null
          ? state.details
          : <String, PlaylistDetailState>{...state.details, playlistId: detail},
      deletedIds: <String>{...state.deletedIds}..remove(playlistId),
    );
  }

  Future<void> _handleConflict(String playlistId) async {
    state = state.copyWith(
      conflictCount: state.conflictCount + 1,
      lastConflictPlaylistId: playlistId,
    );
    ref
        .read(toastControllerProvider.notifier)
        .show(AppStrings.playlistChangedElsewhere);
    await Future.wait<void>(<Future<void>>[
      reload(),
      if (state.details.containsKey(playlistId)) openDetail(playlistId),
    ]);
  }

  PlaylistSummary _withTrackCount(PlaylistSummary summary, int trackCount) {
    return summary.copyWith(trackCount: trackCount);
  }

  PlaylistSummary _withRevision(PlaylistSummary summary, int revision) {
    return summary.copyWith(revision: revision);
  }
}

final NotifierProvider<PlaylistsController, PlaylistsState>
playlistsControllerProvider =
    NotifierProvider<PlaylistsController, PlaylistsState>(
      PlaylistsController.new,
    );

/// Quita ([removedId]) o mueve ([movedId] a [toIndex]) una fila **en el mismo
/// espacio que el servidor**: todas las filas, con pista y sin ella, ordenadas
/// por `position` (m20 §1.5). Después renumera ambas listas de 1 a n, como
/// hace el servidor; sin eso una fila sin pista caería en otro sitio al
/// fusionarse por posición y saltaría al releer.
PlaylistDetail _editedRows(
  PlaylistDetail detail, {
  String? removedId,
  String? movedId,
  int toIndex = 0,
}) {
  final List<
    ({int position, PlaylistEntry? entry, UnresolvedPlaylistItem? gap})
  >
  rows = <({int position, PlaylistEntry? entry, UnresolvedPlaylistItem? gap})>[
    for (final PlaylistEntry entry in detail.items)
      (position: entry.row.position, entry: entry, gap: null),
    for (final UnresolvedPlaylistItem gap in detail.unresolvedItems)
      (position: gap.position, entry: null, gap: gap),
  ]..sort((a, b) => a.position.compareTo(b.position));
  String idOf(
    ({int position, PlaylistEntry? entry, UnresolvedPlaylistItem? gap}) row,
  ) => row.entry?.itemId ?? row.gap!.itemId;

  final String? targetId = removedId ?? movedId;
  final int from = rows.indexWhere((row) => idOf(row) == targetId);
  if (from < 0) {
    return detail;
  }
  final moved = rows.removeAt(from);
  if (movedId != null) {
    rows.insert(toIndex.clamp(0, rows.length), moved);
  }

  final List<PlaylistEntry> items = <PlaylistEntry>[];
  final List<UnresolvedPlaylistItem> gaps = <UnresolvedPlaylistItem>[];
  for (int i = 0; i < rows.length; i++) {
    final PlaylistEntry? entry = rows[i].entry;
    if (entry != null) {
      items.add(
        PlaylistEntry(
          itemId: entry.itemId,
          addedAt: entry.addedAt,
          row: entry.row.withPosition(i + 1),
        ),
      );
    } else {
      gaps.add(rows[i].gap!.withPosition(i + 1));
    }
  }
  return detail.copyWith(items: items, unresolvedItems: gaps);
}
