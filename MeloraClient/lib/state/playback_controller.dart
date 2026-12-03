/// Controlador de reproducción: pista actual, estado de reproducción,
/// posición, shuffle, repeat, volumen y mute
/// (`m0-client-architecture.md` §6, bloque B3b).
///
/// Este controlador sigue siendo la **única** fuente que lee la interfaz
/// (`D-124`): lo que cambia según la pista es de dónde saca la posición, no
/// quién la expone. Para una pista mock de M0 (`track.assetId == null`) la
/// posición sigue viniendo del reloj simulado de siempre, avanzado con un
/// planificador determinista inyectable, igual que `toast_controller.dart`.
/// Para una pista real (`track.assetId != null`) la posición se lee de
/// [RealAudioPlayback] (`state/real_audio_playback_provider.dart`), que es
/// quien de verdad conoce el motor -- este controlador no vuelve a sumar el
/// intervalo del tick por su cuenta en ese caso, para no inventar un segundo
/// reloj que pueda discrepar del motor (ése fue el defecto `D-122`: dos
/// mitades del mismo indicador con fuentes distintas).
///
/// La duración, en cambio, nunca viene del motor (`AudioEngine` no la
/// expone): sigue viniendo de `Track.duration` igual para pistas reales y
/// simuladas (ver [playTrack]).
///
/// Coordinación con la cola (sin ciclos): [QueueController] es la dueña del
/// orden de pistas y del índice actual; este controlador es el dueño de la
/// posición y del estado de reproducción. `next()`/`previous()` piden a la
/// cola que cambie de índice (`jumpTo`) y luego reproducen la pista que
/// queda como "now playing"; la cola nunca conoce ni llama a este
/// controlador, así que la dependencia va en un solo sentido.
///
/// Riverpod 3: `Notifier` + `NotifierProvider`, `Ref` no genérico.
library;

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';

import 'package:flutter/widgets.dart';

import '../app/theme/melora_shell.dart';
import '../domain/playback_context.dart';
import '../domain/track.dart';
import '../playback/real_audio_playback.dart';
import '../playback/session_volume.dart';
import '../playback/session_volume_sync.dart';
import 'polling_lifecycle.dart';
import 'catalog_controller.dart';
import 'queue_controller.dart';
import 'real_audio_playback_provider.dart';
import 'session_controller.dart';

/// Modo de repetición del reproductor.
enum RepeatMode { off, all, one }

/// Resultado de [PlaybackController.requestPlay] (`D-09`).
enum PlayRequestOutcome {
  /// La pista estaba disponible: se ha empezado a reproducir.
  playing,

  /// La pista no está disponible: la UI debe pedir confirmación antes de
  /// crear una solicitud de descarga.
  confirmDownload,

  /// Ya existe una solicitud de descarga en curso para esta pista y este
  /// usuario: no se crea una segunda, la UI debe llevar al usuario a ver
  /// el progreso existente.
  showDownloadProgress,
}

/// Intervalo del avance simulado de la posición: 1 segundo simulado por
/// cada tick, nunca ligado al reloj real (`DateTime.now()` está prohibido
/// aquí).
const Duration playbackTickInterval = Duration(seconds: 1);

/// Tope de reintentos de la misma pista tras fallos consecutivos del motor,
/// antes de parar y avisar (investigación del owner, 2026-10-13,
/// `look-at-spotify-first.md`; D-140): el patrón que el sector usa para
/// acotar un bucle de fallos es un contador de fallos consecutivos con
/// tope, no juzgar la primera vez que falla como si ya fuera el fallo
/// definitivo -- eso fue el intento rechazado por el owner (un umbral de
/// 1 segundo de reproducción, que además atacaba el síntoma equivocado).
///
/// El patrón del sector sugiere ligar el tope a un tamaño grande, pero aquí
/// no se adopta: una pista que no carga nunca (fichero corrupto, ticket
/// siempre denegado) se reintentaría indefinidamente, a ritmo de red --
/// exactamente el bucle que se quiere evitar. Un número fijo pequeño acota
/// el daño.
///
/// Es criterio, no medición: tres intentos. Uno solo no distinguiría un
/// corte de red pasajero (ya cubierto aparte por el reintento del vigía en
/// `RealAudioPlayback._retriedThisStall`) de una pista rota; tres ya no
/// pueden ser casualidad y siguen siendo rápidos de agotar a ritmo de red,
/// sin dejar sonar un silencio largo disfrazado de progreso.
const int maxConsecutiveRealPlaybackFailures = 3;

/// Planifica el próximo avance de posición. Mismo patrón que
/// `toast_controller.dart#ToastScheduler`: en producción es un `Timer`
/// real; en tests se sustituye por un planificador manual que el test
/// dispara a voluntad, para no depender del reloj real.
typedef PlaybackScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realPlaybackScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

final Provider<PlaybackScheduler> playbackSchedulerProvider =
    Provider<PlaybackScheduler>((Ref ref) => realPlaybackScheduler);

/// Estado inmutable de la sesión de reproducción.
class PlaybackSessionState {
  const PlaybackSessionState({
    this.currentTrackId,
    this.track,
    required this.playbackState,
    required this.position,
    required this.duration,
    required this.shuffle,
    required this.repeat,
    required this.volume,
    required this.muted,
    this.playingFromLabel,
    this.playingFromRouteTarget,
    this.playbackContext = PlaybackContext.other,
    this.playbackId = 0,
  });

  /// Estado inicial: nada reproduciéndose.
  const PlaybackSessionState.initial()
    : currentTrackId = null,
      track = null,
      playbackState = PlaybackState.idle,
      position = Duration.zero,
      duration = Duration.zero,
      shuffle = false,
      repeat = RepeatMode.off,
      volume = 1.0,
      muted = false,
      playingFromLabel = null,
      playingFromRouteTarget = null,
      playbackContext = PlaybackContext.other,
      playbackId = 0;

  final String? currentTrackId;

  /// Pista que suena ahora, si quien llamó a `playTrack` la tenía a mano.
  /// Existe para que la UI (el mini-player, sobre todo) no dependa de
  /// volver a encontrar la pista en el catálogo simulado de M0: una pista
  /// que viene del servidor nunca está ahí, y además esto sigue funcionando
  /// después de navegar fuera de la pantalla que la cargó. `null` cuando
  /// nadie la pasó; en ese caso la UI cae al catálogo simulado, igual que
  /// antes.
  final Track? track;
  final PlaybackState playbackState;
  final Duration position;
  final Duration duration;
  final bool shuffle;
  final RepeatMode repeat;
  final double volume;
  final bool muted;

  /// Contexto de "Playing from" (por ejemplo, "Playlist · Rock Classics").
  /// Se fija al reproducir explícitamente con contexto y se conserva al
  /// avanzar dentro de la misma cola.
  final String? playingFromLabel;
  final String? playingFromRouteTarget;

  /// Origen tipado de esta reproducción (M8 C1). A diferencia de
  /// [playingFromLabel], no se hereda: `playTrack` sin contexto es `other`;
  /// solo el avance de cola y el reintento lo repiten a propósito.
  final PlaybackContext playbackContext;

  /// Identifica cada reproduccion (M8 C3, `m8-library.md` 2.3.1): cambia en
  /// `playTrack` (tambien avance, retroceso, encadenado y reintento), en cada
  /// vuelta de repetir-una y al terminar la ultima pista sin siguiente; no
  /// cambia con pausa, reanudar ni `seek`.
  final int playbackId;

  /// Copia con reemplazo parcial de los campos que cambian en su sitio
  /// (posición, estado, shuffle, repeat, volumen, mute). `currentTrackId`,
  /// `track`, `playingFromLabel` y `playingFromRouteTarget` solo cambian
  /// construyendo un [PlaybackSessionState] nuevo directamente (mismo
  /// convenio que `SessionState` en `session_controller.dart`), porque son
  /// nulos y `copyWith` con `??` no puede limpiarlos.
  PlaybackSessionState copyWith({
    PlaybackState? playbackState,
    Duration? position,
    Duration? duration,
    bool? shuffle,
    RepeatMode? repeat,
    double? volume,
    bool? muted,
    int? playbackId,
  }) {
    return PlaybackSessionState(
      currentTrackId: currentTrackId,
      track: track,
      playbackState: playbackState ?? this.playbackState,
      position: position ?? this.position,
      duration: duration ?? this.duration,
      shuffle: shuffle ?? this.shuffle,
      repeat: repeat ?? this.repeat,
      volume: volume ?? this.volume,
      muted: muted ?? this.muted,
      playingFromLabel: playingFromLabel,
      playingFromRouteTarget: playingFromRouteTarget,
      playbackContext: playbackContext,
      playbackId: playbackId ?? this.playbackId,
    );
  }

  @override
  bool operator ==(Object other) {
    if (identical(this, other)) {
      return true;
    }
    return other is PlaybackSessionState &&
        other.currentTrackId == currentTrackId &&
        other.track == track &&
        other.playbackState == playbackState &&
        other.position == position &&
        other.duration == duration &&
        other.shuffle == shuffle &&
        other.repeat == repeat &&
        other.volume == volume &&
        other.muted == muted &&
        other.playingFromLabel == playingFromLabel &&
        other.playingFromRouteTarget == playingFromRouteTarget &&
        other.playbackContext == playbackContext &&
        other.playbackId == playbackId;
  }

  @override
  int get hashCode => Object.hash(
    currentTrackId,
    track,
    playbackState,
    position,
    duration,
    shuffle,
    repeat,
    volume,
    muted,
    playingFromLabel,
    playingFromRouteTarget,
    playbackContext,
    playbackId,
  );

  @override
  String toString() =>
      'PlaybackSessionState(currentTrackId: '
      '$currentTrackId, playbackState: $playbackState, position: $position)';

  /// Si [trackId] es la pista que este reproductor local tiene cargada **y**
  /// en marcha ahora mismo (`D-122`).
  ///
  /// Es la fuente para la mitad del indicador "esto está sonando" que anima
  /// el ecualizador. Nunca debe mirarse `TrackListItem.playbackState` para
  /// esto: ese campo es la foto que trae el servidor, y en v1 el cliente no
  /// le informa de lo que reproduce aquí, así que para un catálogo del
  /// servidor se quedaría congelado en `idle` para siempre.
  bool isPlayingTrackId(String? trackId) =>
      trackId != null &&
      trackId == currentTrackId &&
      playbackState == PlaybackState.playing;
}

class PlaybackController extends Notifier<PlaybackSessionState> {
  /// Generación del avance de posición. Se incrementa cada vez que se
  /// arranca un nuevo tramo de reproducción (nueva pista, reanudar tras
  /// pausa) para invalidar cualquier tick todavía pendiente del tramo
  /// anterior. Un tick que se reprograma a sí mismo (mismo tramo, sigue
  /// sonando lo mismo) **no** incrementa la generación: por eso el avance
  /// de posición es continuo en vez de cortarse cada segundo.
  int _generation = 0;

  /// Si alguna vez se ha empezado a reproducir una pista real en esta
  /// sesión del controlador.
  ///
  /// Sirve solo para decidir si es seguro tocar `realAudioPlaybackProvider`
  /// -- la primera lectura construye `JustAudioEngine` (M17 P7), que en
  /// pruebas que no sustituyen ese provider revienta por depender de un
  /// `MethodChannel` real. **No** es la autoridad sobre si hay audio real
  /// cargado ahora mismo -- esa es `RealAudioPlayback.hasLoadedTrack`
  /// (ver [_engineHasRealAudioLoaded]), consultada solo cuando esta bandera
  /// ya dice que tocar el provider es seguro. Una vez en `true` se queda
  /// así: el provider, construido una vez, se puede volver a leer sin
  /// riesgo.
  ///
  /// **De qué depende que esto sea seguro, y no es local a este fichero:**
  /// la bandera es por *notifier*, así que una frontera de sesión la
  /// devuelve a `false` mientras el motor, que vive en el contenedor raíz,
  /// sobrevive. Eso dejaría a `_engineHasRealAudioLoaded` diciendo `false`
  /// con el motor aún cargado con la pista del usuario anterior -- la
  /// cadena que la auditoría de seguridad del 2026-10-13 trazó hasta que
  /// el siguiente usuario reanudaba la pista del anterior. Lo que la cierra
  /// es que `SessionController._clearUserScopedState` **para el motor**
  /// antes de invalidar este provider. Si alguien añade un segundo sitio
  /// que invalide `playbackControllerProvider` sin parar el motor, la
  /// reabre en silencio.
  bool _everTouchedRealAudio = false;

  /// Sincronía con el volumen de la sesión del sistema; `null` hasta que se
  /// necesita, y siempre `null` donde no hay sesión (ADR-0026).
  SessionVolumeSync? _sessionSync;
  _SessionLifecycleObserver? _lifecycleObserver;

  /// Si el usuario ha tocado volumen o silencio: sólo entonces se impone a la
  /// sesión; si no, manda el volumen que Windows ya tiene para la app.
  bool _volumeChosenByUser = false;

  /// La ventana no se ve (ciclo de vida): el sondeo del mezclador está parado.
  bool _windowHidden = false;

  /// Fallos de motor consecutivos sin que nada haya sonado de verdad entre
  /// medias (`maxConsecutiveRealPlaybackFailures`). Solo lo toca el camino
  /// real: una pista mock de M0 nunca falla, así que nunca llega a
  /// [_handleRealPlaybackFailed].
  ///
  /// Se repone a cero en [_handleTrackEnded] -- "algo sonó bien" -- y
  /// también al llegar al tope (ver [_handleRealPlaybackFailed]): una vez
  /// que se agotan los reintentos y se avisa, un reintento manual posterior
  /// (`togglePlayPause` en `error`) merece su propio presupuesto, no
  /// arrancar ya en el tope.
  ///
  /// También se repone, sin esperar a un final legítimo, en cualquier punto
  /// donde se compruebe que el tramo que se deja atrás sí llegó a sonar lo
  /// bastante (`RealAudioPlayback.hasProgressedSignificantly`, M18 revisión,
  /// hallazgo "parada falsa"): dentro de [_handleRealPlaybackFailed], si el fallo
  /// llegó después de haber sonado (el estancamiento del vigía a mitad de
  /// pista, tras minutos de audio real, no es un "fallo sin sonar"); y
  /// dentro de [playTrack], si se abandona a mano una pista real que ya
  /// había sonado lo suficiente antes de que el usuario eligiera otra. Sin
  /// esto, estancamientos o abandonos repartidos a lo largo de toda una
  /// sesión -- con minutos de música real entre medias -- agotaban el mismo
  /// presupuesto que un fichero corrupto que nunca llega a sonar, y paraban
  /// la reproducción sin que hubiera un bucle real que acotar.
  int _consecutiveRealPlaybackFailures = 0;

  @override
  PlaybackSessionState build() {
    // Riverpod reutiliza este Notifier al invalidar el provider (cierre de
    // sesión): sin esto, el sondeo y el valor deseado de la sesión anterior
    // sobrevivirían y pisarían el volumen de Windows con el 1.0 inicial.
    ref.onDispose(_resetSessionVolumeState);
    return const PlaybackSessionState.initial();
  }

  void _resetSessionVolumeState() {
    final _SessionLifecycleObserver? observer = _lifecycleObserver;
    if (observer != null) {
      WidgetsBinding.instance.removeObserver(observer);
    }
    _sessionSync?.dispose();
    _lifecycleObserver = null;
    _sessionSync = null;
    _volumeChosenByUser = false;
    _windowHidden = false;
    _everTouchedRealAudio = false;
  }

  /// Reproduce [trackId] directamente. No toca la cola en absoluto: si
  /// [trackId] no pertenece a la cola actual, la cola no se reinicia ni se
  /// reordena, solo cambia lo que suena.
  ///
  /// [track], si se da, es la pista que ya tiene a mano quien llama (por
  /// ejemplo, `item.track` de una fila de `DetailScaffold`): se guarda tal
  /// cual en el estado para que la UI (el mini-player, sobre todo) no tenga
  /// que volver a buscarla en el catálogo simulado de M0, donde una pista
  /// del servidor nunca está. Si no se da, el estado se queda sin `track` y
  /// quien lo lea decide su propio respaldo -- la duración, en cambio, sigue
  /// intentando resolverse de ese catálogo igual que antes, porque no tiene
  /// otra fuente cuando nadie da la pista.
  void playTrack(
    String trackId, {
    Track? track,
    String? fromLabel,
    String? fromRouteTarget,
    PlaybackContext context = PlaybackContext.other,
  }) {
    final Duration duration =
        track?.duration ??
        ref
            .read(catalogControllerProvider.notifier)
            .trackById(trackId)
            ?.duration ??
        Duration.zero;

    state = PlaybackSessionState(
      currentTrackId: trackId,
      track: track,
      playbackState: PlaybackState.playing,
      position: Duration.zero,
      duration: duration,
      shuffle: state.shuffle,
      repeat: state.repeat,
      volume: state.volume,
      muted: state.muted,
      // Si no se da contexto nuevo, se conserva el que ya hubiera (por
      // ejemplo, al avanzar dentro de la misma cola con `next()`).
      playingFromLabel: fromLabel ?? state.playingFromLabel,
      playingFromRouteTarget: fromRouteTarget ?? state.playingFromRouteTarget,
      playbackContext: context,
      playbackId: state.playbackId + 1,
    );

    final String? newAssetId = track?.assetId;

    // Si el motor sigue teniendo cargada una pista real que ya no es la que
    // empieza a sonar ahora, hay que callarlo aquí: este método siempre se
    // ejecuta antes de que nada (encadenado o pulsación explícita) le pida
    // al motor que cargue la pista siguiente, así que nada más vuelve a
    // tener autoridad para pararlo si no se hace aquí -- ése era el defecto
    // confirmado (audio viejo sonando para siempre tras "siguiente").
    // Preguntar primero `_everTouchedRealAudio` evita tocar
    // `realAudioPlaybackProvider` cuando nunca ha hecho falta.
    if (_everTouchedRealAudio &&
        _realAudioPlayback.loadedAssetId != null &&
        _realAudioPlayback.loadedAssetId != newAssetId) {
      // Se abandona a mano una pista real sin esperar a su final -- si de
      // verdad sonó lo bastante (progreso real de posición por encima de
      // `significantPlaybackProgress`, `hasProgressedSignificantly`, no
      // el reloj de `hasPlayedLongEnough`: ver el hallazgo alto de la
      // revisión de M18 en `real_audio_playback.dart`, endurecido por el
      // hallazgo medio de la auditoría de seguridad), cuenta igual que un
      // final legítimo para el presupuesto de fallos consecutivos. Sin
      // esto, elegir otra pista a mano tras escuchar la actual casi entera
      // dejaba el próximo fallo gastando un presupuesto viejo que no le
      // correspondía (M18 revisión, segunda cara del hallazgo "parada
      // falsa"). Se pregunta antes de `stop()`, no después, aunque `stop()`
      // no toque esa señal -- preguntar primero deja la lectura atada al
      // tramo que de verdad se abandona, sin depender de qué detalle
      // interno de `stop()` sobreviva mañana.
      if (_realAudioPlayback.hasProgressedSignificantly) {
        _consecutiveRealPlaybackFailures = 0;
      }
      unawaited(_realAudioPlayback.stop());
    }

    if (newAssetId != null) {
      // Solo se toca `realAudioPlaybackProvider` para una pista real: igual
      // que `togglePlayPause`/`seek`, no hace falta construir el motor para
      // una pista del catálogo simulado de M0 (y en pruebas que no
      // sustituyen ese provider, construirlo sin querer revienta por
      // depender de un `MethodChannel` real). El final de verdad lo señala
      // el motor (D-126) -- ver `_handleRealTrackEnded`.
      _everTouchedRealAudio = true;
      _realAudioPlayback.setOnTrackEnded(_handleRealTrackEnded);
      _realAudioPlayback.setOnPlaybackFailed(_handleRealPlaybackFailed);
      if (!_startSessionVolumeSync()) {
        unawaited(
          _realAudioPlayback.setVolume(state.muted ? 0.0 : state.volume),
        );
      }
    }

    _generation++;
    _scheduleTick();
  }

  /// `D-09`: decide si se puede reproducir directamente, si hace falta
  /// pedir confirmación de descarga, o si ya hay una descarga en curso
  /// para este usuario.
  ///
  /// [projectedAvailability] ya viene proyectada por usuario (ver
  /// `domain/track_list.dart#projectAvailabilityForUser`): si el valor no
  /// es `notAvailable` ni `available`, solo puede ser porque el visor ya es
  /// el solicitante (o puede ver la cola global), así que cualquier estado
  /// intermedio (`matching`, `queued`, `downloading`, `needsPick`,
  /// `failed`) implica que ya existe una solicitud y hay que llevar al
  /// usuario a verla, nunca crear una segunda.
  PlayRequestOutcome requestPlay(
    String trackId,
    Availability projectedAvailability, {
    Track? track,
    PlaybackContext context = PlaybackContext.other,
  }) {
    switch (projectedAvailability) {
      case Availability.available:
        playTrack(trackId, track: track, context: context);
        return PlayRequestOutcome.playing;
      case Availability.notAvailable:
        return PlayRequestOutcome.confirmDownload;
      case Availability.matching:
      case Availability.needsPick:
      case Availability.queued:
      case Availability.downloading:
      case Availability.failed:
        return PlayRequestOutcome.showDownloadProgress;
    }
  }

  void togglePlayPause() {
    if (state.playbackState == PlaybackState.playing) {
      pause();
    } else {
      play();
    }
  }

  /// Pausa si está sonando; en cualquier otro estado (o sin pista) no hace
  /// nada. Es idempotente a propósito: un botón de auricular o una
  /// notificación del sistema puede llegar dos veces, y repetir "pausa" no
  /// debe convertirse en "reanuda" (ADR-0047 §2).
  void pause() {
    if (state.currentTrackId == null ||
        state.playbackState != PlaybackState.playing) {
      return;
    }
    _generation++;
    state = state.copyWith(playbackState: PlaybackState.paused);
    if (_engineHasRealAudioLoaded) {
      unawaited(_realAudioPlayback.pause());
    }
  }

  /// Reanuda (o reintenta tras un error) si no está sonando; si ya suena, o
  /// no hay pista, no hace nada. Idempotente por la misma razón que [pause].
  void play() {
    if (state.currentTrackId == null ||
        state.playbackState == PlaybackState.playing) {
      return;
    }
    if (state.playbackState == PlaybackState.error) {
      // El motor ya olvidó la pista (`_handleRealPlaybackFailed` llamó a
      // `stop()`): no hay nada que reanudar con `resume()`. Pulsar play
      // aquí reintenta la carga desde cero -- mismo camino que la primera
      // vez (`playRealAudioForAsset`, usado también por
      // `_playRealAudioIfAvailable` en `detail_scaffold.dart`), para no
      // duplicar esa guarda aquí. Solo una pista real llega a `error`
      // (`_handleRealPlaybackFailed` exige `_isRealTrack`), así que
      // `state.track?.assetId` no debería ser nulo -- se comprueba de
      // todos modos porque el tipo es anulable.
      final String? assetId = state.track?.assetId;
      if (assetId == null) {
        return;
      }
      state = state.copyWith(
        playbackState: PlaybackState.playing,
        position: Duration.zero,
      );
      _generation++;
      unawaited(_startRealAudioAndReconcile(assetId));
      _scheduleTick();
      return;
    }
    state = state.copyWith(playbackState: PlaybackState.playing);
    _generation++;
    if (_engineHasRealAudioLoaded) {
      unawaited(_realAudioPlayback.resume());
    }
    _scheduleTick();
  }

  /// Pide a la cola que avance de índice y reproduce lo que quede como
  /// "now playing". Si no hay siguiente (cola vacía o última pista sin
  /// `repeat == all`), el botón no hace nada: ver [_finishWithNothingToChain].
  ///
  /// Si la pista a la que se salta es real y la cola conoce su `assetId`
  /// (`QueueController.trackForTrackId`), también le pide al motor que la
  /// cargue y arranque -- antes esto solo cambiaba el índice y dejaba al
  /// usuario viendo la pista nueva con el reloj clavado en 0:00 (defecto
  /// medido, 2026-10-13).
  void next() => _advanceQueue(wrapAtEnd: state.repeat == RepeatMode.all);

  /// Simétrico de [next] hacia atrás: si no hay anterior (cola vacía o
  /// primera pista sin `repeat == all`), tampoco hace nada. Igual que [next],
  /// arranca audio real si la pista a la que vuelve lo tiene.
  void previous() => _retreatQueue(wrapAtEnd: state.repeat == RepeatMode.all);

  /// [firedByTrackEnd] distingue "la pista terminó sola" de "el usuario
  /// pulsó siguiente": [_finishWithNothingToChain] solo actúa (pausar una
  /// pista real al final natural, o parar del todo) en el primer caso. Pulsar
  /// "siguiente" explícitamente sin que haya nada en esa dirección (owner,
  /// 2026-10-13) deja el reproductor exactamente como estaba -- mismo
  /// `playbackState`, misma pista, nada mandado al motor -- en vez de parar,
  /// que era el defecto reportado (pulsar siguiente en el final de la cola
  /// vaciaba el reproductor).
  ///
  /// Cuando sí hay una pista siguiente, en cambio, [firedByTrackEnd] ya **no**
  /// cambia nada: se encadena audio real igual si vino de una pulsación que
  /// si vino del final natural (owner, 2026-10-13, revierte D-125). Este
  /// parámetro solo sigue existiendo para la rama de "no hay nada que
  /// encadenar", arriba.
  void _advanceQueue({required bool wrapAtEnd, bool firedByTrackEnd = false}) {
    if (_tryAdvanceQueueIndex(wrapAtEnd: wrapAtEnd)) {
      return;
    }
    _finishWithNothingToChain(firedByTrackEnd: firedByTrackEnd);
  }

  /// Mueve la cola a la pista siguiente y la reproduce. Devuelve `false` sin
  /// tocar nada -- ni cola, ni estado, ni motor -- si no había nada a lo que
  /// encadenar (cola vacía, o última pista sin `wrapAtEnd`): deja que quien
  /// llama decida qué hacer con "nada que encadenar", porque [_advanceQueue]
  /// (final natural o "siguiente" explícito) decide qué hacer en ese caso.
  /// Desde D-140 [_handleRealPlaybackFailed] ya no la usa: un fallo
  /// reintenta la misma pista.
  ///
  /// La promesa de "sin tocar nada" es exacta en los dos primeros `return
  /// false` (cola vacía; última pista sin `wrapAtEnd`), los únicos que hoy
  /// pueden ocurrir: `newIndex` sale de este mismo método, siempre dentro de
  /// `[0, trackIds.length)`, así que `queue.jumpTo(newIndex)` -- cuya
  /// validación interna de rango es la que haría fallar `nowPlayingTrackId`
  /// -- nunca deja `nowPlayingTrackId` en `null` para un `newIndex` que este
  /// método mismo calculó. El tercer `return false`, tras `jumpTo`, es
  /// defensivo contra ese caso hoy inalcanzable (no una regresión: el orden
  /// ya era este antes del refactor) -- si alguna vez `QueueController`
  /// deja de garantizar esa relación, sí tocaría cola antes de devolver
  /// `false`.
  bool _tryAdvanceQueueIndex({required bool wrapAtEnd}) {
    final QueueController queue = ref.read(queueControllerProvider.notifier);
    final QueueState queueState = ref.read(queueControllerProvider);
    if (queueState.trackIds.isEmpty) {
      return false;
    }
    int newIndex = queueState.currentIndex + 1;
    if (newIndex >= queueState.trackIds.length) {
      if (!wrapAtEnd) {
        return false;
      }
      newIndex = 0;
    }
    queue.jumpTo(newIndex);
    final String? nextId = queue.nowPlayingTrackId;
    if (nextId == null) {
      return false;
    }
    final Track? nextTrack = queue.trackForTrackId(nextId);
    playTrack(nextId, track: nextTrack, context: state.playbackContext);
    // D-125 revertida (owner, 2026-10-13): "que siga sonando la siguiente"
    // en vez de parar al terminar una pista con otra en cola. Antes esta
    // llamada estaba condicionada a `!firedByTrackEnd`; ahora se pide
    // siempre, tanto si vino de una pulsación explícita de "siguiente" como
    // del final natural de la pista -- `playTrack`, arriba, ya calló el
    // motor viejo si hacía falta, y si `nextTrack` no tiene `assetId` (pista
    // mock o la cola no conoce el `assetId` real, D-136) esto es un no-op y
    // el tramo sigue por el reloj simulado de M0, igual que antes.
    //
    // Nota para D-138 (cola de dos listas): cuando exista una lista de
    // "siguiente" que el usuario llenó a mano, intercalada antes del
    // contexto de álbum/playlist, este es el punto donde esto tendría que
    // consultarla primero en vez de `queueState.trackIds` tal cual -- hoy
    // sigue siendo una sola lista a propósito.
    startRealAudioIfAvailable(nextTrack);
    return true;
  }

  /// Solo la llama [previous] (nunca el final natural de una pista, que no
  /// tiene sentido "hacia atrás"), así que quedarse sin anterior siempre deja
  /// el reproductor como estaba -- nunca llama a [stop]. Antes de este cambio
  /// sí lo hacía, que era el mismo defecto de [_advanceQueue] por el lado de
  /// "anterior": pulsar el botón en la primera pista de una cola vaciaba el
  /// reproductor en vez de no hacer nada.
  void _retreatQueue({required bool wrapAtEnd}) {
    final QueueController queue = ref.read(queueControllerProvider.notifier);
    final QueueState queueState = ref.read(queueControllerProvider);
    if (queueState.trackIds.isEmpty) {
      return;
    }
    int newIndex = queueState.currentIndex - 1;
    if (newIndex < 0) {
      if (!wrapAtEnd) {
        return;
      }
      newIndex = queueState.trackIds.length - 1;
    }
    queue.jumpTo(newIndex);
    final String? previousId = queue.nowPlayingTrackId;
    if (previousId == null) {
      return;
    }
    final Track? previousTrack = queue.trackForTrackId(previousId);
    playTrack(previousId, track: previousTrack, context: state.playbackContext);
    // A diferencia de `_advanceQueue`, nadie llama aquí con
    // `firedByTrackEnd` (ver el docstring de este método): "anterior" es
    // siempre una pulsación explícita, así que siempre puede arrancar audio
    // real si lo hay.
    startRealAudioIfAvailable(previousTrack);
  }

  /// Pide al motor que cargue y arranque [track] si es una pista real
  /// (`assetId` conocido). No-op para una pista mock de M0 o para una pista
  /// real cuyo `assetId` todavía no conoce la cola (ver el docstring de
  /// `QueueController._tracksById` para cuándo pasa eso).
  ///
  /// Comparte la guarda de `playRealAudioForAsset` (sin servidor conectado,
  /// no pide nada) en vez de duplicarla -- mismo motivo que
  /// `togglePlayPause` y `_playRealAudioIfAvailable` en `detail_scaffold.dart`.
  ///
  /// Público (segunda pieza del arreglo, 2026-10-13): el Play grande de
  /// álbum/playlist y tocar una pista en la cola (móvil y escritorio)
  /// necesitan exactamente el mismo disparo tras llamar a [playTrack], así
  /// que reutilizan este método en vez de copiar la guarda otra vez -- el
  /// comentario de `playRealAudioForAsset` ya anticipaba estos dos
  /// disparadores.
  void startRealAudioIfAvailable(Track? track) {
    final String? assetId = track?.assetId;
    if (assetId == null) {
      return;
    }
    unawaited(_startRealAudioAndReconcile(assetId));
  }

  /// Arranca audio real para [assetId] y, cuando la carga por fin termine
  /// (ticket por red, `load`, `seek` y "emitir" `play` -- ver
  /// `RealAudioPlayback.play`), reconcilia el resultado con lo que el
  /// usuario haya pedido mientras tanto.
  ///
  /// Cierra la ventana de la prioridad 1 (revisión M18): `RealAudioPlayback
  /// .play()` fija su pista cargada **síncronamente** y solo después espera
  /// el ticket antes de `load`/`seek`/`play` de verdad. Si en esa ventana el
  /// usuario pulsa pausa, `togglePlayPause` ya ve "hay algo cargado" (esa
  /// marca síncrona) y manda `pause()` a un motor que todavía no tiene nada
  /// que pausar -- no-op. `pause()` no incrementa la generación del motor a
  /// propósito (riesgo 1, `m18-playback-controls.md` §4: una pausa no es un
  /// estancamiento), así que nada invalida la carga en vuelo, y cuando el
  /// ticket vuelve el motor se pone a sonar de todas formas, ignorando la
  /// pausa que el usuario ya había pedido.
  ///
  /// El remedio vive aquí, a nivel de controlador, sin tocar ese contrato:
  /// se espera a que `play()` termine y entonces, si el estado que el
  /// usuario pidió mientras tanto ya no es `playing`, se manda `pause()` de
  /// verdad -- ahora sí con algo cargado que pausar. Puede sonar un instante
  /// antes de callarse (el motor ya emitió su `play()` dentro de la carga,
  /// `RealAudioPlayback._emitPlay` no se espera a propósito): es un defecto
  /// conocido y aceptado de este remedio, preferible al que arregla (la
  /// pista sonando entera e ignorando la pausa).
  ///
  /// Si el usuario pausa y vuelve a pulsar play **dentro** de esa misma
  /// ventana, el estado final es `playing` otra vez antes de que esto se
  /// resuelva: la condición de abajo ya es falsa, esta reconciliación no
  /// hace nada, y el motor se queda sonando -- que es lo correcto, porque
  /// nadie debe pausar una pista que el usuario ya volvió a pedir.
  ///
  /// También comprueba que el motor siga teniendo cargado este mismo
  /// [assetId]: si para cuando esto se resuelve ya hay otra pista real
  /// cargada (otro `play()` tomó el relevo -- `RealAudioPlayback.play()` ya
  /// se protege solo contra eso con su propia generación interna), esta
  /// reconciliación no debe tocar el motor: pausaría audio que no es el
  /// suyo.
  Future<void> _startRealAudioAndReconcile(String assetId) async {
    await playRealAudioForAsset(
      readBaseUrl: () => ref.read(sessionControllerProvider).server?.url,
      readPlayer: () => _realAudioPlayback,
      assetId: assetId,
    );
    if (!ref.mounted) {
      // El contenedor pudo desecharse mientras el ticket estaba en vuelo
      // (cierre de sesión -- `playbackControllerProvider` se invalida en
      // `session_controller.dart`, y la muerte de sesión completa esa
      // invalidación antes de que la petición que falló termine). Leer
      // `state` aquí abajo lanzaría `UnmountedRefException`, y como este
      // método se llama `unawaited`, quedaría como error asíncrono sin
      // capturar -- mismo criterio que `_onTick`, `_handleRealTrackEnded` y
      // `_handleRealPlaybackFailed`, más abajo en este fichero.
      return;
    }
    if (state.playbackState == PlaybackState.playing) {
      return;
    }
    if (_realAudioPlayback.loadedAssetId != assetId) {
      return;
    }
    unawaited(_realAudioPlayback.pause());
  }

  /// Reposiciona dentro de la pista actual. No reinicia el avance de
  /// posición: el próximo tick, si sigue reproduciendo, sencillamente suma
  /// un segundo a la posición ya reposicionada.
  void seek(Duration position) {
    if (state.playbackState == PlaybackState.error) {
      // Mismo criterio que el guard de `togglePlayPause`: el motor ya
      // olvidó la pista, así que mover la barra aquí sería arrastrarla
      // sobre un motor vacío sin que nada pueda ya darle play.
      return;
    }
    final Duration clamped = _clampToDuration(position);
    state = state.copyWith(position: clamped);
    if (_engineHasRealAudioLoaded) {
      unawaited(_realAudioPlayback.seek(clamped));
    }
  }

  /// Activa o desactiva el orden aleatorio.
  ///
  /// El reproductor solo guarda el interruptor; quien reordena es
  /// [QueueController], que es el dueño del orden. La dependencia sigue yendo
  /// en un solo sentido y el barajado es determinista (ver
  /// `QueueController.setShuffle`).
  void toggleShuffle() {
    final bool enabled = !state.shuffle;
    ref.read(queueControllerProvider.notifier).setShuffle(enabled);
    state = state.copyWith(shuffle: enabled);
  }

  void cycleRepeat() {
    final RepeatMode next = switch (state.repeat) {
      RepeatMode.off => RepeatMode.all,
      RepeatMode.all => RepeatMode.one,
      RepeatMode.one => RepeatMode.off,
    };
    state = state.copyWith(repeat: next);
  }

  void setVolume(double volume) {
    state = state.copyWith(volume: volume.clamp(0.0, 1.0));
    _applyVolumeToEngine();
  }

  void toggleMute() {
    state = state.copyWith(muted: !state.muted);
    _applyVolumeToEngine();
  }

  /// Igual que las demás órdenes al motor: solo si ya se tocó audio real, para
  /// no construir el motor en pruebas ni con pistas simuladas. Al empezar una
  /// pista real se vuelve a llamar, porque el motor se crea perezosamente con
  /// su volumen por defecto.
  ///
  /// Con sesión de volumen del sistema (Windows, ADR-0026) el volumen y el
  /// silencio van a esa sesión -- la fila del mezclador -- y el reproductor se
  /// queda al 100 %: la curva cúbica de mpv hacía casi inaudible el 50 %.
  void _applyVolumeToEngine() {
    final SessionVolumeSync? sync = _sessionVolumeSync();
    if (sync != null) {
      _volumeChosenByUser = true;
      sync.request(volume: state.volume, muted: state.muted);
      return;
    }
    if (!_everTouchedRealAudio) {
      return;
    }
    unawaited(_realAudioPlayback.setVolume(state.muted ? 0.0 : state.volume));
  }

  /// Sesión de volumen del sistema, o `null` donde no existe (Android...).
  SessionVolumeSync? _sessionVolumeSync() {
    final SessionVolumeSync? existing = _sessionSync;
    if (existing != null) {
      return existing;
    }
    final SessionVolume? session = ref.read(sessionVolumeProvider);
    if (session == null) {
      return null;
    }
    final SessionVolumeSync created = SessionVolumeSync(
      session: session,
      onMixerChanged: (double volume, bool muted) {
        state = state.copyWith(volume: volume, muted: muted);
      },
    );
    final _SessionLifecycleObserver observer = _SessionLifecycleObserver(
      _handleLifecycleForSessionVolume,
    );
    WidgetsBinding.instance.addObserver(observer);
    _windowHidden = shouldPausePolling(
      WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed,
      MeloraShell.desktop,
    );
    _lifecycleObserver = observer;
    _sessionSync = created;
    return created;
  }

  /// Al empezar audio real: comienza el sondeo del mezclador (si la ventana
  /// se ve) y, si el usuario ya había elegido volumen, lo aplica. Si no, la
  /// primera lectura adopta el volumen que Windows ya tiene para la app.
  bool _startSessionVolumeSync() {
    final SessionVolumeSync? sync = _sessionVolumeSync();
    if (sync == null) {
      return false;
    }
    // El dispositivo de salida pudo cambiar desde la última pista.
    sync.relocate();
    if (_volumeChosenByUser) {
      sync.request(volume: state.volume, muted: state.muted);
    }
    if (!_windowHidden) {
      sync.resume();
    }
    return true;
  }

  void _handleLifecycleForSessionVolume(AppLifecycleState lifecycle) {
    applyPollingLifecycle(
      lifecycle,
      MeloraShell.desktop,
      pause: () {
        _windowHidden = true;
        _sessionSync?.pause();
      },
      resume: () {
        _windowHidden = false;
        if (_everTouchedRealAudio) {
          _sessionSync?.resume();
        }
      },
    );
  }

  void stop() {
    _generation++;
    if (_engineHasRealAudioLoaded) {
      unawaited(_realAudioPlayback.stop());
    }
    state = PlaybackSessionState(
      currentTrackId: null,
      track: null,
      playbackState: PlaybackState.idle,
      position: Duration.zero,
      duration: Duration.zero,
      shuffle: state.shuffle,
      repeat: state.repeat,
      volume: state.volume,
      muted: state.muted,
      playingFromLabel: state.playingFromLabel,
      playingFromRouteTarget: state.playingFromRouteTarget,
      playbackContext: state.playbackContext,
      playbackId: state.playbackId,
    );
  }

  /// Si la pista que describe el estado ahora mismo es una pista real
  /// (`D-124`): tiene `assetId`, así que su reloj de posición lo lleva el
  /// motor y el reloj simulado de M0 no debe tocarla.
  ///
  /// Pregunta a `state.track` -- es la única fuente de esta pregunta --
  /// nunca a `RealAudioPlayback.hasLoadedTrack`: son dos preguntas
  /// distintas ("¿qué tipo de pista es?" contra "¿tiene el motor algo
  /// cargado ahora mismo?", esta última es [_engineHasRealAudioLoaded]).
  /// Confundirlas fue el defecto: una pista real cuyo motor nunca llegó a
  /// cargar (el botón grande de Play de un álbum/playlist en
  /// `detail_scaffold.dart`, que nunca pasa por `_playRealAudioIfAvailable`)
  /// caía en la rama del reloj simulado -- la posición avanzaba 1s por tick
  /// con el motor mudo, y al llegar a `state.duration` terminaba saltando
  /// sola a la siguiente pista.
  bool get _isRealTrack => state.track?.assetId != null;

  /// Si el motor tiene audio real cargado ahora mismo (`ADR-0011` §7.1).
  ///
  /// Pregunta a `RealAudioPlayback.hasLoadedTrack` -- la autoridad real --
  /// para las **órdenes** al motor (pausar, reanudar, buscar, parar): sin
  /// nada cargado no hay a quién darle la orden. El `&&` evita tocar
  /// `realAudioPlaybackProvider` cuando nunca se ha reproducido una pista
  /// real en esta sesión (necesario para no construir el motor en pruebas
  /// que no sustituyen ese provider). Usar esto en vez de `state.track` para
  /// las órdenes fue el arreglo que cerró el defecto alto de "siguiente"/
  /// "anterior" dejando el motor sonando para siempre -- no lo rompas. No
  /// usar esto para decidir de dónde sale el número que avanza la barra:
  /// esa pregunta es [_isRealTrack].
  bool get _engineHasRealAudioLoaded =>
      _everTouchedRealAudio && _realAudioPlayback.hasLoadedTrack;

  RealAudioPlayback get _realAudioPlayback =>
      ref.read(realAudioPlaybackProvider);

  Duration _clampToDuration(Duration position) {
    if (position < Duration.zero) {
      return Duration.zero;
    }
    if (position > state.duration) {
      return state.duration;
    }
    return position;
  }

  void _scheduleTick() {
    if (state.duration <= Duration.zero) {
      // Pista que no está en el catálogo: sin duración no hay progreso que
      // simular, y programar el tick sería un bucle infinito, porque el
      // primer tick ya cumpliría `position >= duration` y con
      // `RepeatMode.one` volvería a empezar sin fin.
      return;
    }
    final int tickGeneration = _generation;
    final PlaybackScheduler schedule = ref.read(playbackSchedulerProvider);
    schedule(playbackTickInterval, () => _onTick(tickGeneration));
  }

  void _onTick(int tickGeneration) {
    if (!ref.mounted) {
      // El contenedor se desechó (cierre de sesión, hot restart) mientras
      // este tick esperaba: tocar `state` aquí reventaría.
      return;
    }
    if (tickGeneration != _generation) {
      // Tramo de reproducción obsoleto (se pausó, se detuvo o se cambió de
      // pista mientras este tick esperaba su turno): se ignora.
      return;
    }
    if (state.playbackState != PlaybackState.playing) {
      return;
    }

    // Mismo ritmo de tick para las dos clases de pista; lo que cambia es de
    // dónde sale el número (`D-124`): sumar el intervalo es la simulación de
    // M0, leer `position` es preguntarle al motor de verdad.
    if (_isRealTrack) {
      // El final de una pista real no se infiere comparando posición con
      // duración (D-126: la duración del catálogo no coincide con la del
      // audio real, así que esa comparación nunca se cumplía). Este tick
      // solo refresca el número que pinta la barra; el final de verdad
      // llega por su propio camino, ver `_handleRealTrackEnded`.
      state = state.copyWith(position: _realAudioPlayback.position);
      _scheduleTick();
      return;
    }

    final Duration newPosition = state.position + playbackTickInterval;
    if (newPosition >= state.duration) {
      _handleTrackEnded();
      return;
    }
    state = state.copyWith(position: newPosition);
    _scheduleTick();
  }

  /// Reacciona a que el motor de verdad terminó la pista (D-126): se
  /// registra en [build] vía `RealAudioPlayback.setOnTrackEnded`, así que
  /// llega de forma asíncrona, fuera del ciclo de [_onTick]. Se descarta si
  /// ya no describe lo que está sonando ahora (se cambió de pista, se pausó
  /// o se paró mientras el aviso estaba en camino) -- mismo criterio que
  /// `_onTick` aplica con `tickGeneration`, pero aquí no hay generación que
  /// comparar porque esta llamada no viene del planificador de ticks.
  void _handleRealTrackEnded() {
    if (!ref.mounted) {
      return;
    }
    if (!_isRealTrack || state.playbackState != PlaybackState.playing) {
      return;
    }
    _generation++;
    _handleTrackEnded();
  }

  /// Reacciona a que el motor avisó de un fallo: ticket denegado o `401`,
  /// la secuencia `load+seek` vencida a los 15 s, o el segundo
  /// estancamiento seguido que detecta el vigía (`RealAudioPlayback`,
  /// ADR-0018 §6 -- los errores del motor no llegan a Dart por sí solos,
  /// así que este callback, registrado en [playTrack] vía
  /// `setOnPlaybackFailed`, es la única vía). Llega de forma asíncrona,
  /// igual que [_handleRealTrackEnded].
  ///
  /// Antes de esto, el estado se quedaba en `playing` con el reloj clavado
  /// (hallazgo medio de la revisión de M18): el único aviso era un toast,
  /// y pulsar pausa o play seguía mandando órdenes a un motor que ya no
  /// tenía nada que reanudar.
  ///
  /// Pasa a `PlaybackState.error`, no `paused`: `paused` prometería que
  /// pulsar play reanuda el motor donde se quedó, y eso no está
  /// garantizado tras un fallo (el ticket pudo denegarse antes de cargar
  /// nada de verdad). `error` no hace esa promesa -- es lo único que, hoy,
  /// no miente.
  ///
  /// Llama a `RealAudioPlayback.stop()` para que el motor olvide la pista:
  /// si no se hiciera, `_engineHasRealAudioLoaded` seguiría viendo
  /// `hasLoadedTrack == true` y `togglePlayPause`/`seek` creerían que hay
  /// algo real que pausar, reanudar o reposicionar.
  ///
  /// D-140 (owner, 2026-10-14; antes de D-140 un fallo avanzaba a la
  /// siguiente pista de la cola): al fallar una pista el reproductor se queda
  /// en ella y la reintenta con [_retryCurrentTrack], en **todos** los modos
  /// de repetición, no salta a la siguiente. Spotify no tiene política para
  /// esto (se ahorra el caso con `is_playable`/*relinking*, que Melora aún no
  /// tiene; `docs/discovery/failed-track-playback-ux.md`). Un fallo aquí es
  /// casi siempre transitorio (red, ticket denegado), no "esta pista no
  /// existe". Acotado por `maxConsecutiveRealPlaybackFailures`: al agotarlo
  /// queda en `error` sobre esa misma pista y play la reintenta. El
  /// encadenado al *terminar con éxito* ([_tryAdvanceQueueIndex]) no cambia.
  ///
  /// No cada fallo cuenta contra el tope (M18 revisión, hallazgo "parada
  /// falsa"): se pregunta a `RealAudioPlayback.hasProgressedSignificantly`
  /// --antes de pararlo con `stop()`, que no toca esa lectura pero mantiene
  /// la pregunta pegada al tramo que falló, no a un detalle interno que
  /// podría cambiar-- si el tramo que acaba de fallar llegó a sonar lo
  /// bastante (progreso real de posición por encima de
  /// `significantPlaybackProgress`, no un reloj de pared: ver el hallazgo
  /// alto de la revisión de M18 en `real_audio_playback.dart`, que descartó
  /// `hasPlayedLongEnough` para esta pregunta porque el vigía nunca puede
  /// fallar antes de que ese reloj ya marque `true`, hubiera sonado algo o
  /// no; y el hallazgo medio de la auditoría de seguridad, que descartó
  /// contar cualquier avance de posición, porque un fichero que decodifica
  /// unos segundos y se congela permanentemente también lo cumplía y dejaba
  /// el tope inalcanzable). El vigía de estancamiento (`real_audio_playback.dart`,
  /// `audioWatchdogInterval`) puede avisar de un fallo a mitad de una pista
  /// que llevaba minutos sonando real; eso no es un "fallo sin sonar" y no
  /// debe gastar el mismo presupuesto que un fichero corrupto que nunca
  /// llega a sonar. Si sonó de verdad, el contador se repone a cero en vez
  /// de incrementarse -- antes de mirar el tope, para que ese reinicio
  /// decida si hay presupuesto y no al revés.
  void _handleRealPlaybackFailed() {
    if (!ref.mounted) {
      return;
    }
    if (!_isRealTrack) {
      // Tramo obsoleto: ya se cambió de pista o se paró mientras este
      // aviso estaba en camino.
      return;
    }
    _generation++;
    final bool hadProgressedSignificantly =
        _realAudioPlayback.hasProgressedSignificantly;
    unawaited(_realAudioPlayback.stop());
    if (hadProgressedSignificantly) {
      _consecutiveRealPlaybackFailures = 0;
    } else {
      _consecutiveRealPlaybackFailures++;
    }
    final bool underCap =
        _consecutiveRealPlaybackFailures < maxConsecutiveRealPlaybackFailures;
    if (underCap) {
      _retryCurrentTrack();
      return;
    }
    // Tope alcanzado: se repone el contador para que un reintento manual
    // posterior (`togglePlayPause` en `error`) empiece con presupuesto
    // propio, no ya en el tope. La cola no se ha movido (D-140).
    _consecutiveRealPlaybackFailures = 0;
    state = state.copyWith(playbackState: PlaybackState.error);
  }

  /// Reintenta la misma pista tras un fallo, en cualquier modo de repetición
  /// (D-140; ver el comentario de [_handleRealPlaybackFailed]). Reutiliza
  /// [playTrack] + [startRealAudioIfAvailable] -- el mismo par que
  /// [_tryAdvanceQueueIndex] usa para la pista siguiente -- en vez de
  /// duplicar esa guarda aquí; `playTrack` ya calla el motor viejo si hace
  /// falta y reinicia la posición a cero, igual que un reintento manual
  /// desde `error` (`togglePlayPause`).
  ///
  /// `trackId`/`track` salen de `state`, no de la cola: el reintento no
  /// depende de que la pista esté en una cola (D-125), solo de que sea la
  /// que estaba sonando.
  void _retryCurrentTrack() {
    final String? trackId = state.currentTrackId;
    if (trackId == null) {
      // Defensivo: `_isRealTrack` (comprobado por quien llama) ya exige
      // `state.track?.assetId != null`, y `playTrack` siempre fija
      // `currentTrackId` junto con `track`, así que esto no debería
      // alcanzarse hoy.
      state = state.copyWith(playbackState: PlaybackState.error);
      return;
    }
    final Track? track = state.track;
    playTrack(trackId, track: track, context: state.playbackContext);
    startRealAudioIfAvailable(track);
  }

  void _handleTrackEnded() {
    // Algo sonó bien (un final legítimo, real o simulado): el contador de
    // fallos consecutivos del motor se repone aquí, no en cada pista
    // individual que suena -- este es el único sitio al que llegan los dos
    // caminos de "terminó de verdad" (`_handleRealTrackEnded` para audio
    // real, el tick del reloj simulado de M0 para una pista mock).
    _consecutiveRealPlaybackFailures = 0;
    if (state.repeat == RepeatMode.one) {
      // Cada vuelta de repetir-una es una reproduccion nueva (M8 C3).
      state = state.copyWith(
        position: Duration.zero,
        playbackId: state.playbackId + 1,
      );
      if (_engineHasRealAudioLoaded) {
        // Con pista real el motor ya terminó de sonar (D-126): poner la
        // posición a cero no basta, hay que pedirle que vuelva a empezar.
        // Con pista mock de M0 no hay motor al que pedírselo.
        //
        // `restartLoadedTrack()`, no `seek` + `resume()` (defecto
        // confirmado, revisión de hoy): `resume()` no rearma el reloj del
        // guard de D-139 (`RealAudioPlayback._playbackStartedAt`), así que
        // desde el segundo giro cualquier final instantáneo del motor se
        // colaba como legítimo -- ver el docstring de `restartLoadedTrack`.
        unawaited(_realAudioPlayback.restartLoadedTrack());
      }
      _scheduleTick();
      return;
    }
    // `off` se comporta como "para al final" en el último tramo de la cola
    // (`_advanceQueue` llama a `_finishWithNothingToChain` si no hay
    // siguiente); `all` da la vuelta a la cola.
    _advanceQueue(
      wrapAtEnd: state.repeat == RepeatMode.all,
      firedByTrackEnd: true,
    );
  }

  /// Qué hacer cuando [_advanceQueue] no tiene nada a lo que encadenar
  /// (D-125 sigue sin cola propia que arranque la siguiente por su cuenta).
  ///
  /// Si [firedByTrackEnd] es `false`, es `next()` agotando la cola por una
  /// pulsación explícita del usuario (owner, 2026-10-13): el botón se queda
  /// inerte, sin tocar `state` ni el motor, igual que "anterior" en
  /// [_retreatQueue]. Antes esto llamaba a [stop] y vaciaba el reproductor --
  /// ése era el defecto reportado.
  ///
  /// Si [firedByTrackEnd] es `true` y la pista es real (`_isRealTrack`), se
  /// queda en pantalla, pausada, en vez de desaparecer a "Nothing is playing
  /// right now" -- medido por el owner en Android: el reproductor a pantalla
  /// completa se quedaba sin nada que pintar justo al terminar una pista sin
  /// cola detrás. El camino de los mocks de M0 no cambia -- sigue yendo a
  /// [stop] tal cual, porque ese comportamiento ya tiene pruebas y pantallas
  /// que dependen de él, y el defecto medido era solo sobre pista real.
  void _finishWithNothingToChain({required bool firedByTrackEnd}) {
    if (!firedByTrackEnd) {
      return;
    }
    if (_isRealTrack) {
      _pauseAtNaturalEnd();
      return;
    }
    stop();
  }

  /// Dedo gordo de [stop]: conserva `track`/`currentTrackId` (y el contexto
  /// "playing from") y deja el estado en `paused` en vez de `idle`, para que
  /// el mini-player y el reproductor a pantalla completa sigan teniendo algo
  /// que pintar tras el final natural de una pista real sin nada detrás.
  ///
  /// La posición vuelve a cero, no se queda al final: igual que hace
  /// `RepeatMode.one` en [_handleTrackEnded], además de marcar el estado hay
  /// que pedirle al motor que rebobine (D-126, el motor no tiene duración
  /// fiable con la que comparar solo, y `AudioEngine.playing` se queda en
  /// `true` tras terminar aunque ya no haya nada sonando). Dejarlo a cero
  /// aquí, en vez de al final, es lo que permite que pulsar play después
  /// (`togglePlayPause`) baste con un `resume()` liso: el motor ya está
  /// donde tiene que volver a sonar, sin que `togglePlayPause` necesite un
  /// caso especial para esta rama.
  ///
  /// Llama a `RealAudioPlayback.pause()`, no [stop], para silenciar el motor
  /// sin que olvide la pista: `stop()` borra `loadedAssetId`, que es la
  /// autoridad que `_engineHasRealAudioLoaded` usa para decidir si hay algo
  /// a lo que darle `resume()`/`seek()` -- perderla aquí dejaría "pulsar
  /// play" sin nada a lo que mandarle la orden. El vigía del motor ya se
  /// repone solo al terminar la pista (`RealAudioPlayback._handleEngineTrackEnded`
  /// deja `_watchdogScheduled` en `false` antes de avisar a este
  /// controlador), así que no hace falta tocarlo aquí.
  void _pauseAtNaturalEnd() {
    _generation++;
    // Terminar es el fin de una reproduccion: darle a reproducir despues es
    // una escucha nueva, no la continuacion de la que acaba de terminar.
    state = state.copyWith(
      playbackState: PlaybackState.paused,
      position: Duration.zero,
      playbackId: state.playbackId + 1,
    );
    if (_engineHasRealAudioLoaded) {
      // Pausa antes de rebobinar, no al revés: `AudioPlayer.seek` no puede
      // bajar `playing` (solo lo reactiva si ya estaba en marcha), así que
      // mandar el seek primero reengancharía la plataforma al principio de
      // la pista antes de que el pause posterior llegue a silenciarla, y
      // eso sonaría como un golpe corto del arranque de la propia canción.
      unawaited(_realAudioPlayback.pause());
      unawaited(_realAudioPlayback.seek(Duration.zero));
    }
  }
}

final NotifierProvider<PlaybackController, PlaybackSessionState>
playbackControllerProvider =
    NotifierProvider<PlaybackController, PlaybackSessionState>(
      PlaybackController.new,
    );

/// Reenvía el ciclo de vida de la app al controlador para parar el sondeo del
/// mezclador cuando la ventana deja de verse (`polling_lifecycle.dart`).
class _SessionLifecycleObserver with WidgetsBindingObserver {
  _SessionLifecycleObserver(this._onChange);

  final void Function(AppLifecycleState state) _onChange;

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _onChange(state);
}
