/// Estado de «Duplicates» (M24d C1): el recuento de la fila de entrada (01) y
/// la lista de candidatos (02) con su descarte reversible.
///
/// **La lista** de este fichero es sólo de pistas (`kind=track`); la de
/// artistas vive en `admin_duplicate_artists.dart`. **El recuento de la fila de
/// entrada, en cambio, pide los dos tipos** y devuelve la suma (01a dice
/// «tracks + artists»), así que este fichero sí llama a `fetchArtistPairs`.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../data/api/admin_duplicates_repository.dart';
import '../domain/user.dart';
import 'session_controller.dart';
import 'toast_controller.dart' show toastSchedulerProvider;

/// Cuánto vive el «Undo» tras descartar un par (D-364, maqueta 02f).
const Duration duplicateUndoWindow = Duration(seconds: 5);

const int _pageSize = 25;

/// Por debajo de tantas filas visibles con más páginas detrás, se pide otra:
/// los descartes pueden dejar la lista tan corta que no hay scroll que la
/// pagine.
const int _minVisiblePairs = 6;

/// El recuento de la fila de entrada: pistas más artistas. `null` mientras no
/// se sabe o si falla cualquiera de los dos (la fila muestra «—» y sigue
/// navegable). Sin `catalog.correct` ni se pide.
final FutureProvider<int?>
duplicatesCountProvider = FutureProvider.autoDispose<int?>((Ref ref) async {
  final String? baseUrl = ref.watch(
    sessionControllerProvider.select((SessionState s) => s.server?.url),
  );
  final bool canCorrect = ref.watch(
    sessionControllerProvider.select(
      (SessionState s) => s.permissions.contains(Permission.catalogCorrect),
    ),
  );
  if (baseUrl == null || !canCorrect) {
    return null;
  }
  final AdminDuplicatesRepository repository = ref.watch(
    adminDuplicatesRepositoryProvider,
  );
  // En paralelo: es la misma pantalla esperando.
  final List<DuplicatesPageResult> results =
      await Future.wait<DuplicatesPageResult>(<Future<DuplicatesPageResult>>[
        repository.fetchTrackPairs(baseUrl: baseUrl, limit: 1),
        repository.fetchArtistPairs(baseUrl: baseUrl, limit: 1),
      ]);
  final DuplicatesPageResult tracks = results[0];
  final DuplicatesPageResult artists = results[1];
  // Si falla uno no se suma el otro: un «3» cuando hay 7 parece correcto y
  // es peor que el guion.
  if (tracks is DuplicatesPageLoaded && artists is DuplicatesArtistPageLoaded) {
    return tracks.total + artists.total;
  }
  return null;
});

enum DuplicatesLoad { loading, loaded, failed }

/// Marca persistente sobre una fila (guía R3/R4): se queda hasta el siguiente
/// intento o hasta refrescar.
enum DuplicateMark {
  /// `dismiss` falló: la fila volvió a la lista.
  dismissFailed,

  /// `undismiss` falló: el servidor sigue con el par descartado.
  undoFailed,

  /// `404`: otro admin cambió el par (estado f).
  changed,
}

class DuplicatesState {
  const DuplicatesState({
    this.load = DuplicatesLoad.loading,
    this.pairs = const <DuplicatePair>[],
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
  final List<DuplicatePair> pairs;

  /// Lo que dijo el servidor, no lo visible: los descartes locales no lo mueven.
  final String? nextCursor;
  final int total;
  final bool isLoadingMore;

  /// Pares descartados que están saliendo con su animación.
  final Set<String> leaving;
  final Map<String, DuplicateMark> marks;

  /// El par que el aviso de 5 s puede devolver.
  final DuplicatePair? undoable;

  /// Aviso «This pair changed. Refresh the list.»
  final bool pairChanged;

  /// Aviso de 06a: un merge dio `409 merge.stale` y la lista ya se recargó.
  final bool hasStaleNotice;

  DuplicatesState copyWith({
    DuplicatesLoad? load,
    List<DuplicatePair>? pairs,
    String? Function()? nextCursor,
    int? total,
    bool? isLoadingMore,
    Set<String>? leaving,
    Map<String, DuplicateMark>? marks,
    DuplicatePair? Function()? undoable,
    bool? pairChanged,
    bool? hasStaleNotice,
  }) => DuplicatesState(
    load: load ?? this.load,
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

class AdminDuplicatesController extends Notifier<DuplicatesState> {
  /// Pares descartados aquí y no devueltos: una lectura vieja no los resucita.
  final Set<String> _dismissedKeys = <String>{};

  /// Pares que salen porque se fusionaron: al acabar la animación se relee.
  final Set<String> _mergedKeys = <String>{};
  final Map<String, Future<DuplicateChangeResult>> _inFlight =
      <String, Future<DuplicateChangeResult>>{};
  int _undoGeneration = 0;
  int _readGeneration = 0;

  @override
  DuplicatesState build() {
    Future<void>.microtask(refresh);
    return const DuplicatesState();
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
      marks: const <String, DuplicateMark>{},
      pairChanged: false,
    );
    if (baseUrl == null) {
      state = state.copyWith(load: DuplicatesLoad.failed);
      return;
    }
    final DuplicatesPageResult result = await _repository.fetchTrackPairs(
      baseUrl: baseUrl,
      limit: _pageSize,
    );
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    if (result is! DuplicatesPageLoaded) {
      state = state.copyWith(load: DuplicatesLoad.failed);
      return;
    }
    state = DuplicatesState(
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
    final DuplicatesPageResult result = await _repository.fetchTrackPairs(
      baseUrl: baseUrl,
      cursor: cursor,
      limit: _pageSize,
    );
    if (!ref.mounted || generation != _readGeneration) {
      return;
    }
    if (result is! DuplicatesPageLoaded) {
      // Sin más páginas por ahora: la lista visible sigue válida.
      state = state.copyWith(isLoadingMore: false);
      return;
    }
    final Set<String> known = <String>{
      for (final DuplicatePair pair in state.pairs) pair.pairKey,
    };
    state = state.copyWith(
      isLoadingMore: false,
      nextCursor: () => result.nextCursor,
      total: result.total,
      pairs: <DuplicatePair>[
        ...state.pairs,
        for (final DuplicatePair pair in _fresh(result.pairs))
          if (!known.contains(pair.pairKey)) pair,
      ],
    );
    _topUp();
  }

  List<DuplicatePair> _fresh(List<DuplicatePair> pairs) => <DuplicatePair>[
    for (final DuplicatePair pair in pairs)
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
  void dismiss(DuplicatePair pair) {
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
    final Future<DuplicateChangeResult> call = _repository.dismiss(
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
      pairs: <DuplicatePair>[
        for (final DuplicatePair pair in state.pairs)
          if (pair.pairKey != pairKey) pair,
      ],
    );
    if (_mergedKeys.remove(pairKey)) {
      refresh();
    } else {
      _topUp();
    }
  }

  /// «Undo» del aviso: la fila vuelve al instante y `undismiss` va detrás de
  /// el `dismiss` que aún pudiera estar volando.
  void undo() {
    final DuplicatePair? pair = state.undoable;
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
  void retryUndo(DuplicatePair pair) {
    state = state.copyWith(
      marks: <String, DuplicateMark>{...state.marks}..remove(pair.pairKey),
    );
    _undismiss(pair);
  }

  Future<void> _undismiss(DuplicatePair pair) async {
    final String? baseUrl = _baseUrl;
    if (baseUrl == null) {
      return;
    }
    await _inFlight[pair.pairKey];
    if (!ref.mounted) {
      return;
    }
    final DuplicateChangeResult result = await _repository.undismiss(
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

  /// Hook para la pantalla de comparar (03): el par ya no es el que era.
  void markChanged(String pairKey) => _setMark(pairKey, DuplicateMark.changed);

  /// `409 merge.stale` (06a): vuelve a 02 con la lista recargada y el aviso
  /// «This pair changed while you were looking». Se pone al terminar la
  /// lectura porque `refresh` construye un estado nuevo.
  Future<void> refreshAfterStale() async {
    await refresh();
    if (ref.mounted) {
      state = state.copyWith(hasStaleNotice: true);
    }
  }

  /// El merge salió bien: el par sale de la lista con la misma animación que
  /// un descarte y, al terminar, se vuelve a leer porque otros pares pueden
  /// haber cambiado (los de la pista absorbida).
  void leaveAfterMerge(DuplicatePair pair) {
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
  void _bringBack(DuplicatePair pair, DuplicateMark? mark) {
    final List<DuplicatePair> pairs =
        <DuplicatePair>[
          for (final DuplicatePair existing in state.pairs)
            if (existing.pairKey != pair.pairKey) existing,
          pair,
        ]..sort(
          (DuplicatePair x, DuplicatePair y) => x.pairKey.compareTo(y.pairKey),
        );
    state = state.copyWith(
      pairs: pairs,
      leaving: <String>{...state.leaving}..remove(pair.pairKey),
    );
    if (mark != null) {
      _setMark(pair.pairKey, mark);
    }
  }

  void _showUndo(DuplicatePair pair) {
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

final NotifierProvider<AdminDuplicatesController, DuplicatesState>
adminDuplicatesProvider =
    NotifierProvider.autoDispose<AdminDuplicatesController, DuplicatesState>(
      AdminDuplicatesController.new,
    );
