/// Estado de la lista de duplicados de **artistas** (M24d-2 C7-2).
///
/// Es un controlador y un proveedor propios, paralelos a los de pistas en
/// `admin_duplicates.dart`: con un único controlador y un `kind` mutable, una
/// respuesta de pistas tardía aterrizaría en la lista de artistas tras cambiar
/// de pestaña, y un descarte optimista se revertiría en la lista equivocada.
/// Comparte con pistas los tipos de carga y marca, y la ventana de deshacer.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_duplicates_repository.dart';
import 'admin_duplicates.dart'
    show
        DuplicateMark,
        DuplicatesLoad,
        duplicateUndoWindow,
        duplicatesCountProvider;
import 'session_controller.dart';
import 'toast_controller.dart' show toastSchedulerProvider;

const int _pageSize = 25;

/// Por debajo de tantas filas visibles con más páginas detrás, se pide otra.
const int _minVisiblePairs = 6;

class ArtistDuplicatesState {
  const ArtistDuplicatesState({
    this.load = DuplicatesLoad.loading,
    this.isForbidden = false,
    this.pairs = const <DuplicateArtistPair>[],
    this.nextCursor,
    this.total = 0,
    this.isLoadingMore = false,
    this.leaving = const <String>{},
    this.marks = const <String, DuplicateMark>{},
    this.undoable,
    this.pairChanged = false,
    this.hasStaleNotice = false,
  });

  final DuplicatesLoad load;

  /// El fallo de carga fue un `403` y no un error de red.
  final bool isForbidden;
  final List<DuplicateArtistPair> pairs;

  /// Lo que dijo el servidor, no lo visible: los descartes locales no lo mueven.
  final String? nextCursor;
  final int total;
  final bool isLoadingMore;

  /// Pares descartados que están saliendo con su animación.
  final Set<String> leaving;
  final Map<String, DuplicateMark> marks;

  /// El par que el aviso de 5 s puede devolver.
  final DuplicateArtistPair? undoable;
  final bool pairChanged;
  final bool hasStaleNotice;

  /// Cargada y sin ningún par visible.
  bool get isEmpty =>
      load == DuplicatesLoad.loaded && pairs.length == leaving.length;

  ArtistDuplicatesState copyWith({
    DuplicatesLoad? load,
    bool? isForbidden,
    List<DuplicateArtistPair>? pairs,
    String? Function()? nextCursor,
    int? total,
    bool? isLoadingMore,
    Set<String>? leaving,
    Map<String, DuplicateMark>? marks,
    DuplicateArtistPair? Function()? undoable,
    bool? pairChanged,
    bool? hasStaleNotice,
  }) => ArtistDuplicatesState(
    load: load ?? this.load,
    isForbidden: isForbidden ?? this.isForbidden,
    pairs: pairs ?? this.pairs,
    nextCursor: nextCursor == null ? this.nextCursor : nextCursor(),
    total: total ?? this.total,
    isLoadingMore: isLoadingMore ?? this.isLoadingMore,
    leaving: leaving ?? this.leaving,
    marks: marks ?? this.marks,
    undoable: undoable == null ? this.undoable : undoable(),
    pairChanged: pairChanged ?? this.pairChanged,
    hasStaleNotice: hasStaleNotice ?? this.hasStaleNotice,
  );
}

class AdminDuplicateArtistsController extends Notifier<ArtistDuplicatesState> {
  /// Pares descartados aquí y no devueltos: una lectura vieja no los resucita.
  final Set<String> _dismissedKeys = <String>{};

  /// Pares que salen porque se fusionaron: al acabar la animación se relee.
  final Set<String> _mergedKeys = <String>{};
  final Map<String, Future<DuplicateChangeResult>> _inFlight =
      <String, Future<DuplicateChangeResult>>{};
  int _undoGeneration = 0;
  int _readGeneration = 0;

  @override
  ArtistDuplicatesState build() {
    Future<void>.microtask(refresh);
    return const ArtistDuplicatesState();
  }

  AdminDuplicatesRepository get _repository =>
      ref.read(adminDuplicatesRepositoryProvider);

  String? get _baseUrl => ref.read(sessionControllerProvider).server?.url;

  /// Primera página (también «Try again» y «Refresh»). Quita las marcas.
  Future<void> refresh() async {
    final String? baseUrl = _baseUrl;
    final int generation = ++_readGeneration;
    state = state.copyWith(
      load: DuplicatesLoad.loading,
      isForbidden: false,
      marks: const <String, DuplicateMark>{},
      pairChanged: false,
    );
    if (baseUrl == null) {
      state = state.copyWith(load: DuplicatesLoad.failed);
      return;
    }
    final DuplicatesPageResult result = await _repository.fetchArtistPairs(
      baseUrl: baseUrl,
      limit: _pageSize,
    );
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    if (result is! DuplicatesArtistPageLoaded) {
      // Una página de pistas aquí es un defecto nuestro: cae en fallo de carga.
      state = state.copyWith(
        load: DuplicatesLoad.failed,
        isForbidden: result is DuplicatesPageForbidden,
      );
      return;
    }
    state = ArtistDuplicatesState(
      load: DuplicatesLoad.loaded,
      pairs: _fresh(result.pairs),
      nextCursor: result.nextCursor,
      total: result.total,
      leaving: state.leaving,
      undoable: state.undoable,
    );
    _topUp();
  }

  Future<void> loadMore() async {
    final String? cursor = state.nextCursor;
    final String? baseUrl = _baseUrl;
    if (cursor == null ||
        baseUrl == null ||
        state.isLoadingMore ||
        state.load != DuplicatesLoad.loaded) {
      return;
    }
    final int generation = _readGeneration;
    state = state.copyWith(isLoadingMore: true);
    final DuplicatesPageResult result = await _repository.fetchArtistPairs(
      baseUrl: baseUrl,
      cursor: cursor,
      limit: _pageSize,
    );
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    if (result is! DuplicatesArtistPageLoaded) {
      // Sin más páginas por ahora: la lista visible sigue válida.
      state = state.copyWith(isLoadingMore: false);
      return;
    }
    final Set<String> known = <String>{
      for (final DuplicateArtistPair pair in state.pairs) pair.pairKey,
    };
    state = state.copyWith(
      isLoadingMore: false,
      nextCursor: () => result.nextCursor,
      total: result.total,
      pairs: <DuplicateArtistPair>[
        ...state.pairs,
        for (final DuplicateArtistPair pair in _fresh(result.pairs))
          if (!known.contains(pair.pairKey)) pair,
      ],
    );
    _topUp();
  }

  List<DuplicateArtistPair> _fresh(List<DuplicateArtistPair> pairs) =>
      <DuplicateArtistPair>[
        for (final DuplicateArtistPair pair in pairs)
          if (!_dismissedKeys.contains(pair.pairKey)) pair,
      ];

  void _topUp() {
    final int visible = state.pairs.length - state.leaving.length;
    if (visible < _minVisiblePairs && state.nextCursor != null) {
      loadMore();
    }
  }

  /// «Not a duplicate»: la fila empieza a salir y el aviso aparece en el acto;
  /// el servidor confirma después. Si falla, la fila vuelve con su marca.
  void dismiss(DuplicateArtistPair pair) {
    final String key = pair.pairKey;
    final String? baseUrl = _baseUrl;
    if (baseUrl == null || state.leaving.contains(key)) {
      return;
    }
    _dismissedKeys.add(key);
    _showUndo(pair);
    state = state.copyWith(
      leaving: <String>{...state.leaving, key},
      total: state.total > 0 ? state.total - 1 : 0,
      marks: <String, DuplicateMark>{...state.marks}..remove(key),
    );
    final Future<DuplicateChangeResult> call = _repository.dismissArtists(
      baseUrl: baseUrl,
      aId: pair.a.id,
      bId: pair.b.id,
    );
    _inFlight[key] = call;
    call.then((DuplicateChangeResult result) {
      if (!ref.mounted) {
        return;
      }
      if (result == DuplicateChangeResult.done) {
        ref.invalidate(duplicatesCountProvider);
        return;
      }
      _dismissedKeys.remove(key);
      _cancelUndoFor(key);
      state = state.copyWith(total: state.total + 1);
      _bringBack(
        pair,
        result == DuplicateChangeResult.pairGone
            ? DuplicateMark.changed
            : DuplicateMark.dismissFailed,
      );
    });
  }

  /// La animación de salida terminó: la fila deja de existir.
  void finishLeaving(String pairKey) {
    if (!state.leaving.contains(pairKey)) {
      return;
    }
    state = state.copyWith(
      leaving: <String>{...state.leaving}..remove(pairKey),
      pairs: <DuplicateArtistPair>[
        for (final DuplicateArtistPair pair in state.pairs)
          if (pair.pairKey != pairKey) pair,
      ],
    );
    if (_mergedKeys.remove(pairKey)) {
      refresh();
    } else {
      _topUp();
    }
  }

  /// «Undo» del aviso: la fila vuelve al instante y `undismiss` va detrás del
  /// `dismiss` que aún pudiera estar volando.
  void undo() {
    final DuplicateArtistPair? pair = state.undoable;
    if (pair == null) {
      return;
    }
    _undoGeneration++;
    _dismissedKeys.remove(pair.pairKey);
    state = state.copyWith(undoable: () => null);
    _bringBack(pair, null);
    state = state.copyWith(total: state.total + 1);
    _undismiss(pair);
  }

  /// «Try again» de una fila cuyo `undismiss` falló.
  void retryUndo(DuplicateArtistPair pair) {
    state = state.copyWith(
      marks: <String, DuplicateMark>{...state.marks}..remove(pair.pairKey),
    );
    _undismiss(pair);
  }

  Future<void> _undismiss(DuplicateArtistPair pair) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    await _inFlight[pair.pairKey];
    if (!ref.mounted) {
      return;
    }
    final DuplicateChangeResult result = await _repository.undismissArtists(
      baseUrl: baseUrl,
      aId: pair.a.id,
      bId: pair.b.id,
    );
    if (!ref.mounted) {
      return;
    }
    if (result == DuplicateChangeResult.done) {
      ref.invalidate(duplicatesCountProvider);
      return;
    }
    _setMark(
      pair.pairKey,
      result == DuplicateChangeResult.pairGone
          ? DuplicateMark.changed
          : DuplicateMark.undoFailed,
    );
  }

  /// Hook para la pantalla de comparar: el par ya no es el que era.
  void markChanged(String pairKey) => _setMark(pairKey, DuplicateMark.changed);

  /// `409 merge.stale`: vuelve a la lista recargada con el aviso. Se pone al
  /// terminar la lectura porque `refresh` construye un estado nuevo.
  Future<void> refreshAfterStale() async {
    await refresh();
    if (ref.mounted) {
      state = state.copyWith(hasStaleNotice: true);
    }
  }

  /// El merge salió bien: el par sale con la animación de un descarte y, al
  /// terminar, se relee porque otros pares pueden haber cambiado.
  void leaveAfterMerge(DuplicateArtistPair pair) {
    final String key = pair.pairKey;
    if (state.leaving.contains(key)) {
      return;
    }
    _mergedKeys.add(key);
    ref.invalidate(duplicatesCountProvider);
    state = state.copyWith(
      leaving: <String>{...state.leaving, key},
      total: state.total > 0 ? state.total - 1 : 0,
    );
  }

  void _setMark(String pairKey, DuplicateMark mark) {
    state = state.copyWith(
      marks: <String, DuplicateMark>{...state.marks, pairKey: mark},
      pairChanged: mark == DuplicateMark.changed ? true : null,
    );
  }

  /// Devuelve [pair] a la lista (ordenada por clave, como la sirve el
  /// servidor) y le pone [mark] si lo hay.
  void _bringBack(DuplicateArtistPair pair, DuplicateMark? mark) {
    final List<DuplicateArtistPair> pairs =
        <DuplicateArtistPair>[
          for (final DuplicateArtistPair existing in state.pairs)
            if (existing.pairKey != pair.pairKey) existing,
          pair,
        ]..sort(
          (DuplicateArtistPair x, DuplicateArtistPair y) =>
              x.pairKey.compareTo(y.pairKey),
        );
    state = state.copyWith(
      pairs: pairs,
      leaving: <String>{...state.leaving}..remove(pair.pairKey),
    );
    if (mark != null) {
      _setMark(pair.pairKey, mark);
    }
  }

  void _showUndo(DuplicateArtistPair pair) {
    final int generation = ++_undoGeneration;
    state = state.copyWith(undoable: () => pair);
    ref.read(toastSchedulerProvider)(duplicateUndoWindow, () {
      if (ref.mounted && generation == _undoGeneration) {
        state = state.copyWith(undoable: () => null);
      }
    });
  }

  void _cancelUndoFor(String pairKey) {
    if (state.undoable?.pairKey == pairKey) {
      _undoGeneration++;
      state = state.copyWith(undoable: () => null);
    }
  }
}

final NotifierProvider<AdminDuplicateArtistsController, ArtistDuplicatesState>
adminDuplicateArtistsProvider =
    NotifierProvider.autoDispose<
      AdminDuplicateArtistsController,
      ArtistDuplicatesState
    >(AdminDuplicateArtistsController.new);
