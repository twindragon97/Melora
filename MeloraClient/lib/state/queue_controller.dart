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
  QueueState build() {
    // Invalidar no crea un `Notifier` nuevo: sin esto el aleatorio y las pistas
    // de quien cerró sesión pasarían a la primera cola del siguiente usuario.
    ref.onDispose(() {
      _shuffleEnabled = false;
      _orderBeforeShuffle = null;
      _playedTrackIds.clear();
      _tracksById.clear();
    });
    return const QueueState.initial();
  }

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
  /// Solo se vacía al invalidarse el controlador (cerrar sesión). Nunca se
  /// limpia por completo entre colas: el `assetId` de una pista es
  /// un hecho fijo suyo, no algo que dependa de en qué cola esté ahora, así
  /// que una entrada vieja no puede volverse incorrecta por sí sola.
  final Map<String, Track> _tracksById = <String, Track>{};

  /// `Track` conocida de [trackId] (la que trajo la última llamada a
  /// `setQueue`/`playNext`/`addToQueue` que la incluyó), o `null` si nadie
  /// la dio todavía -- ver el docstring de [_tracksById] para cuándo pasa
  /// eso.
  Track? trackForTrackId(String trackId) => _tracksById[trackId];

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
    int? startIndex,
    String? fromLabel,
    String? fromRouteTarget,
    Map<String, Track>? tracksByTrackId,
  }) {
    if (tracksByTrackId != null) {
      _tracksById.addAll(tracksByTrackId);
    }
    final List<String> copy = List<String>.of(trackIds);
    final bool shuffleWithoutChosenTrack =
        _shuffleEnabled && startIndex == null;
    final int clampedIndex = copy.isEmpty
        ? -1
        : (startIndex ?? 0).clamp(0, copy.length - 1);
    state = QueueState(
      trackIds: copy,
      currentIndex: clampedIndex,
      playingFromLabel: fromLabel,
      playingFromRouteTarget: fromRouteTarget,
    );
    // Con el aleatorio ya activo, una cola nueva llega barajada y se guarda su
    // orden para poder deshacerlo. Si el usuario eligió una pista
    // (`startIndex`), esa suena la primera y el resto va detrás; sin pista
    // elegida (el Play/Shuffle del hero) arranca una cualquiera.
    if (_shuffleEnabled && copy.isNotEmpty) {
      _orderBeforeShuffle = copy;
      final String? chosen = shuffleWithoutChosenTrack
          ? null
          : copy[clampedIndex];
      state = state.copyWith(
        trackIds: _shuffledStartingWith(copy, chosen),
        currentIndex: 0,
      );
    }
    _playedTrackIds.clear();
    _recordNowPlaying();
  }

  /// Inserta [trackId] justo detrás de la pista actual ("Play next"). Si la
  /// cola está vacía, [trackId] pasa a ser la única entrada y la pista
  /// actual.
  ///
  /// [track], si se da, alimenta [_tracksById] igual que `setQueue`.
  void playNext(String trackId, {Track? track}) {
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
    _recordNowPlaying();
  }

  /// Añade [trackId] al final de la cola ("Add to queue").
  ///
  /// [track], si se da, alimenta [_tracksById] igual que `setQueue`.
  void addToQueue(String trackId, {Track? track}) {
    if (track != null) {
      _tracksById[trackId] = track;
    }
    final List<String> updated = List<String>.of(state.trackIds)..add(trackId);
    state = state.copyWith(
      trackIds: updated,
      currentIndex: _currentIndexAfterInsertWhenEmptyBefore(updated.length),
    );
    _recordNowPlaying();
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
    // Si se quitó la que sonaba, la que ocupa su lugar pasa a ser actual y
    // cuenta como sonada para Anterior y para el aleatorio.
    _recordNowPlaying();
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
  /// El shuffle **reordena de verdad** la cola: la pista en reproducción pasa
  /// a ser la primera y todas las demás se barajan detrás. Un interruptor
  /// que se enciende sin cambiar nada sería un control que parece operativo y
  /// no hace nada, que es justo lo que M0 prohíbe
  /// (`m0-client-architecture.md` §1.4).
  ///
  /// El orden sale de [shuffleRandomProvider]: distinto en cada barajado en
  /// producción, reproducible en las pruebas que lo sustituyen por una semilla.
  ///
  /// Al desactivarlo la misma pista sigue sonando y "Next up" recupera el orden
  /// original a partir de ella, sin dar la vuelta.
  void setShuffle(bool enabled) {
    if (enabled == _shuffleEnabled) {
      return;
    }
    final String? nowPlaying = nowPlayingTrackId;

    if (enabled) {
      _orderBeforeShuffle = List<String>.of(state.trackIds);
      // Lo ya sonado se queda detrás de la actual, en el orden en que sonó, para
      // que Anterior recorra lo que de verdad se escuchó (como Spotify). Todo
      // lo demás -- incluido lo no sonado que estaba antes de la actual -- se
      // baraja en Next up.
      final Set<String> queued = state.trackIds.toSet();
      final List<String> played = <String>[
        for (final String id in _playedTrackIds)
          if (id != nowPlaying && queued.contains(id)) id,
      ];
      final Set<String> playedSet = played.toSet();
      final List<String> shuffledRest = _shuffledStartingWith(<String>[
        for (final String id in state.trackIds)
          if (!playedSet.contains(id)) id,
      ], nowPlaying);
      _shuffleEnabled = true;
      state = state.copyWith(
        trackIds: <String>[...played, ...shuffledRest],
        currentIndex: nowPlaying == null ? -1 : played.length,
      );
      return;
    }

    final List<String>? original = _orderBeforeShuffle;
    _shuffleEnabled = false;
    _orderBeforeShuffle = null;
    if (original == null) {
      return;
    }
    // Como Spotify (fuentes de terceros, foros): la pista actual sigue
    // sonando, "Next up" pasa a ser lo que la sigue en el orden original SIN
    // dar la vuelta, y lo que la precedía en el orden original queda del lado
    // de lo ya sonado. Si la actual era la última del orden original, "Next
    // up" queda vacío y es correcto. Antes se devolvía la cola entera al orden
    // original con la actual en su posición de entonces (defecto del owner con
    // Liked Songs, M10).
    //
    // Solo se restauran las pistas que sigan en la cola: entre medias el
    // usuario ha podido quitar alguna o añadir otras nuevas, y esas van al
    // final conservando su orden de llegada.
    final Set<String> stillQueued = state.trackIds.toSet();
    final int pivot = nowPlaying == null ? -1 : original.indexOf(nowPlaying);
    final List<String> before = <String>[
      for (final String id in original.sublist(0, pivot < 0 ? 0 : pivot))
        if (stillQueued.contains(id)) id,
    ];
    final List<String> after = <String>[
      for (final String id in original.sublist(pivot + 1))
        if (stillQueued.contains(id) && id != nowPlaying) id,
    ];
    final List<String> restored = <String>[...before, ?nowPlaying, ...after];
    final Set<String> restoredSet = restored.toSet();
    restored.addAll(
      state.trackIds.where((String id) => !restoredSet.contains(id)),
    );

    state = state.copyWith(
      trackIds: restored,
      currentIndex: nowPlaying == null ? -1 : before.length,
    );
  }

  /// `true` si la cola está en orden aleatorio.
  bool get isShuffled => _shuffleEnabled;

  bool _shuffleEnabled = false;

  /// Ids que han sido pista actual en esta cola, en orden. Se vacía con cada
  /// setQueue. Volver atrás a una ya sonada recorta el historial en ella (lo
  /// que había detrás vuelve a ser futuro), así no se duplican ids.
  final List<String> _playedTrackIds = <String>[];

  void _recordNowPlaying() {
    final String? id = nowPlayingTrackId;
    if (id == null) {
      return;
    }
    final int seen = _playedTrackIds.indexOf(id);
    if (seen >= 0) {
      _playedTrackIds.removeRange(seen + 1, _playedTrackIds.length);
      return;
    }
    _playedTrackIds.add(id);
  }

  List<String>? _orderBeforeShuffle;

  /// Baraja [ids] dejando [first] (si se da) en cabeza y el resto detrás,
  /// incluido lo que estaba antes de [first] en el orden original. Sin
  /// [first] se baraja todo.
  ///
  /// Fisher-Yates con el [Random] de [shuffleRandomProvider]: cada barajado
  /// sale distinto en producción y determinista en las pruebas.
  List<String> _shuffledStartingWith(List<String> ids, String? first) {
    final List<String> rest = List<String>.of(ids);
    if (first != null) {
      rest.remove(first);
    }
    final Random random = ref.read(shuffleRandomProvider);
    for (int i = rest.length - 1; i > 0; i--) {
      final int j = random.nextInt(i + 1);
      final String tmp = rest[i];
      rest[i] = rest[j];
      rest[j] = tmp;
    }
    return <String>[?first, ...rest];
  }

  /// Salta directamente a [index] sin tocar el orden de la cola.
  void jumpTo(int index) {
    if (index < 0 || index >= state.trackIds.length) {
      return;
    }
    state = state.copyWith(currentIndex: index);
    _recordNowPlaying();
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

/// Fuente de azar del aleatorio. Una sola instancia viva: cada barajado
/// consume números distintos, como Spotify. Las pruebas la sustituyen por un
/// `Random(semilla)` para que el orden sea reproducible.
final Provider<Random> shuffleRandomProvider = Provider<Random>(
  (Ref ref) => Random(),
);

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
