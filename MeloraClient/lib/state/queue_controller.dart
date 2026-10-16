/// Controlador de cola de reproducción: orden de pistas, índice actual y
/// contexto de "Playing from" (`m0-client-architecture.md` §6, bloque
/// B3b).
///
/// Es la **única** fuente de verdad del orden de pistas y del índice
/// actual; `PlaybackController` la consulta y le pide cambios de índice,
/// pero esta clase nunca importa ni llama a `PlaybackController`, para que
/// la coordinación entre ambos no forme un ciclo.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'dart:math';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import '../domain/track.dart';

/// Estado inmutable de la cola.
class QueueState {
  const QueueState({
    required this.trackIds,
    required this.currentIndex,
    this.playingFromLabel,
    this.playingFromRouteTarget,
  });

  /// Cola vacía, sin pista actual.
  const QueueState.initial()
    : trackIds = const <String>[],
      currentIndex = -1,
      playingFromLabel = null,
      playingFromRouteTarget = null;

  final List<String> trackIds;

  /// Índice de la pista "now playing" dentro de [trackIds]. `-1` si no hay
  /// ninguna (cola vacía o recién vaciada).
  final int currentIndex;
  final String? playingFromLabel;
  final String? playingFromRouteTarget;

  /// Copia con reemplazo de `trackIds`/`currentIndex`. El contexto de
  /// "Playing from" solo cambia con [QueueController.setQueue]: construir
  /// un [QueueState] nuevo a mano en ese método, igual que el resto de
  /// controladores hacen con sus campos que pueden necesitar limpiarse a
  /// `null`.
  QueueState copyWith({List<String>? trackIds, int? currentIndex}) {
    return QueueState(
      trackIds: trackIds ?? this.trackIds,
      currentIndex: currentIndex ?? this.currentIndex,
      playingFromLabel: playingFromLabel,
      playingFromRouteTarget: playingFromRouteTarget,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is QueueState &&
        _listEquals(other.trackIds, trackIds) &&
        other.currentIndex == currentIndex &&
        other.playingFromLabel == playingFromLabel &&
        other.playingFromRouteTarget == playingFromRouteTarget;
  }

  @override
  int get hashCode => Object.hash(
    Object.hashAll(trackIds),
    currentIndex,
    playingFromLabel,
    playingFromRouteTarget,
  );

  @override
  String toString() =>
      'QueueState(trackIds: ${trackIds.length}, currentIndex: $currentIndex)';
}

class QueueController extends Notifier<QueueState> {
  @override
  QueueState build() => const QueueState.initial();

  /// `Track` conocida de cada id, más allá del orden que guarda `state`.
  ///
  /// Hace falta porque la cola solo guarda identificadores
  /// (`QueueState.trackIds`), y `PlaybackController.next()`/`previous()` no
  /// tienen ninguna otra forma de resolver el `assetId` de la pista a la que
  /// saltan -- no existe hoy un buscador por id contra el catálogo del
  /// servidor (`ServerCatalogController` no expone uno; el único
  /// `trackById` es el del catálogo simulado de M0, que nunca conoce una
  /// pista real). Vive fuera de `QueueState` a propósito: no es parte del
  /// orden ni del índice de la cola, así que reordenar/barajar/recortar
  /// `trackIds` no tiene que mantenerlo sincronizado.
  ///
  /// Solo lo rellenan quienes ya tienen la `Track` a mano al insertar
  /// (`setQueue`/`playNext`/`addToQueue`, los tres con un parámetro
  /// opcional). Una pista que entra sin ella -- o una pista mock de M0, que
  /// nunca trae `assetId` -- se queda sin entrada, y [trackForTrackId]
  /// devuelve `null`: el mismo `null` que `PlaybackController.playTrack` ya
  /// tolera sin romperse.
  ///
  /// Nunca se limpia por completo entre colas: el `assetId` de una pista es
  /// un hecho fijo suyo, no algo que dependa de en qué cola esté ahora, así
  /// que una entrada vieja no puede volverse incorrecta por sí sola.
  final Map<String, Track> _tracksById = <String, Track>{};

  /// `Track` conocida de [trackId] (la que trajo la última llamada a
  /// `setQueue`/`playNext`/`addToQueue` que la incluyó), o `null` si nadie
  /// la dio todavía -- ver el docstring de [_tracksById] para cuándo pasa
  /// eso.
  Track? trackForTrackId(String trackId) => _tracksById[trackId];

  /// Ids añadidos a mano ("Play next" / "Add to queue") desde el último
  /// `setQueue`. Esas pistas no tienen origen: al sonar, su contexto de
  /// reproducción es `other` (`m8-library.md` §2.3.1), no el de la cola que las
  /// rodea.
  final Set<String> _manuallyQueuedIds = <String>{};

  bool isManuallyQueued(String trackId) => _manuallyQueuedIds.contains(trackId);

  /// Sustituye la cola entera y fija la pista de arranque y el contexto de
  /// "Playing from".
  ///
  /// [tracksByTrackId] es opcional y solo lo da quien ya tiene las `Track`
  /// a mano (una `TrackList` del servidor, por ejemplo): alimenta
  /// [_tracksById] para que `next()`/`previous()` puedan arrancar audio real
  /// al llegar a una de estas pistas. Omitirlo dejas la cola funcionando
  /// igual que antes -- solo orden e índice -- para quien no tenga esos
  /// datos (el catálogo simulado de M0).
  void setQueue(
    List<String> trackIds, {
    int startIndex = 0,
    String? fromLabel,
    String? fromRouteTarget,
    Map<String, Track>? tracksByTrackId,
  }) {
    if (tracksByTrackId != null) {
      _tracksById.addAll(tracksByTrackId);
    }
    _manuallyQueuedIds.clear();
    final List<String> copy = List<String>.of(trackIds);
    final int clampedIndex = copy.isEmpty
        ? -1
        : startIndex.clamp(0, copy.length - 1);
    state = QueueState(
      trackIds: copy,
      currentIndex: clampedIndex,
      playingFromLabel: fromLabel,
      playingFromRouteTarget: fromRouteTarget,
    );
    // Con el aleatorio ya activo, una cola nueva llega barajada entera (sin
    // fijar la primera pista) y se guarda su orden para poder deshacerlo.
    // Antes llegaba en orden y `setShuffle(true)` no hacía nada porque el
    // interruptor ya estaba encendido.
    if (_shuffleEnabled && copy.isNotEmpty) {
      _orderBeforeShuffle = copy;
      state = state.copyWith(currentIndex: -1);
      state = state.copyWith(
        trackIds: _shuffledKeepingCurrentInPlace(),
        currentIndex: 0,
      );
    }
  }

  /// Inserta [trackId] justo detrás de la pista actual ("Play next"). Si la
  /// cola está vacía, [trackId] pasa a ser la única entrada y la pista
  /// actual.
  ///
  /// [track], si se da, alimenta [_tracksById] igual que `setQueue`.
  void playNext(String trackId, {Track? track}) {
    _manuallyQueuedIds.add(trackId);
    if (track != null) {
      _tracksById[trackId] = track;
    }
    final List<String> updated = List<String>.of(state.trackIds);
    final int insertAt = state.currentIndex < 0 ? 0 : state.currentIndex + 1;
    updated.insert(insertAt.clamp(0, updated.length), trackId);
    state = state.copyWith(
      trackIds: updated,
      currentIndex: _currentIndexAfterInsertWhenEmptyBefore(updated.length),
    );
  }

  /// Añade [trackId] al final de la cola ("Add to queue").
  ///
  /// [track], si se da, alimenta [_tracksById] igual que `setQueue`.
  void addToQueue(String trackId, {Track? track}) {
    _manuallyQueuedIds.add(trackId);
    if (track != null) {
      _tracksById[trackId] = track;
    }
    final List<String> updated = List<String>.of(state.trackIds)..add(trackId);
    state = state.copyWith(
      trackIds: updated,
      currentIndex: _currentIndexAfterInsertWhenEmptyBefore(updated.length),
    );
  }

  /// Si la cola estaba vacía antes de insertar, la única entrada resultante
  /// pasa a ser la pista actual.
  int _currentIndexAfterInsertWhenEmptyBefore(int lengthAfterInsert) {
    if (state.currentIndex < 0 && lengthAfterInsert == 1) {
      return 0;
    }
    return state.currentIndex;
  }

  /// Quita la pista en [index]. Si es la pista actual, el índice pasa a
  /// apuntar a la que ocupa su lugar (la que era la siguiente), salvo que
  /// fuera la última, en cuyo caso ya no queda pista actual.
  ///
  /// Ojo con esa rama: la cola cambia de "pista actual" pero el reproductor
  /// no se entera, así que quien la use sobre la pista que suena tiene que
  /// decirle además al reproductor qué hacer. Por eso la pantalla de cola
  /// solo ofrece quitar entradas de "Next up" (`queue_screen.dart`, y el
  /// panel derecho de escritorio), nunca la que está sonando.
  void removeAt(int index) {
    if (index < 0 || index >= state.trackIds.length) {
      return;
    }
    final List<String> updated = List<String>.of(state.trackIds)
      ..removeAt(index);

    int newCurrentIndex = state.currentIndex;
    if (index < state.currentIndex) {
      newCurrentIndex -= 1;
    } else if (index == state.currentIndex) {
      if (newCurrentIndex >= updated.length) {
        newCurrentIndex = updated.length - 1;
      }
    }
    state = state.copyWith(trackIds: updated, currentIndex: newCurrentIndex);
  }

  /// Reordena con la semántica exacta de `ReorderableListView.onReorder`:
  /// si `oldIndex < newIndex`, `newIndex` ya cuenta la posición *antes* de
  /// quitar el elemento movido, así que hay que restarle uno.
  void reorder(int oldIndex, int newIndex) {
    if (oldIndex < 0 || oldIndex >= state.trackIds.length) {
      return;
    }
    final List<String> updated = List<String>.of(state.trackIds);
    int targetIndex = oldIndex < newIndex ? newIndex - 1 : newIndex;
    targetIndex = targetIndex.clamp(0, updated.length - 1);

    final String moved = updated.removeAt(oldIndex);
    updated.insert(targetIndex, moved);

    state = state.copyWith(
      trackIds: updated,
      currentIndex: _currentIndexAfterReorder(oldIndex, targetIndex),
    );
  }

  int _currentIndexAfterReorder(int oldIndex, int targetIndex) {
    final int currentIndex = state.currentIndex;
    if (currentIndex == oldIndex) {
      return targetIndex;
    }
    if (oldIndex < currentIndex && targetIndex >= currentIndex) {
      return currentIndex - 1;
    }
    if (oldIndex > currentIndex && targetIndex <= currentIndex) {
      return currentIndex + 1;
    }
    return currentIndex;
  }

  /// Vacía "Next up" pero conserva la pista en reproducción (si hay una)
  /// como única entrada de la cola.
  void clear() {
    if (state.currentIndex < 0) {
      state = state.copyWith(trackIds: const <String>[], currentIndex: -1);
      return;
    }
    final String nowPlaying = state.trackIds[state.currentIndex];
    state = state.copyWith(trackIds: <String>[nowPlaying], currentIndex: 0);
  }

  /// Activa o desactiva el orden aleatorio de "Next up".
  ///
  /// El shuffle **reordena de verdad** la cola: la pista en reproducción se
  /// queda donde está y solo se baraja lo que viene después. Un interruptor
  /// que se enciende sin cambiar nada sería un control que parece operativo y
  /// no hace nada, que es justo lo que M0 prohíbe
  /// (`m0-client-architecture.md` §1.4).
  ///
  /// El barajado usa una semilla **fija**, así que la misma cola produce
  /// siempre el mismo orden: M0 exige datos deterministas (§1.2) y un orden
  /// distinto en cada ejecución haría imposible escribir un test o repetir una
  /// prueba manual. Cuando exista reproducción real, la semilla pasará a ser
  /// aleatoria por sesión de reproducción.
  ///
  /// Al desactivarlo se restaura el orden original y el índice vuelve a
  /// apuntar a la misma pista, no a la misma posición.
  void setShuffle(bool enabled) {
    if (enabled == _shuffleEnabled) {
      return;
    }
    final String? nowPlaying = nowPlayingTrackId;

    if (enabled) {
      _orderBeforeShuffle = List<String>.of(state.trackIds);
      final List<String> shuffled = _shuffledKeepingCurrentInPlace();
      _shuffleEnabled = true;
      state = state.copyWith(
        trackIds: shuffled,
        currentIndex: nowPlaying == null ? -1 : shuffled.indexOf(nowPlaying),
      );
      return;
    }

    final List<String>? original = _orderBeforeShuffle;
    _shuffleEnabled = false;
    _orderBeforeShuffle = null;
    if (original == null) {
      return;
    }
    // Solo se restauran las pistas que sigan en la cola: entre medias el
    // usuario ha podido quitar alguna o añadir otras nuevas, y esas van al
    // final conservando su orden de llegada.
    final Set<String> stillQueued = state.trackIds.toSet();
    final List<String> restored = <String>[
      for (final String id in original)
        if (stillQueued.contains(id)) id,
    ];
    final Set<String> restoredSet = restored.toSet();
    restored.addAll(
      state.trackIds.where((String id) => !restoredSet.contains(id)),
    );

    state = state.copyWith(
      trackIds: restored,
      currentIndex: nowPlaying == null ? -1 : restored.indexOf(nowPlaying),
    );
  }

  /// `true` si la cola está en orden aleatorio.
  bool get isShuffled => _shuffleEnabled;

  bool _shuffleEnabled = false;
  List<String>? _orderBeforeShuffle;

  /// Baraja todo salvo la pista actual, que conserva su posición.
  ///
  /// Fisher-Yates con semilla fija sobre los índices distintos del actual.
  List<String> _shuffledKeepingCurrentInPlace() {
    final List<String> result = List<String>.of(state.trackIds);
    final int current = state.currentIndex;
    final List<int> movableIndexes = <int>[
      for (int i = 0; i < result.length; i++)
        if (i != current) i,
    ];
    final Random random = Random(_shuffleSeed);
    for (int i = movableIndexes.length - 1; i > 0; i--) {
      final int j = random.nextInt(i + 1);
      final int a = movableIndexes[i];
      final int b = movableIndexes[j];
      final String tmp = result[a];
      result[a] = result[b];
      result[b] = tmp;
    }
    return result;
  }

  /// Semilla fija del barajado de M0. Ver la explicación de [setShuffle].
  static const int _shuffleSeed = 20260916;

  /// Salta directamente a [index] sin tocar el orden de la cola.
  void jumpTo(int index) {
    if (index < 0 || index >= state.trackIds.length) {
      return;
    }
    state = state.copyWith(currentIndex: index);
  }

  /// Id de la pista "now playing", o `null` si no hay ninguna.
  String? get nowPlayingTrackId {
    if (state.currentIndex < 0 || state.currentIndex >= state.trackIds.length) {
      return null;
    }
    return state.trackIds[state.currentIndex];
  }

  /// Pistas de "Next up": todo lo que viene después de la actual. Si no hay
  /// pista actual, se considera que toda la cola es "next up".
  List<String> get upNextTrackIds {
    if (state.currentIndex < 0) {
      return List.unmodifiable(state.trackIds);
    }
    final int start = state.currentIndex + 1;
    if (start >= state.trackIds.length) {
      return const <String>[];
    }
    return List.unmodifiable(state.trackIds.sublist(start));
  }
}

final NotifierProvider<QueueController, QueueState> queueControllerProvider =
    NotifierProvider<QueueController, QueueState>(QueueController.new);

bool _listEquals<T>(List<T> a, List<T> b) {
  if (a.length != b.length) {
    return false;
  }
  for (int i = 0; i < a.length; i++) {
    if (a[i] != b[i]) {
      return false;
    }
  }
  return true;
}
