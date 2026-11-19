/// Estado de «Merge history» (M24d C3, pantalla 05): el registro de fusiones y
/// el deshacer de cada una.
///
/// El texto de un bloqueo sale de lo que dice el servidor en el momento: el
/// `undo_blocked_by` del listado, o el `reason` del `409` si el estado cambió
/// entre la lectura y el pulsar. Nunca se deduce del estado local.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_duplicates_repository.dart';
import '../ui/strings/app_strings.dart';
import 'admin_duplicate_artists.dart';
import 'admin_duplicates.dart';
import 'session_controller.dart';
import 'toast_controller.dart';

const int _pageSize = 25;

/// Tope de páginas de una relectura de bloqueos (500 filas).
const int _maxReconcilePages = 20;

enum MergeHistoryLoad { loading, loaded, failed }

class MergeHistoryState {
  const MergeHistoryState({
    this.load = MergeHistoryLoad.loading,
    this.entries = const <MergeHistoryEntry>[],
    this.nextCursor,
    this.isLoadingMore = false,
    this.undoing = const <String>{},
    this.justUndone = const <String>{},
    this.notes = const <String, String>{},
  });

  final MergeHistoryLoad load;
  final List<MergeHistoryEntry> entries;
  final String? nextCursor;
  final bool isLoadingMore;

  /// `merge_id` con un undo en vuelo: su botón dice «Undoing…» y no se pulsa.
  final Set<String> undoing;

  /// `merge_id` deshechos desde esta pantalla: la fila sale resaltada.
  final Set<String> justUndone;

  /// Marca persistente bajo la fila (guía R3): el motivo del último intento
  /// fallido. Se queda hasta el siguiente intento o hasta recargar.
  final Map<String, String> notes;

  MergeHistoryState copyWith({
    MergeHistoryLoad? load,
    List<MergeHistoryEntry>? entries,
    String? Function()? nextCursor,
    bool? isLoadingMore,
    Set<String>? undoing,
    Set<String>? justUndone,
    Map<String, String>? notes,
  }) => MergeHistoryState(
    load: load ?? this.load,
    entries: entries ?? this.entries,
    nextCursor: nextCursor == null ? this.nextCursor : nextCursor(),
    isLoadingMore: isLoadingMore ?? this.isLoadingMore,
    undoing: undoing ?? this.undoing,
    justUndone: justUndone ?? this.justUndone,
    notes: notes ?? this.notes,
  );
}

/// Tras deshacer un merge el par vuelve a ser candidato: la lista de 02 y su
/// recuento se vuelven a leer.
void _refreshDuplicates(Ref ref) {
  ref.read(adminDuplicatesProvider.notifier).refresh();
  ref.invalidate(duplicatesCountProvider);
}

class AdminMergeHistoryController extends Notifier<MergeHistoryState> {
  @override
  MergeHistoryState build() {
    Future<void>.microtask(refresh);
    return const MergeHistoryState();
  }

  AdminDuplicatesRepository get _repository =>
      ref.read(adminDuplicatesRepositoryProvider);

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  int _readGeneration = 0;

  /// Solo avanza en `_reconcileBlocks`; `_readGeneration` no lo hace ahí.
  int _reconcileGeneration = 0;

  /// Primera página (también «Try again»).
  Future<void> refresh() async {
    final String? baseUrl = _baseUrl;
    final int generation = ++_readGeneration;
    state = const MergeHistoryState();
    if (baseUrl == null) {
      state = state.copyWith(load: MergeHistoryLoad.failed);
      return;
    }
    final MergeHistoryPageResult result = await _repository.fetchTrackMerges(
      baseUrl: baseUrl,
      limit: _pageSize,
    );
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    state = switch (result) {
      MergeHistoryLoaded() => MergeHistoryState(
        load: MergeHistoryLoad.loaded,
        entries: result.entries,
        nextCursor: result.nextCursor,
      ),
      MergeHistoryFailure() => state.copyWith(load: MergeHistoryLoad.failed),
    };
  }

  Future<void> loadMore() async {
    final String? cursor = state.nextCursor;
    final String? baseUrl = _baseUrl;
    if (cursor == null ||
        baseUrl == null ||
        state.isLoadingMore ||
        state.load != MergeHistoryLoad.loaded) {
      return;
    }
    final int generation = _readGeneration;
    state = state.copyWith(isLoadingMore: true);
    final MergeHistoryPageResult result = await _repository.fetchTrackMerges(
      baseUrl: baseUrl,
      cursor: cursor,
      limit: _pageSize,
    );
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    if (result is! MergeHistoryLoaded) {
      // La lista visible sigue siendo válida; el scroll lo volverá a intentar.
      state = state.copyWith(isLoadingMore: false);
      return;
    }
    final Set<String> known = <String>{
      for (final MergeHistoryEntry entry in state.entries) entry.mergeId,
    };
    state = state.copyWith(
      isLoadingMore: false,
      nextCursor: () => result.nextCursor,
      entries: <MergeHistoryEntry>[
        ...state.entries,
        for (final MergeHistoryEntry entry in result.entries)
          if (!known.contains(entry.mergeId)) entry,
      ],
    );
  }

  /// «Undo merge»: la fila pasa a «Undoing…» en el acto y no admite otro
  /// pulsar hasta que el servidor conteste.
  Future<void> undo(MergeHistoryEntry entry) async {
    final String id = entry.mergeId;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null || state.undoing.contains(id)) {
      return;
    }
    state = state.copyWith(
      undoing: <String>{...state.undoing, id},
      notes: <String, String>{...state.notes}..remove(id),
    );
    final MergeUndoResult result = await _repository.undoMerge(
      baseUrl: baseUrl,
      mergeId: id,
    );
    if (!ref.mounted) {
      return;
    }
    final Set<String> stillUndoing = <String>{...state.undoing}..remove(id);
    switch (result) {
      case MergeUndone(:final DateTime undoneAt):
        state = state.copyWith(
          undoing: stillUndoing,
          justUndone: <String>{...state.justUndone, id},
          entries: <MergeHistoryEntry>[
            for (final MergeHistoryEntry e in state.entries)
              if (e.mergeId == id)
                e.copyWith(
                  undoneAt: undoneAt,
                  canUndo: false,
                  blockedBy: MergeUndoBlock.alreadyUndone,
                )
              else
                e,
          ],
        );
        _refreshDuplicates(ref);
        _reconcileBlocks();
      case MergeUndoBlocked(:final MergeUndoBlock reason):
        _setNote(
          id,
          AppStrings.mergeUndoBlockedNow(reason, entry.survivor.title),
          stillUndoing,
        );
      case MergeUndoGone():
        _setNote(id, AppStrings.mergeUndoGone, stillUndoing);
      case MergeUndoBusy():
        _setNote(id, AppStrings.mergeUndoBusy, stillUndoing);
      case MergeUndoFailed():
        _setNote(id, AppStrings.mergeUndoFailed, stillUndoing);
    }
  }

  /// Deshacer una fusión puede desbloquear otras (las anteriores sobre la misma
  /// superviviente estaban bloqueadas por `later_merge`). El bloqueo lo decide
  /// el servidor, así que se vuelve a leer lo ya cargado y se actualiza cada
  /// fila **en su sitio**: sin pasar por «loading», y sin tocar las filas con
  /// un undo en vuelo ni las marcadas como «Undone today».
  ///
  /// Si la lectura falla no se avisa: es una puesta al día de fondo y la fila
  /// sigue como estaba; volver a abrir la pantalla la corrige.
  Future<void> _reconcileBlocks() async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _readGeneration;
    // Gana la última relectura: dos undos seguidos lanzan dos, y la que
    // empezó antes puede contestar después con datos más viejos. La anterior
    // se abandona al ver que ya no es la vigente; la nueva cubre lo mismo
    // y parte de un estado más reciente.
    final int reconciliation = ++_reconcileGeneration;
    final Set<String> wanted = <String>{
      for (final MergeHistoryEntry entry in state.entries) entry.mergeId,
    };
    final Map<String, MergeHistoryEntry> fresh = <String, MergeHistoryEntry>{};
    String? cursor;
    int pages = 0;
    do {
      final MergeHistoryPageResult result = await _repository.fetchTrackMerges(
        baseUrl: baseUrl,
        cursor: cursor,
        limit: _pageSize,
      );
      if (!ref.mounted ||
          generation != _readGeneration ||
          reconciliation != _reconcileGeneration) {
        return;
      }
      if (result is! MergeHistoryLoaded) {
        // Lo ya leído sigue siendo válido: se aplica y la fila que no llegó
        // se queda como estaba.
        break;
      }
      for (final MergeHistoryEntry entry in result.entries) {
        fresh[entry.mergeId] = entry;
      }
      cursor = result.nextCursor;
      pages++;
      // Se corta por cobertura (no por recuento: una fusión nueva de otro
      // admin entraría en la cuenta sin cubrir las últimas filas cargadas) y
      // con tope propio, para no depender del contrato del cursor.
    } while (cursor != null &&
        pages < _maxReconcilePages &&
        !fresh.keys.toSet().containsAll(wanted));
    state = state.copyWith(
      entries: <MergeHistoryEntry>[
        for (final MergeHistoryEntry entry in state.entries)
          if (state.justUndone.contains(entry.mergeId) ||
              state.undoing.contains(entry.mergeId))
            entry
          else
            fresh[entry.mergeId] ?? entry,
      ],
    );
  }

  void _setNote(String id, String text, Set<String> undoing) {
    state = state.copyWith(
      undoing: undoing,
      notes: <String, String>{...state.notes, id: text},
    );
  }
}

final NotifierProvider<AdminMergeHistoryController, MergeHistoryState>
adminMergeHistoryProvider =
    NotifierProvider.autoDispose<
      AdminMergeHistoryController,
      MergeHistoryState
    >(AdminMergeHistoryController.new);

/// Estado del registro de artistas. Es propio y no comparte nada con el de
/// pistas: una respuesta tardía de una pestaña no puede caer en la otra.
class ArtistMergeHistoryState {
  const ArtistMergeHistoryState({
    this.load = MergeHistoryLoad.loading,
    this.entries = const <ArtistMergeHistoryEntry>[],
    this.nextCursor,
    this.isLoadingMore = false,
    this.undoing = const <String>{},
    this.justUndone = const <String>{},
    this.notes = const <String, String>{},
  });

  final MergeHistoryLoad load;
  final List<ArtistMergeHistoryEntry> entries;
  final String? nextCursor;
  final bool isLoadingMore;
  final Set<String> undoing;
  final Set<String> justUndone;
  final Map<String, String> notes;

  ArtistMergeHistoryState copyWith({
    MergeHistoryLoad? load,
    List<ArtistMergeHistoryEntry>? entries,
    String? Function()? nextCursor,
    bool? isLoadingMore,
    Set<String>? undoing,
    Set<String>? justUndone,
    Map<String, String>? notes,
  }) => ArtistMergeHistoryState(
    load: load ?? this.load,
    entries: entries ?? this.entries,
    nextCursor: nextCursor == null ? this.nextCursor : nextCursor(),
    isLoadingMore: isLoadingMore ?? this.isLoadingMore,
    undoing: undoing ?? this.undoing,
    justUndone: justUndone ?? this.justUndone,
    notes: notes ?? this.notes,
  );
}

/// Misma mecánica que [AdminMergeHistoryController] sobre los merges de
/// artistas. Solo se lee cuando la pestaña se abre: nadie observa el
/// proveedor antes.
class AdminArtistMergeHistoryController
    extends Notifier<ArtistMergeHistoryState> {
  @override
  ArtistMergeHistoryState build() {
    Future<void>.microtask(refresh);
    return const ArtistMergeHistoryState();
  }

  AdminDuplicatesRepository get _repository =>
      ref.read(adminDuplicatesRepositoryProvider);

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  int _readGeneration = 0;
  int _reconcileGeneration = 0;

  Future<void> refresh() async {
    final String? baseUrl = _baseUrl;
    final int generation = ++_readGeneration;
    state = const ArtistMergeHistoryState();
    if (baseUrl == null) {
      state = state.copyWith(load: MergeHistoryLoad.failed);
      return;
    }
    final ArtistMergeHistoryPageResult result = await _repository
        .fetchArtistMerges(baseUrl: baseUrl, limit: _pageSize);
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    state = switch (result) {
      ArtistMergeHistoryLoaded() => ArtistMergeHistoryState(
        load: MergeHistoryLoad.loaded,
        entries: result.entries,
        nextCursor: result.nextCursor,
      ),
      ArtistMergeHistoryFailure() => state.copyWith(
        load: MergeHistoryLoad.failed,
      ),
    };
  }

  Future<void> loadMore() async {
    final String? cursor = state.nextCursor;
    final String? baseUrl = _baseUrl;
    if (cursor == null ||
        baseUrl == null ||
        state.isLoadingMore ||
        state.load != MergeHistoryLoad.loaded) {
      return;
    }
    final int generation = _readGeneration;
    state = state.copyWith(isLoadingMore: true);
    final ArtistMergeHistoryPageResult result = await _repository
        .fetchArtistMerges(baseUrl: baseUrl, cursor: cursor, limit: _pageSize);
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    if (result is! ArtistMergeHistoryLoaded) {
      state = state.copyWith(isLoadingMore: false);
      return;
    }
    final Set<String> known = <String>{
      for (final ArtistMergeHistoryEntry entry in state.entries) entry.mergeId,
    };
    state = state.copyWith(
      isLoadingMore: false,
      nextCursor: () => result.nextCursor,
      entries: <ArtistMergeHistoryEntry>[
        ...state.entries,
        for (final ArtistMergeHistoryEntry entry in result.entries)
          if (!known.contains(entry.mergeId)) entry,
      ],
    );
  }

  Future<void> undo(ArtistMergeHistoryEntry entry) async {
    final String id = entry.mergeId;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null || state.undoing.contains(id)) {
      return;
    }
    state = state.copyWith(
      undoing: <String>{...state.undoing, id},
      notes: <String, String>{...state.notes}..remove(id),
    );
    final MergeUndoResult result = await _repository.undoMerge(
      baseUrl: baseUrl,
      mergeId: id,
    );
    if (!ref.mounted) {
      return;
    }
    final Set<String> stillUndoing = <String>{...state.undoing}..remove(id);
    switch (result) {
      case MergeUndone(:final DateTime undoneAt):
        state = state.copyWith(
          undoing: stillUndoing,
          justUndone: <String>{...state.justUndone, id},
          entries: <ArtistMergeHistoryEntry>[
            for (final ArtistMergeHistoryEntry e in state.entries)
              if (e.mergeId == id)
                e.copyWith(
                  undoneAt: undoneAt,
                  canUndo: false,
                  blockedBy: MergeUndoBlock.alreadyUndone,
                )
              else
                e,
          ],
        );
        ref.read(adminDuplicateArtistsProvider.notifier).refresh();
        ref.invalidate(duplicatesCountProvider);
        _reconcileBlocks();
      case MergeUndoBlocked(:final MergeUndoBlock reason):
        _setNote(
          id,
          AppStrings.artistMergeUndoBlockedNow(reason, entry.survivor.name),
          stillUndoing,
        );
      case MergeUndoGone():
        _setNote(id, AppStrings.mergeUndoGone, stillUndoing);
      case MergeUndoBusy():
        _setNote(id, AppStrings.artistMergeUndoBusy, stillUndoing);
      case MergeUndoFailed():
        _setNote(id, AppStrings.mergeUndoFailed, stillUndoing);
    }
  }

  /// Como en pistas: deshacer una fusión puede desbloquear las anteriores
  /// sobre el mismo superviviente (`later_merge`); lo decide el servidor.
  Future<void> _reconcileBlocks() async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    final int generation = _readGeneration;
    final int reconciliation = ++_reconcileGeneration;
    final Set<String> wanted = <String>{
      for (final ArtistMergeHistoryEntry entry in state.entries) entry.mergeId,
    };
    final Map<String, ArtistMergeHistoryEntry> fresh =
        <String, ArtistMergeHistoryEntry>{};
    String? cursor;
    int pages = 0;
    do {
      final ArtistMergeHistoryPageResult result = await _repository
          .fetchArtistMerges(
            baseUrl: baseUrl,
            cursor: cursor,
            limit: _pageSize,
          );
      if (!ref.mounted ||
          generation != _readGeneration ||
          reconciliation != _reconcileGeneration) {
        return;
      }
      if (result is! ArtistMergeHistoryLoaded) {
        break;
      }
      for (final ArtistMergeHistoryEntry entry in result.entries) {
        fresh[entry.mergeId] = entry;
      }
      cursor = result.nextCursor;
      pages++;
    } while (cursor != null &&
        pages < _maxReconcilePages &&
        !fresh.keys.toSet().containsAll(wanted));
    state = state.copyWith(
      entries: <ArtistMergeHistoryEntry>[
        for (final ArtistMergeHistoryEntry entry in state.entries)
          if (state.justUndone.contains(entry.mergeId) ||
              state.undoing.contains(entry.mergeId))
            entry
          else
            fresh[entry.mergeId] ?? entry,
      ],
    );
  }

  void _setNote(String id, String text, Set<String> undoing) {
    state = state.copyWith(
      undoing: undoing,
      notes: <String, String>{...state.notes, id: text},
    );
  }
}

final NotifierProvider<
  AdminArtistMergeHistoryController,
  ArtistMergeHistoryState
>
adminArtistMergeHistoryProvider =
    NotifierProvider.autoDispose<
      AdminArtistMergeHistoryController,
      ArtistMergeHistoryState
    >(AdminArtistMergeHistoryController.new);

/// «Undo» del aviso «Merged into {B}» (05a). Corre sobre el contenedor y no
/// sobre un `ref` de pantalla, porque la pantalla de comparar ya se cerró.
/// Un aviso no puede dejar marca persistente bajo una fila, así que un fallo
/// manda al registro, donde sí la deja.
/// [kind] decide **qué lista se recarga** al deshacer. Sin él se recargaba
/// siempre la de pistas, así que deshacer un merge de artistas avisaba
/// «Undone» y no devolvía el par a la vista: el aviso contradecía la pantalla.
Future<void> undoMergeFromToast(
  ProviderContainer container, {
  required String mergeId,
  required String survivorTitle,
  required DuplicateKind kind,
}) async {
  // Una sola elección: los textos de pistas hablan de audio y de «tracks», y en
  // artistas no existe ni lo uno ni lo otro.
  final ({String Function(MergeUndoBlock, String) blockedNow, String busy})
  texts = switch (kind) {
    DuplicateKind.track => (
      blockedNow: AppStrings.mergeUndoBlockedNow,
      busy: AppStrings.mergeUndoBusy,
    ),
    DuplicateKind.artist => (
      blockedNow: AppStrings.artistMergeUndoBlockedNow,
      busy: AppStrings.artistMergeUndoBusy,
    ),
  };
  final ToastController toast = container.read(
    toastControllerProvider.notifier,
  );
  final String? baseUrl = container.read(sessionControllerProvider).server?.url;
  if (baseUrl == null) {
    toast.show(AppStrings.mergeUndoFailed);
    return;
  }
  toast.show(AppStrings.mergeToastUndoing);
  final MergeUndoResult result = await container
      .read(adminDuplicatesRepositoryProvider)
      .undoMerge(baseUrl: baseUrl, mergeId: mergeId);
  switch (result) {
    case MergeUndone():
      switch (kind) {
        case DuplicateKind.track:
          container.read(adminDuplicatesProvider.notifier).refresh();
        case DuplicateKind.artist:
          container.read(adminDuplicateArtistsProvider.notifier).refresh();
      }
      container.invalidate(duplicatesCountProvider);
      toast.show(AppStrings.mergeToastUndone);
    case MergeUndoBlocked(:final MergeUndoBlock reason):
      toast.show(texts.blockedNow(reason, survivorTitle));
    case MergeUndoGone():
      toast.show(AppStrings.mergeUndoGone);
    case MergeUndoBusy():
      toast.show(texts.busy);
    case MergeUndoFailed():
      toast.show(AppStrings.mergeUndoFailed);
  }
}
