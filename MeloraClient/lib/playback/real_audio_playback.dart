/// Reproducción real de una pista (ADR-0018, M17 P7): pide el ticket de
/// audio, carga la fuente en el [AudioEngine] y la reproduce.
///
/// **No** sustituye a `PlaybackController` (`state/playback_controller.dart`):
/// ese sigue siendo el dueño del estado simulado que pinta la barra de
/// reproducción (M18 conecta las dos cosas). Esto solo hace sonar los bytes
/// de verdad cuando la pista tiene un `assetId` -- quien llama decide
/// cuándo (`handleTrackAction`, caso `TrackAction.play`).
///
/// M18 P1 añade [pause], [resume] y [seek], y una [position] síncrona para
/// que P2 alimente al controlador de la interfaz. **No** expone una
/// duración: `AudioEngine` no la ofrece (solo `play`, `pause`, `seek`,
/// `position` y `playing`), y no hace falta enseñarle una -- la duración de
/// la pista, real o mock, ya le llega a `PlaybackController` desde
/// `Track.duration` (ver `playTrack` en `state/playback_controller.dart`),
/// sin pasar nunca por el motor. Pedirle duración a este fichero habría sido
/// una capacidad nueva sin medir; la forma más simple que encaja con lo que
/// ya hay es no tocar ese reparto.
///
/// Sigue sin cola propia (M18 la deja fuera, D-125): cada pista nueva se
/// pide con [play].
library;

import 'dart:async';

import '../data/api/media_tickets_repository.dart';
import 'audio_engine.dart';

typedef AudioWatchdogScheduler =
    void Function(Duration delay, void Function() onElapsed);

void realAudioWatchdogScheduler(Duration delay, void Function() onElapsed) {
  Timer(delay, onElapsed);
}

/// Intervalo del vigía de estancamiento.
///
/// ADR-0018 §6: "cómo llegan los errores a Dart no está verificado" --
/// ni `just_audio`'s `playbackEventStream` ni el `errorStream` que se
/// deriva de él dispararon en el spike de M17, ni siquiera cuando ExoPlayer
/// sí emitía el error por `logcat`. En vez de apoyar el reintento del
/// `401` ahí, este vigía compara la posición real del motor cada
/// [audioWatchdogInterval]: si de verdad sigue sonando, la posición avanza;
/// si no avanza nada en un intervalo entero, se trata como un corte o un
/// ticket caducado y se repite el ciclo de "pedir ticket nuevo, cargar,
/// `seek` a la posición guardada, reproducir" (ADR-0018 §6, punto 1).
const Duration audioWatchdogInterval = Duration(seconds: 5);

/// Límite de tiempo para un solo intento de la secuencia `load` + `seek`.
///
/// **No cubre `play()`** (revisión de hoy): `play()` se emite sin esperar su
/// terminación (ver [RealAudioPlayback._emitPlay]), porque ese futuro no
/// completa cuando arranca el sonido -- completa cuando la pista termina, se
/// pausa o se detiene (`AudioEngine.play`). El contrato de `just_audio`
/// permite que esa respuesta no llegue hasta el final de la pista en
/// cualquier motor; meterlo dentro de este límite arriesgaría vencerlo en
/// cada pista si eso ocurriera. Medido en emulador Android con la build
/// anterior, no ocurre -- el cambio se conserva como endurecimiento frente a
/// lo que el contrato permite, no porque se haya observado.
///
/// Es criterio, no medición: tres veces [audioWatchdogInterval], así que una
/// carga sana pero lenta tiene margen de sobra, y 15 segundos de silencio ya
/// están por encima de lo que alguien aguanta antes de dar la app por rota.
///
/// Hace falta porque el `catch` de [RealAudioPlayback._loadAndPlay] atrapa
/// excepciones y futuros rechazados, pero no un `await` que nunca se
/// resuelve -- y ADR-0018 §3 midió justo eso: en Android/ExoPlayer, cuando
/// la fuente falla, `seek()` se queda colgado sin lanzar y sin resolverse.
/// Si pasa durante el reintento del vigía, la cadena de esa generación queda
/// congelada para siempre sin avisar al usuario: exactamente el fallo que
/// ADR-0018 §4 descartó en Media Foundation de Windows por "pararse sin
/// emitir error y sin recuperarse -- el peor modo de fallo posible para un
/// reproductor". Acotar el tiempo evita que nuestro propio reintento lo
/// reintroduzca.
const Duration audioLoadSequenceTimeout = Duration(seconds: 15);

/// Mínimo real transcurrido entre que se emite `play()` ([_emitPlay]) y que
/// el motor señala el final de la pista ([_handleEngineTrackEnded]) para que
/// ese final se trate como legítimo en vez de como un fallo (D-139: encadenar
/// sin comprobar si sonó convierte un fichero corrupto -- cero segundos de
/// audio real, pero que carga sin protestar -- en un bucle que gira al ritmo
/// de la red, no al de la música).
///
/// **Por qué el reloj de pared, y no la posición del motor.** Las dos
/// candidatas que parecían obvias no sirven:
///
/// - `_lastKnownPosition` la actualizan los ticks del vigía, que corren cada
///   [audioWatchdogInterval] (5 s). Una pista que muere al instante nunca
///   llega a su primer tick, así que vale cero tanto en el caso roto como en
///   uno legítimo más corto que ese intervalo -- no distingue nada.
/// - La posición del motor leída en el instante de `completed` tampoco: en
///   `just_audio_media_kit` 2.1.0 (el motor de Windows), `MediaKitPlayer`
///   hace `_bufferedPosition = _position = Duration.zero` en el propio
///   listener de `completed` **antes** de marcar `ProcessingState.completed`
///   (`mediakit_player.dart`, listener de `_player.stream.completed`) -- la
///   posición ya vale cero para cualquier pista, suene lo que suene, justo
///   cuando haría falta leerla. En el `AudioPlayer.java` de `just_audio`
///   (Android/ExoPlayer) no pasa lo mismo: `STATE_ENDED` llama a
///   `updatePosition()`, que lee `player.getCurrentPosition()` tal cual, sin
///   reiniciarla -- confirma ADR-0018 §6: los dos motores no se comportan
///   igual, y aquí la discrepancia habría dejado el guard ciego en Windows.
///
/// El reloj de pared no depende de ninguna de las dos rarezas: no lee nada
/// que el motor reporte, solo cuánto tiempo real pasó entre pedirle al motor
/// que sonara y que avisara de que terminó. Un fichero corrupto completa casi
/// al instante (el límite es el IPC/parseo, del orden de milisegundos); una
/// pista real, aunque sea corta, tarda en sonar lo que dura sonar.
///
/// **El umbral es criterio, no medición:** 1 segundo. Ninguna pista de un
/// catálogo musical dura menos que eso, así que una pista legítimamente
/// corta tiene margen de sobra; un fichero corrupto que complete en
/// milisegundos queda muy por debajo, sin ambigüedad entre los dos casos.
///
/// Inyectable ([RealAudioPlayback._clock]) por el mismo motivo que
/// [AudioWatchdogScheduler]: un reloj real en producción, uno manual en
/// pruebas, para no depender de que el tiempo real pase de verdad durante un
/// `flutter test`. No es el mismo `DateTime.now()` prohibido en
/// `playback_controller.dart` -- aquella prohibición es sobre el reloj
/// simulado de una pista mock de M0, que nunca debe atarse al reloj real;
/// esto, en cambio, mide cuánto tardó el motor de verdad, que por
/// definición solo puede medirse contra un reloj real (o su doble en
/// pruebas).
const Duration minimumRealPlaybackDuration = Duration(seconds: 1);

/// Umbral de progreso de posición para que [hasProgressedSignificantly] se
/// fije en verdadero (hallazgo medio de la auditoría de seguridad, M18:
/// "parada falsa" (M18 revisión) solo exigía *algún* avance de un tick a
/// otro, aunque fuera de un milisegundo -- un fichero que decodifica unos
/// segundos y se congela permanentemente (el caso realista para el que
/// existe D-139, no el raro) hacía avanzar la posición lo suficiente para
/// marcar la señal en el primer tick y nunca volvía a bajarla, así que
/// `PlaybackController._consecutiveRealPlaybackFailures` quedaba inalcanzable
/// y el giro de recarga se sostenía indefinidamente en vez de acotarse).
///
/// El número no es un criterio propio
/// (`.claude/rules/look-at-spotify-first.md`): 30 segundos es el umbral con
/// el que Spotify cuenta un *stream*, y Last.fm documenta su propia regla de
/// *scrobbling* en los mismos términos -- más de 30 s de duración, y
/// reproducida la mitad o 4 minutos, lo que ocurra antes
/// (https://www.last.fm/api/scrobbling). Esto es la versión mínima
/// adelantada de esa contabilidad: `docs/improvements.md` (bloque 16) ya
/// registra la deuda de la cuenta completa de "cuánto sonó" para el
/// *scrobbling* de verdad, que absorberá esta constante -- esta clase no
/// monta aquí ninguna lógica de scrobbling, solo toma prestado el mismo
/// número para la misma pregunta de "¿sonó lo bastante para contar?".
const Duration significantPlaybackProgress = Duration(seconds: 30);

/// Tope de recargas del vigía (su propio [RealAudioPlayback._loadAndPlay]
/// interno, el de [RealAudioPlayback._onWatchdogTick] -- no el [RealAudioPlayback.play]
/// público) por generación (revisión de hoy: quinto hallazgo de la misma
/// forma que los cuatro de antes, "cualquier avance de posición significa
/// que está sonando" -- aquí sobrevivía en que `_onWatchdogTick` repone
/// `_retriedThisStall` a `false` en cuanto ve *cualquier* avance, por mínimo
/// que sea. Una posición que repta -- avanza un instante por tick sin
/// progresar de verdad -- alterna para siempre "estancado -> recarga ->
/// avanzó un poco -> estancado -> recarga", y nunca llega a
/// [significantPlaybackProgress], así que [_notifyPlaybackFailed] nunca se
/// disparaba: el giro corría por debajo del radar de
/// `PlaybackController._consecutiveRealPlaybackFailures`, pidiendo un ticket
/// nuevo al servidor en cada recarga).
///
/// No es un número inventado: es la misma cota, con el mismo motivo, que
/// `maxConsecutiveRealPlaybackFailures` del controlador
/// (`state/playback_controller.dart`) -- aplicada un nivel más abajo, para
/// que el vigía no pueda girar indefinidamente por debajo del radar del
/// controlador. No se importa `playback_controller.dart` aquí: la dirección
/// de dependencia es la contraria, esta clase es la capa inferior.
const int maxWatchdogReloadsPerGeneration = 3;

class RealAudioPlayback {
  RealAudioPlayback({
    required AudioEngine engine,
    required MediaTicketsRepository ticketsRepository,
    required void Function() onPlaybackFailed,
    AudioWatchdogScheduler? scheduler,
    DateTime Function()? clock,
  }) : _engine = engine,
       _ticketsRepository = ticketsRepository,
       _onPlaybackFailed = onPlaybackFailed,
       _scheduler = scheduler ?? realAudioWatchdogScheduler,
       _clock = clock ?? DateTime.now {
    _engine.setOnTrackEnded(_handleEngineTrackEnded);
  }

  final AudioEngine _engine;

  /// Último volumen pedido (0.0 a 1.0). Se reaplica tras cada `load` para que
  /// no dependa de que el motor conserve el volumen al cambiar de fuente.
  double _volume = 1.0;

  /// Fija el volumen del motor y lo recuerda para las cargas siguientes.
  Future<void> setVolume(double volume) {
    _volume = volume;
    return _engine.setVolume(volume);
  }

  final MediaTicketsRepository _ticketsRepository;
  final void Function() _onPlaybackFailed;
  final AudioWatchdogScheduler _scheduler;

  /// Reloj inyectable para el guard de [minimumRealPlaybackDuration] -- ver
  /// su docstring para por qué hace falta y por qué no es el `DateTime.now()`
  /// que `playback_controller.dart` prohíbe.
  final DateTime Function() _clock;

  /// Quien de verdad decide qué pasa al terminar una pista (repetir,
  /// avanzar la cola, parar) es `PlaybackController` (D-126) -- se fija con
  /// [setOnTrackEnded], no en el constructor, porque quien construye esta
  /// clase (`real_audio_playback_provider.dart`) no conoce al controlador
  /// (evita el ciclo de imports que sí conocería `PlaybackController`).
  void Function() _onTrackEnded = _doNothing;

  /// Igual que [_onTrackEnded], pero para un fallo del motor (M18 revisión,
  /// hallazgo medio): `PlaybackController` necesita enterarse de que el
  /// motor falló para dejar de decir "reproduciendo" con el reloj clavado,
  /// y eso exige el mismo registro vía setter que [setOnTrackEnded], por el
  /// mismo motivo (evitar el ciclo de imports). El callback del
  /// constructor ([_onPlaybackFailed]) sigue existiendo aparte -- hoy solo
  /// lo usa `real_audio_playback_provider.dart` para el aviso en pantalla,
  /// que no depende del controlador.
  void Function() _onPlaybackFailedListener = _doNothing;

  static void _doNothing() {}

  /// Se incrementa en cada [play]: invalida el vigía de un tramo anterior,
  /// igual que `PlaybackController._generation`.
  int _generation = 0;

  String? _baseUrl;
  String? _assetId;
  Duration _lastKnownPosition = Duration.zero;

  /// Cuándo se emitió `play()` para el intento en curso (D-139): lo fija
  /// [_emitPlay], lo lee [hasPlayedLongEnough]. `null` hasta el primer
  /// intento -- un final de motor sin esto fijado no puede haber sonado
  /// nada, así que cuenta como "no tocó el mínimo".
  ///
  /// Hoy su único consumidor es el guard de D-139 dentro de esta misma
  /// clase ([_handleEngineTrackEnded]) -- hasta la revisión de M18, hallazgo
  /// "parada falsa", también lo consultaba `PlaybackController` para decidir
  /// si un fallo del motor debía contar contra su tope de reintentos, pero un
  /// reloj de pared no puede distinguir "sonó minutos y se estancó" de "se
  /// emitió `play()` hace segundos y nunca sonó": las dos lecturas valen
  /// `true` en cuanto pasa [minimumRealPlaybackDuration], y el vigía tarda
  /// más que ese mínimo en poder fallar. Esa pregunta ahora la responde
  /// [hasProgressedSignificantly], que mide avance significativo de
  /// posición, no tiempo.
  DateTime? _playbackStartedAt;

  /// Como máximo un reintento por estancamiento detectado: si el segundo
  /// ciclo también se estanca, es un fallo real y se avisa en vez de
  /// reintentar sin fin.
  bool _retriedThisStall = false;

  /// Cuántas veces [_onWatchdogTick] ha llamado a su [_loadAndPlay] interno
  /// (no el [play] público) desde el último [play] público. Se repone a
  /// cero ahí mismo, junto a [_retriedThisStall] y el resto de banderas de
  /// un intento nuevo. Es la cota que [maxWatchdogReloadsPerGeneration]
  /// impone -- ver su docstring para el porqué: [_retriedThisStall] por sí
  /// sola no basta cuando la posición repta, porque se repone a `false` en
  /// cuanto ve cualquier avance, por mínimo que sea.
  int _watchdogReloadsThisGeneration = 0;

  /// Si la posición del motor ha avanzado **lo bastante** ([significantPlaybackProgress])
  /// en algún tick del vigía desde el último [play] público (hallazgo medio de
  /// la auditoría de seguridad, M18: hasta ahora bastaba *cualquier* avance,
  /// aunque fuera de un tick a otro con un milisegundo de diferencia -- ver el
  /// docstring de [significantPlaybackProgress] para por qué eso dejaba el
  /// tope de reintentos inalcanzable). Lo fija [_onWatchdogTick] en su rama
  /// `!stalled`, solo cuando la posición alcanzada llega al umbral -- la
  /// única prueba que esta clase tiene de que hubo audio real que de verdad
  /// cuente, no cualquier parpadeo de la posición.
  ///
  /// Se repone a `false` en el `play()` **público**, no en cada intento
  /// interno (el reintento del vigía reutiliza la misma generación): es
  /// deliberado, no un descuido -- la pregunta que [hasProgressedSignificantly]
  /// responde es "¿ha sonado lo bastante de esta pista desde que se pidió?",
  /// no "¿ha sonado algo en este intento concreto?". Si un intento anterior de
  /// la misma generación ya hizo avanzar la posición lo bastante, un fallo del
  /// intento siguiente sigue sin ser un "fallo sin sonar".
  bool _hasProgressedSignificantly = false;

  /// Si de verdad ha sonado audio lo bastante (la posición del motor avanzó
  /// al menos [significantPlaybackProgress]) en algún momento desde el
  /// último [play] público.
  ///
  /// Es la señal que [PlaybackController] debe consultar para decidir si un
  /// fallo del motor cuenta contra su tope de reintentos consecutivos (M18
  /// revisión, hallazgo alto, endurecido por la auditoría de seguridad de
  /// M18 con el umbral de [significantPlaybackProgress]): a diferencia de
  /// [hasPlayedLongEnough], que mide tiempo de reloj desde que se emitió
  /// `play()`, esto mide progreso real de posición, así que no puede
  /// confundir "se emitió `play()` hace segundos y nunca sonó" con "llevaba
  /// sonando y se estancó" -- las dos lecturas del reloj valen lo mismo
  /// pasado el mínimo, pero solo una de las dos avanzó posición de verdad, y
  /// avanzar un instante tampoco basta: tiene que alcanzar el umbral.
  ///
  /// Limitación conocida y aceptada: el vigía tictea cada
  /// [audioWatchdogInterval] (5 s), así que audio que suena menos de un
  /// tick antes de un error de motor cuenta como "sin progreso". Es
  /// conservador en la dirección segura (sigue acotando el bucle); la
  /// contabilidad fina de cuánto sonó es deuda ya registrada para el
  /// *scrobbling* de Last.fm (`docs/improvements.md`, bloque 16), no algo
  /// que esta clase deba resolver ahora -- [significantPlaybackProgress] es
  /// la versión mínima adelantada de esa misma cuenta.
  bool get hasProgressedSignificantly => _hasProgressedSignificantly;

  /// Guarda si ya se liberó, para que [dispose] sea idempotente.
  bool _disposed = false;

  /// Si el vigía tiene un tick pendiente para la generación en curso.
  ///
  /// Hace falta porque [_onWatchdogTick] deja de reprogramarse en cuanto ve
  /// `!engine.playing` (pausa): esa cadena se corta a propósito para no
  /// pelearse con la pausa (riesgo 1, `m18-playback-controls.md` §4). Pero
  /// eso significa que nadie vuelve a programar un tick cuando se reanuda --
  /// salvo que [resume] lo haga, y solo cuando de verdad no quede ya uno en
  /// camino (si no, un `pause()`/`resume()` rápido antes de que el tick
  /// pendiente llegue a disparar duplicaría la cadena).
  bool _watchdogScheduled = false;

  /// Generaciones que tienen una llamada a [_loadAndPlay] en vuelo ahora
  /// mismo: [play] público y el reintento interno del vigía
  /// ([_onWatchdogTick]) son las dos vías que la invocan, y las dos pueden
  /// solaparse brevemente -- un `play()` nuevo puede arrancar mientras un
  /// reintento de una generación ya obsoleta todavía no ha notado el cambio
  /// (su primer `await` no ha vuelto).
  ///
  /// Conjunto de generaciones, no un contador de cualquiera (defecto
  /// confirmado tras el arreglo de `resume`): un contador que solo cuenta
  /// "cuántas cargas en vuelo hay" no distingue **de qué generación** son.
  /// Cambiar de pista rápido dos veces dentro de la ventana de carga (A pide
  /// ticket, B toma el relevo y termina de cargar y suena, pero el ticket de
  /// A, ya obsoleta, sigue sin volver) dejaba el contador en 1 por culpa de
  /// A mientras B ya terminó la suya -- y [resume] sobre B, la generación
  /// vigente, leía "hay una carga en vuelo" y se quedaba en no-op, aunque la
  /// carga real de B ya hubiera terminado. Guardar la generación, no solo
  /// contar, es lo que deja a [_hasLoadInFlight] preguntar por la vigente en
  /// vez de por cualquiera. Lo sube/baja [_loadAndPlay] con `try`/`finally`,
  /// así que una excepción o un retorno temprano dentro nunca lo deja
  /// desincronizado.
  final Set<int> _generationsLoading = <int>{};

  /// Si hay una carga (`ticket` + `load` + `seek` + emitir `play`) en vuelo
  /// ahora mismo **para la generación vigente**. [resume] lo consulta para
  /// no reemitir `play()` mientras [_loadAndPlay] todavía está en marcha
  /// para la pista que de verdad suena ahora -- ver el docstring de [resume]
  /// para la regresión que esto arregla, y el de [_generationsLoading] para
  /// por qué mirar solo la vigente, y no cualquiera, importa: una carga
  /// obsoleta de una generación ya abandonada no debe poder bloquear un
  /// `resume()` sobre la pista que sí está sonando ahora.
  bool get _hasLoadInFlight => _generationsLoading.contains(_generation);

  /// Si hay algo cargado desde el último [play] (y no se ha liberado):
  /// condición común de [pause], [resume] y [seek] para no tocar el motor
  /// cuando no hay nada que pausar, reanudar o reposicionar.
  bool get _hasLoadedTrack => !_disposed && _assetId != null;

  /// Si hay una pista real cargada en el motor ahora mismo.
  ///
  /// Es la autoridad para "hay audio real sonando o pausado" -- a
  /// diferencia de `PlaybackSessionState.track`, que es opcional por diseño
  /// (quien llama a `playTrack` puede no tenerla a mano) y por eso no sirve
  /// para esta pregunta: un `track == null` ahí significa "quien llamó no
  /// la pasó", no "no hay audio real". `PlaybackController` debe consultar
  /// esto, no ese campo (defecto confirmado: "siguiente"/"anterior" dejaban
  /// el motor sonando porque preguntaban al campo equivocado).
  bool get hasLoadedTrack => _hasLoadedTrack;

  /// El asset cargado ahora mismo, o `null` si no hay nada cargado o ya se
  /// liberó. Permite a quien llama comparar "lo que suena" con "lo que el
  /// motor tiene cargado" sin duplicar el campo `_assetId` de esta clase.
  String? get loadedAssetId => _hasLoadedTrack ? _assetId : null;

  /// Libera el motor antes de que el proceso termine.
  ///
  /// Hace falta engancharlo al cierre de la ventana (`AppLifecycleListener`
  /// en `melora_app.dart`, M18 bugfix): cerrar mientras suena destruía el
  /// motor nativo (libmpv en Windows, ExoPlayer en Android) sin pasar por
  /// aquí, y un callback nativo llegando después sobre un `AudioEngine` ya
  /// destruido reventaba el proceso -- la carrera de finalizadores que
  /// motivó este arreglo.
  ///
  /// Incrementar `_generation` deja sin efecto cualquier vigía ya
  /// programado, igual que hace [play] con el tramo anterior cuando empieza
  /// uno nuevo: su primera comprobación es `generation != _generation`.
  /// Idempotente -- una segunda llamada, o una llamada sin haber reproducido
  /// nada antes, no hace nada más que la primera.
  Future<void> dispose() async {
    if (_disposed) {
      return;
    }
    _disposed = true;
    _generation++;
    _watchdogScheduled = false;
    await _engine.dispose();
  }

  /// Pide un ticket para [assetId] y reproduce desde el principio.
  Future<void> play({required String baseUrl, required String assetId}) async {
    _generation++;
    final int myGeneration = _generation;
    _baseUrl = baseUrl;
    _assetId = assetId;
    _lastKnownPosition = Duration.zero;
    _retriedThisStall = false;
    _watchdogReloadsThisGeneration = 0;
    _playbackStartedAt = null;
    _hasProgressedSignificantly = false;
    // Defecto confirmado (revisión de hoy, sobre la guarda que añadió
    // `52f93e2`): este reset no incluía `_watchdogScheduled`. Relanzar el
    // mismo asset ya cargado sin un `stop()`/`dispose()` de por medio (el
    // camino real: `PlaybackController.setNowPlaying` solo llama a `stop()`
    // cuando el asset cambia) llegaba aquí con la bandera todavía en `true`,
    // heredada de la generación anterior -- y la guarda de más abajo, al
    // verla así, no armaba el vigía para la generación nueva. El tick viejo,
    // al morir por generación obsoleta, no la limpia (a propósito, ver su
    // comentario), así que esa generación nueva se quedaba sin vigía para
    // siempre.
    _watchdogScheduled = false;

    final bool started = await _loadAndPlay(
      baseUrl: baseUrl,
      assetId: assetId,
      generation: myGeneration,
    );
    if (myGeneration != _generation) {
      // Tramo obsoleto: otra operación (un `play()` nuevo, un `stop()`, un
      // `dispose()`) ya invalidó este intento y ya dejó `_watchdogScheduled`
      // como le corresponde a ella -- tocarlo aquí podría borrar el de la
      // generación vigente.
      return;
    }
    if (!started) {
      // Mismo criterio que el reintento del vigía (`_onWatchdogTick`): un
      // fallo de esta generación no deja ningún tick programado para ella.
      // Hoy no es un fallo vivo -- `PlaybackController` siempre llama
      // `stop()` al fallar, que ya repone esto -- pero la invariante es de
      // esta clase, no de quien la usa.
      _watchdogScheduled = false;
      return;
    }
    // Misma guarda que ya tienen [resume] y [restartLoadedTrack] (revisión de
    // hoy): defiende la invariante "como máximo una cadena de vigía viva por
    // generación" en los tres sitios que programan, sin depender de que
    // ningún otro camino sea inocuo mientras tanto. No es redundante -- y no
    // lo era por el motivo que esta nota decía antes (la bandera de
    // [_hasLoadInFlight], que hace a [resume] un no-op durante esta misma
    // ventana): `_watchdogScheduled` no está acotada por generación, así que
    // sin el reset que el bloque de arriba le añadió (defecto confirmado,
    // misma revisión) esta guarda podía ver una bandera heredada de la
    // generación anterior y no armar nada para la nueva. Con ese reset ya
    // puesto, esta guarda vuelve a ser lo que su comentario original
    // pretendía: inocua hoy, y sola si algún otro camino cambiara mañana.
    if (!_watchdogScheduled) {
      _scheduleWatchdog(myGeneration);
    }
  }

  /// Pausa la pista en marcha. No-op (no lanza, no toca el motor) si nunca
  /// se llamó a [play] o si ya se liberó -- "pausar sin nada sonando" es uno
  /// de los casos que este contrato debe tolerar.
  ///
  /// No incrementa `_generation`: el tramo sigue siendo el mismo, solo deja
  /// de sonar. El vigía ya pendiente lo nota en su próximo tick (mira
  /// `engine.playing` antes de actuar) y se detiene solo, sin reprogramarse
  /// -- riesgo 1 de `m18-playback-controls.md` §4.
  Future<void> pause() async {
    if (!_hasLoadedTrack) {
      return;
    }
    await _engine.pause();
  }

  /// Reanuda la pista pausada. No-op si nunca se llamó a [play] o si ya se
  /// liberó -- "reanudar sin haber cargado" no debe tocar el motor. **También
  /// no-op mientras haya una carga en vuelo** para la generación vigente (ver
  /// [_hasLoadInFlight]) -- regresión confirmada de `00d6ae2`, cerrada hoy.
  ///
  /// **De la generación vigente, no de cualquiera** (precisión de hoy sobre
  /// el arreglo de arriba): cambiar de pista rápido -- `play(A)` deja su
  /// ticket en vuelo, `play(B)` toma el relevo y termina de cargar y suena --
  /// y pausar/reanudar B dentro de la ventana en la que el ticket, ya
  /// obsoleto, de A todavía no ha vuelto no debe quedarse en no-op: la carga
  /// que sigue en vuelo es la de A, una generación que ya no es la que
  /// suena. Ver el docstring de [_generationsLoading] para el defecto
  /// concreto que un simple contador (en vez de un conjunto de generaciones)
  /// dejaba pasar.
  ///
  /// A diferencia de [play], no pide un ticket nuevo ni recarga la fuente:
  /// el motor sigue teniendo la misma cargada, solo estaba en pausa. Si el
  /// vigía se había detenido por verla en pausa, [resume] es quien tiene que
  /// reprogramarlo -- pero solo cuando no quede ya un tick en camino (ver
  /// [_watchdogScheduled]), para no duplicar la cadena.
  ///
  /// **La regresión de `00d6ae2`.** Ese commit cambió esta función para
  /// reemitir con [_emitPlay] en vez de esperar `_engine.play()` directamente
  /// (motivo correcto, ver abajo), pero introdujo un hueco nuevo: [play]
  /// público fija `_assetId` **síncronamente**, antes de pedir el ticket, así
  /// que durante toda la ventana de carga [_hasLoadedTrack] ya vale `true` y
  /// no protegía nada aquí. [_emitPlay] no bloquea, así que [resume] llamado
  /// en esa ventana (pausar y volver a pulsar play mientras el ticket está en
  /// vuelo -- camino soportado, ver `playback_controller.dart` alrededor de
  /// `_startRealAudioAndReconcile`) programaba su propio vigía de inmediato.
  /// Cuando el ticket volvía, [play] programaba el suyo sin ninguna guarda --
  /// a diferencia de [resume] y [restartLoadedTrack], que sí miran
  /// [_watchdogScheduled] antes de programar. Resultado: dos `Timer`
  /// independientes para la misma generación, compartiendo un solo
  /// `_lastKnownPosition` y un solo `_watchdogScheduled` -- el estancamiento
  /// se juzgaba el doble de veces y [maxWatchdogReloadsPerGeneration] se
  /// gastaba al doble de velocidad, además del riesgo de una recarga audible
  /// si las dos cadenas quedaban casi en fase. Antes de `00d6ae2` no pasaba,
  /// precisamente por el defecto que ese commit arregló: el `await
  /// _engine.play()` no completaba, así que la línea de programar nunca
  /// llegaba a correr.
  ///
  /// **Por qué un no-op aquí no pierde el caso de usuario que `00d6ae2`
  /// arreglaba.** La carga en vuelo ([_loadAndPlay]) emite `play()` ella
  /// misma al terminar (`_runLoadSequence` -> [_emitPlay]), y
  /// `PlaybackController._startRealAudioAndReconcile` ya reconcilia cuando
  /// esa carga resuelve: si el estado que el usuario pidió mientras tanto ya
  /// no es `playing`, manda un `pause()` de verdad sobre el motor, que para
  /// entonces sí tiene algo cargado que pausar. Así que, con [resume] inocuo
  /// durante la ventana: si el usuario solo pausó, la reconciliación lo
  /// pausa al terminar la carga; si pausó y volvió a dar play (este método,
  /// no-op) dentro de la misma ventana, el estado sigue siendo `playing`, la
  /// reconciliación no hace nada, y la pista suena -- que es lo que
  /// `00d6ae2` buscaba, sin la duplicación que introdujo de paso.
  ///
  /// De paso cierra un segundo efecto (sospecha de la revisión que motivó
  /// este arreglo): antes de esto, reemitir aquí durante la ventana mandaba
  /// `_engine.play()` sobre un motor todavía sin fuente cargada: si ese
  /// futuro rechazaba, el `catchError` de [_emitPlay] disparaba
  /// [_notifyPlaybackFailed] y pintaba `error` sin que hubiera fallo real.
  /// Con este no-op, esa llamada ya no se emite desde aquí en esa ventana.
  ///
  /// Reemite `play()` con [_emitPlay] en vez de esperar `_engine.play()`
  /// directamente fuera de la ventana de carga (lo que `00d6ae2` corrigió,
  /// mismo mecanismo que ya corrigió [restartLoadedTrack] para repetir-una):
  /// un `await` directo aquí dejaba dos huecos. Primero, no rearmaba
  /// [_playbackStartedAt] -- tras una pausa larga seguía siendo el de hace
  /// horas, así que un final instantáneo del motor justo al reanudar (ticket
  /// caducado a las 6 h mientras estaba en pausa, ADR-0008 §5.2) leía
  /// `hasPlayedLongEnough` en `true` sin más y se colaba como legítimo en vez
  /// de como el fallo que es. Segundo, el futuro de `_engine.play()` puede no
  /// completar hasta que la pista termine (`AudioEngine.play`, mismo
  /// contrato que documenta [_emitPlay]) -- si no completa, el
  /// `if (!_watchdogScheduled)` de abajo nunca llega a correr, y el vigía
  /// queda sin reprogramar el resto de la pista tras esa pausa.
  Future<void> resume() async {
    if (!_hasLoadedTrack) {
      return;
    }
    if (_hasLoadInFlight) {
      return;
    }
    _emitPlay(_generation);
    if (!_watchdogScheduled) {
      _scheduleWatchdog(_generation);
    }
  }

  /// Vuelve a empezar, desde el principio, la pista ya cargada en el motor.
  /// No-op si nunca se llamó a [play] o si ya se liberó -- mismo contrato
  /// que [pause]/[resume]/[seek].
  ///
  /// Para repetir-una (defecto confirmado, revisión de hoy): antes de esto,
  /// `PlaybackController._handleTrackEnded` encadenaba [seek] con
  /// `Duration.zero` y [resume], y [resume] solo pide `play()` al motor --
  /// no toca [_playbackStartedAt], que sigue siendo el de la primera vez que
  /// sonó esta pista. Desde el segundo giro, el guard de D-139
  /// ([hasPlayedLongEnough]) leía `true` sin más, porque el reloj de pared
  /// llevaba ya minutos corriendo: un final instantáneo del motor (ticket
  /// caducado a las 6 h, ADR-0008 §5.2; fichero borrado; enlace caído) se
  /// colaba como "legítimo" en vez de como fallo, y
  /// `PlaybackController._handleTrackEnded` repone
  /// `_consecutiveRealPlaybackFailures` a cero en cada giro -- nada acotaba
  /// el bucle.
  ///
  /// No pide ticket nuevo ni recarga la fuente, igual que [resume]: el motor
  /// ya tiene la pista cargada, y repetir-una existe precisamente para no
  /// volver al servidor en cada giro. Las dos reemiten `play()` con
  /// [_emitPlay] (revisión de hoy también corrigió [resume] para rearmar
  /// [_playbackStartedAt] del mismo modo) -- lo que hace distinto a esta
  /// función es el `seek(Duration.zero)` de delante: repetir-una es, de
  /// verdad, una pista empezando de nuevo desde el principio, mientras que
  /// [resume] retoma desde donde se quedó en pausa.
  Future<void> restartLoadedTrack() async {
    if (!_hasLoadedTrack) {
      return;
    }
    // Capturada antes del `await` (defecto confirmado, revisión de hoy):
    // leer `_generation` después, como hacía esta función, no distingue "me
    // pararon" de "ya suena otra pista" -- un `stop()` + `play(B)` durante
    // este `seek` deja `_assetId` no nulo otra vez (B lo puso), así que
    // `_hasLoadedTrack` solo no basta. Sin esto, la reemisión de abajo
    // emitía `play()` sobre B antes de su propio `seek`, y programaba una
    // segunda cadena de vigía para la generación de B -- dos cadenas
    // desfasadas que se ven estancadas la una a la otra y disparan una
    // recarga audible que no hacía falta.
    final int myGeneration = _generation;
    _lastKnownPosition = Duration.zero;
    await _engine.seek(Duration.zero);
    if (myGeneration != _generation) {
      // El `seek` cedió el control y, mientras tanto, algo más (un
      // `stop()`/`dispose()` sin nadie detrás, o un `play()` nuevo que tomó
      // el relevo) ya invalidó esta generación: no hay nada sobre lo que
      // reemitir `play()`, ni sentido en programar un vigía con una
      // generación que ya no es la vigente.
      return;
    }
    _emitPlay(myGeneration);
    if (!_watchdogScheduled) {
      _scheduleWatchdog(myGeneration);
    }
  }

  /// Reposiciona dentro de la pista en marcha. No-op si nunca se llamó a
  /// [play] o si ya se liberó -- "buscar sin pista" no debe tocar el motor.
  ///
  /// No vuelve a pedir ticket ni recarga por sí mismo: un ticket caducado a
  /// mitad de pista (ADR-0008 §5.2, hasta 6 h) haría fallar el `seek` del
  /// motor en silencio (los errores no llegan a Dart, ADR-0018 §6), así que
  /// intentar distinguir ese caso aquí no serviría de nada -- no hay forma de
  /// saber, solo con lo que expone [AudioEngine], si el `seek` de verdad
  /// movió el motor o se quedó donde estaba.
  ///
  /// Se guarda [position] como `_lastKnownPosition` **antes** de pedírselo
  /// al motor (y no al revés) para que un seek hacia atrás no dispare una
  /// falsa alarma de estancamiento en el próximo tick del vigía -- sin esto,
  /// comparar la posición medida contra la `_lastKnownPosition` de antes del
  /// seek (más alta) la haría parecer estancada aunque esté avanzando bien
  /// desde el nuevo punto. Si el `seek` sí falla en silencio, el vigía ya
  /// existente lo nota en su próximo tick (la posición medida no avanza) y
  /// repara desde **la última posición que de verdad midió en el motor**,
  /// nunca desde cero -- no necesariamente desde el punto exacto de este
  /// `seek`, porque eso exigiría saber si el fallo ocurrió, y esta clase no
  /// puede saberlo (riesgo 4). Mismo mecanismo que ya cubre el
  /// estancamiento en mitad de la reproducción normal, sin duplicar lógica
  /// de reintento.
  Future<void> seek(Duration position) async {
    if (!_hasLoadedTrack) {
      return;
    }
    _lastKnownPosition = position;
    await _engine.seek(position);
  }

  /// Posición actual del motor, de lectura síncrona. `Duration.zero` si
  /// nunca se cargó nada o ya se liberó.
  ///
  /// Mientras hay una carga en vuelo para la generación vigente
  /// ([_hasLoadInFlight]) no se fía del motor y devuelve `_lastKnownPosition`:
  /// `play()` fija `_assetId` antes de pedir el ticket, pero el motor sigue
  /// con la fuente de la pista anterior hasta el `load()` y, en ExoPlayer, que
  /// conserva la posición a través de `load()` (ADR-0018 §6), hasta que
  /// aterriza el `seek`. Leerlo ahí pintaba la posición de otra pista. Vale 0
  /// en un `play()` nuevo y el punto de estancamiento en una recarga del
  /// vigía, que son los dos valores correctos. La ventana cubre hasta después
  /// del `seek` porque [_generationsLoading] se retira en el `finally` de
  /// [_loadAndPlay], tras emitir el `play`.
  Duration get position {
    if (!_hasLoadedTrack) {
      return Duration.zero;
    }
    if (_hasLoadInFlight) {
      return _lastKnownPosition;
    }
    return _engine.position;
  }

  /// Calla el motor y olvida la pista cargada. No-op si nunca se llamó a
  /// [play] o si ya se liberó.
  ///
  /// Hace falta porque `PlaybackController` puede dejar de mostrar una
  /// pista real como "now playing" (al avanzar o retroceder en la cola,
  /// D-125: ninguna de las dos pide al motor que cargue la siguiente) sin
  /// que nada más vuelva a tener autoridad para pararla -- antes de esto,
  /// esa pista seguía sonando para siempre, porque ni `AudioEngine` ni esta
  /// clase tenían un método que la callara, y `togglePlayPause` ya creía
  /// (mirando el campo equivocado) que no había nada real que pausar.
  ///
  /// Pausa en vez de pedirle al motor una parada propia: `AudioEngine` no
  /// expone ninguna (ver el docstring de la clase), y pausar + olvidar
  /// `_assetId` basta para que [hasLoadedTrack] vuelva a ser `false` y
  /// [pause]/[resume]/[seek] vuelvan a ser no-op, que es todo lo que un
  /// "detenido" necesita significar aquí. Invalida el vigía igual que
  /// [dispose], incrementando `_generation` -- un tick ya programado para
  /// este tramo no debe reintentar una pista que ya se calló a propósito.
  Future<void> stop() async {
    if (!_hasLoadedTrack) {
      return;
    }
    _generation++;
    _watchdogScheduled = false;
    _assetId = null;
    _baseUrl = null;
    await _engine.pause();
  }

  /// Registra [onTrackEnded]: se llama cuando el motor termina de verdad la
  /// pista cargada (D-126). Lo fija `PlaybackController` para disparar su
  /// propio `_handleTrackEnded()` -- esta clase no decide qué pasa después
  /// (repetir, avanzar la cola, parar), solo detecta y propaga el final.
  void setOnTrackEnded(void Function() onTrackEnded) {
    _onTrackEnded = onTrackEnded;
  }

  /// Registra [onPlaybackFailed]: se llama cuando el motor falla (ticket
  /// denegado o `401`, la secuencia `load+seek` vencida a los 15 s, o
  /// el segundo estancamiento seguido del vigía -- las tres vías que
  /// invocan [_notifyPlaybackFailed]). Lo fija `PlaybackController` para
  /// dejar de decir "reproduciendo" cuando no hay audio real detrás.
  void setOnPlaybackFailed(void Function() onPlaybackFailed) {
    _onPlaybackFailedListener = onPlaybackFailed;
  }

  /// Avisa de un fallo del motor a los dos consumidores: el callback del
  /// constructor (el aviso en pantalla) y quien se haya registrado con
  /// [setOnPlaybackFailed] (`PlaybackController`, M18 revisión).
  void _notifyPlaybackFailed() {
    _onPlaybackFailed();
    _onPlaybackFailedListener();
  }

  /// Reacciona a que el motor señaló el final de la pista cargada.
  ///
  /// Invalida el vigía de estancamiento ya programado (misma mecánica que
  /// [dispose]: incrementar `_generation` deja sin efecto cualquier tick
  /// pendiente) -- hace falta porque `just_audio` deja `playing == true`
  /// tras el final (documentado), así que sin esto el próximo tick del
  /// vigía vería la posición congelada y la tomaría por un estancamiento,
  /// reintentando una pista que ya terminó.
  ///
  /// D-139: un final que llega antes de [minimumRealPlaybackDuration] desde
  /// que se emitió `play()` no se propaga como fin legítimo -- se trata como
  /// un fallo de reproducción ([_notifyPlaybackFailed]), igual que un ticket
  /// denegado o una secuencia `load+seek` vencida. Es lo que corta el bucle
  /// de un fichero corrupto que "termina" al instante: sin esto, encadenar
  /// (D-125 revertida) le pasaría la siguiente pista, que repite el mismo
  /// ciclo a ritmo de red en vez de ritmo de música.
  void _handleEngineTrackEnded() {
    if (!_hasLoadedTrack) {
      // Nada cargado (o ya liberado): una señal de un motor sin pista en
      // marcha no debería llegar, pero ignorarla es más seguro que actuar
      // sobre un estado que no existe.
      return;
    }
    _generation++;
    _watchdogScheduled = false;
    if (!hasPlayedLongEnough) {
      _notifyPlaybackFailed();
      return;
    }
    _onTrackEnded();
  }

  /// Si el intento en curso (o el que acaba de fallar/abandonarse, ver
  /// abajo) lleva sonando al menos [minimumRealPlaybackDuration] según el
  /// reloj de pared. `false` si [play] nunca llegó a emitir `play()` para
  /// este intento -- no debería poder pasar cuando lo consulta
  /// [_handleEngineTrackEnded] (el motor no señala un final sin que antes se
  /// le pidiera sonar), pero es la lectura más segura ante un valor que no
  /// se fijó.
  ///
  /// Público solo por el guard de D-139 dentro de esta clase
  /// ([_handleEngineTrackEnded]): un final de motor que llega antes de este
  /// mínimo no es legítimo. **Ya no sirve** para que `PlaybackController`
  /// decida si un fallo cuenta contra su tope de reintentos -- eso lo hacía
  /// hasta el hallazgo alto de la revisión de M18, y era incorrecto: el
  /// vigía no puede fallar antes de que pase [audioWatchdogInterval] por lo
  /// menos una vez (normalmente dos), que ya es mayor que
  /// [minimumRealPlaybackDuration], así que este reloj siempre leía `true`
  /// en el instante del fallo del vigía, hubiera sonado algo o no. Esa
  /// pregunta la responde ahora [hasProgressedSignificantly]. No se fija a
  /// `false` al terminar o fallar -- sigue reflejando el último intento
  /// hasta que [play] arranque uno nuevo.
  bool get hasPlayedLongEnough {
    final DateTime? startedAt = _playbackStartedAt;
    if (startedAt == null) {
      return false;
    }
    return _clock().difference(startedAt) >= minimumRealPlaybackDuration;
  }

  /// [generation] es la generación vigente cuando quien llama empezó este
  /// intento (`play()` o el reintento del vigía): si para cuando el ticket
  /// vuelve ya no coincide con `_generation`, algo más (un `play()` nuevo,
  /// un `stop()`, un `dispose()`) ya invalidó este tramo, y avisar de fallo
  /// aquí reportaría sobre una pista que ya no es la que suena -- el mismo
  /// riesgo que `setOnPlaybackFailed` introduce al darle a este aviso una
  /// consecuencia de estado real en vez de solo un toast informativo.
  ///
  /// El `true` que devuelve **ya no significa que los tres pasos
  /// terminaron** (revisión de hoy): significa que `load()` y `seek()`
  /// terminaron para esta generación y `play()` se **emitió** sobre ella --
  /// no que el audio ya esté sonando. Es la lectura honesta que queda tras
  /// sacar `play()` de la carrera contra [audioLoadSequenceTimeout]: ese
  /// futuro no completa al arrancar el sonido (`AudioEngine.play`), así que
  /// esperarlo aquí para decidir el `true`/`false` habría sido tan
  /// incorrecto como esperarlo dentro del límite de tiempo. Quien consume
  /// este `true` (`play()` público, para armar el vigía) solo necesita
  /// saber que la secuencia avanzó para esta generación, no que terminó de
  /// sonar -- el vigía es, precisamente, el mecanismo que vigila si de
  /// verdad suena.
  ///
  /// Registra [generation] en [_generationsLoading] al entrar y la retira en
  /// el `finally` más externo: la ventana que [resume] debe tratar como
  /// "carga en vuelo" empieza al pedir el ticket, no solo al
  /// `load`/`seek`/`play` de después -- un `resume()` durante la espera del
  /// ticket tiene el mismo riesgo de duplicar la cadena del vigía que uno
  /// durante `load`/`seek`.
  Future<bool> _loadAndPlay({
    required String baseUrl,
    required String assetId,
    required int generation,
  }) async {
    _generationsLoading.add(generation);
    try {
      final String? url = await _requestTicketUrl(
        baseUrl: baseUrl,
        assetId: assetId,
      );
      if (generation != _generation) {
        return false;
      }
      if (url == null) {
        _notifyPlaybackFailed();
        return false;
      }

      // Vence al mismo tiempo que se programaría un tick del vigía, pero por
      // separado: este límite es de un solo intento, no del estancamiento en
      // marcha.
      final Completer<void> timedOut = Completer<void>();
      _scheduler(audioLoadSequenceTimeout, () {
        if (!timedOut.isCompleted) {
          timedOut.complete();
        }
      });

      try {
        // `load()` no se comporta igual en los dos motores del ADR (media_kit
        // reinicia a 0, ExoPlayer conserva) -- el `seek` explícito de abajo es
        // lo que hace que de a igual cuál haya debajo.
        //
        // La carrera contra `timedOut` es lo que evita que un `await` colgado
        // (ADR-0018 §3) deje esta secuencia esperando para siempre: al vencer
        // el límite se lanza como si fuera la excepción que el `catch` de
        // abajo ya sabe tratar, así que sigue el mismo camino de fallo -- sin
        // reintento nuevo, es el que ya existe el que se activa.
        await Future.any<void>(<Future<void>>[
          _runLoadSequence(url, generation),
          timedOut.future.then<void>(
            (_) => throw TimeoutException(
              'load+seek no terminó en $audioLoadSequenceTimeout',
            ),
          ),
        ]);
        if (generation != _generation) {
          // Este tramo se invalidó (un `stop()`/`play()`/`dispose()` nuevo)
          // mientras `load+seek+play` estaba en vuelo. [_runLoadSequence] ya
          // comprueba la generación entre pasos, así que si lo que invalidó
          // este tramo fue un `play()` nuevo que tomó el relevo, ese `play()`
          // nuevo ya está vivo (o en camino) y no hay nada que pausar -- hacerlo
          // de todas formas callaría audio que no es el obsoleto, sin forma de
          // distinguir "nadie tomó el relevo" de "alguien ya lo tomó" salvo por
          // `_hasLoadedTrack` (`stop()`/`dispose()` lo dejan en `false` antes de
          // su primer `await`; un `play()` nuevo lo deja en `true` igual de
          // síncrono). Pausar solo cuando no lo haya es lo que cierra el caso
          // que sí hace falta cerrar: `stop()`/`dispose()` sin nadie detrás.
          if (!_hasLoadedTrack) {
            await _engine.pause();
          }
          return false;
        }
        return true;
      } catch (_) {
        if (generation != _generation) {
          return false;
        }
        _notifyPlaybackFailed();
        return false;
      }
    } finally {
      _generationsLoading.remove(generation);
    }
  }

  /// Comprueba la generación entre cada paso, no solo al final de los tres:
  /// una generación obsoleta no debe llegar nunca a `seek()` ni a `play()`.
  ///
  /// Sin esto, un tramo ya invalidado (otro `play()`, un `stop()`, un
  /// `dispose()`) podía terminar su `load()` tarde y seguir adelante con
  /// `seek()`/`play()` igualmente -- si para entonces otra pista ya había
  /// tomado el relevo, el `play()` de la generación vieja hacía sonar un
  /// golpe corto de la pista equivocada antes de que la guardia posterior al
  /// `Future.any` lo notara y pausara. Cortar aquí, en vez de solo al final,
  /// evita las dos cosas a la vez: ni el golpe corto, ni nada que pausar
  /// después.
  ///
  /// `play()` se emite con [_emitPlay] en vez de esperarse (revisión de
  /// hoy): esta función completa en cuanto lo emite, sin esperar a que el
  /// motor confirme que sonó -- esperar ese futuro aquí lo habría metido
  /// dentro de la carrera contra [audioLoadSequenceTimeout] en
  /// [_loadAndPlay], y ese futuro no completa al arrancar el sonido (ver
  /// `AudioEngine.play`).
  ///
  /// Lee `_lastKnownPosition` **en el momento de hacer el `seek`**, no un
  /// valor capturado al empezar (revisión de hoy, variante de la ventana de
  /// la prioridad 1): si [seek] público se llama mientras `load()` todavía
  /// está en vuelo (el usuario arrastra la barra justo cuando cambia de
  /// pista), ya deja `_lastKnownPosition` en el punto arrastrado -- leerlo
  /// aquí en vez de un parámetro fijo es lo que hace que ese `seek` no se
  /// pierda. Antes, [play] fijaba `seekTo: Duration.zero` una sola vez al
  /// principio y esta función lo usaba tal cual, así que un `seek` de
  /// usuario en esa ventana quedaba sin aplicar en el motor **y además**
  /// dejaba `_lastKnownPosition` por delante de la posición real que
  /// terminaba sonando (siempre 0:00): el primer tick del vigía veía que la
  /// posición medida no alcanzaba esa marca y lo trataba como un
  /// estancamiento, disparando una recuperación (recarga audible) que no
  /// hacía falta. Leer `_lastKnownPosition` aquí, tarde, dentro de la misma
  /// llamada que de verdad hace el `seek`, cierra las dos cosas a la vez: el
  /// motor busca el punto que el usuario pidió, y el vigía ya no tiene nada
  /// que malinterpretar.
  Future<void> _runLoadSequence(String url, int generation) async {
    await _engine.load(url);
    if (generation != _generation) {
      return;
    }
    await _engine.setVolume(_volume);
    await _engine.seek(_lastKnownPosition);
    if (generation != _generation) {
      return;
    }
    _emitPlay(generation);
  }

  /// Emite `play()` al motor sin esperar su terminación.
  ///
  /// No es un descuido: `AudioEngine.play()` devuelve un futuro que, en
  /// `just_audio`, completa cuando la pista **termina**, se pausa o se
  /// detiene -- no cuando arranca el sonido (docstring de `AudioEngine.play`,
  /// confirmado contra el código de `just_audio` 0.10.6). Esperarlo aquí
  /// habría atado la duración entera de la pista al límite de 15 s de
  /// [_loadAndPlay] en cualquier motor donde esa respuesta tarde en llegar --
  /// el contrato lo permite en cualquiera, Android (ExoPlayer) incluido.
  /// Medido en emulador Android con la build anterior, esa respuesta no
  /// tarda (`play()` resuelve pronto ahí también); el cambio se conserva
  /// como endurecimiento frente a lo que el contrato permite, no porque se
  /// haya observado el fallo.
  ///
  /// El futuro sin esperar no queda sin vigilar: si `play()` rechaza (fallo
  /// real de arranque, no el fin normal de la pista), se trata como
  /// cualquier otro fallo del motor -- pero solo si [generation] sigue
  /// siendo la vigente para entonces, por el mismo motivo que el resto de
  /// esta clase descarta avisos de un tramo ya obsoleto (un `stop()` o
  /// `dispose()` de por medio puede hacer rechazar un `play()` sobre un
  /// motor ya liberado o ya reusado por otra pista, y eso no describe un
  /// fallo de lo que suena ahora).
  void _emitPlay(int generation) {
    // Arranca el reloj del guard de D-139 aquí, no en [play] público: cada
    // intento dentro de la misma generación (el reintento del vigía reutiliza
    // `generation`, ver [_onWatchdogTick]) merece su propio margen, porque
    // cada uno es una pista empezando a sonar de nuevo desde cero.
    _playbackStartedAt = _clock();
    unawaited(
      _engine.play().catchError((Object error, StackTrace stackTrace) {
        if (generation != _generation) {
          return;
        }
        _notifyPlaybackFailed();
      }),
    );
  }

  Future<String?> _requestTicketUrl({
    required String baseUrl,
    required String assetId,
  }) async {
    final MediaTicketsResult result = await _ticketsRepository
        .requestAudioTicket(baseUrl: baseUrl, assetId: assetId);
    switch (result) {
      case MediaTicketsSuccess(:final response):
        final String? ticketUrl = response.ticketFor(assetId)?.url;
        if (ticketUrl == null) {
          return null;
        }
        return _resolveTicketUrl(baseUrl: baseUrl, ticketUrl: ticketUrl);
      case MediaTicketsFailure():
        return null;
    }
  }

  /// El ticket trae una ruta relativa (ADR-0011 §7: el servidor no asume
  /// a través de qué host se le llega), así que hay que anclarla contra el
  /// `baseUrl` de la sesión antes de dársela al motor -- `load()` con una
  /// ruta sin esquema ni host nunca emite una petición de red, falla en
  /// silencio del lado del cliente.
  ///
  /// `Uri.resolve` en vez de concatenar cadenas: así sobrevive a si
  /// `baseUrl` trae barra final o no, y no toca la query del ticket (que
  /// lleva la firma) -- concatenar a mano exigiría recodificarla a mano y
  /// se arriesga a invalidarla.
  String _resolveTicketUrl({
    required String baseUrl,
    required String ticketUrl,
  }) {
    return Uri.parse(baseUrl).resolve(ticketUrl).toString();
  }

  void _scheduleWatchdog(int generation) {
    _watchdogScheduled = true;
    _scheduler(audioWatchdogInterval, () => _onWatchdogTick(generation));
  }

  Future<void> _onWatchdogTick(int generation) async {
    if (generation != _generation) {
      // Tramo obsoleto: se reprodujo otra pista, o se detuvo, mientras este
      // tick esperaba su turno. No toca `_watchdogScheduled` -- esa bandera
      // describe la generación actual (que ya pudo haber programado su
      // propio vigía), no esta ya muerta.
      return;
    }
    if (!_engine.playing) {
      // En pausa o detenido: nada que vigilar. No se reprograma -- si vuelve
      // a reproducir, será a través de un `play()` nuevo con su propia
      // generación, o de un `resume()` que ve `_watchdogScheduled` en falso
      // y reprograma él mismo.
      _watchdogScheduled = false;
      return;
    }

    final Duration position = _engine.position;
    final bool stalled = position <= _lastKnownPosition;
    _lastKnownPosition = position;

    if (!stalled) {
      _retriedThisStall = false;
      if (position >= significantPlaybackProgress) {
        _hasProgressedSignificantly = true;
      }
      _scheduleWatchdog(generation);
      return;
    }

    if (_retriedThisStall) {
      // Ya se reintentó una vez para este estancamiento y sigue igual: es
      // un fallo real, no un corte pasajero.
      _watchdogScheduled = false;
      _notifyPlaybackFailed();
      return;
    }
    if (_watchdogReloadsThisGeneration >= maxWatchdogReloadsPerGeneration) {
      // Posición que repta (revisión de hoy): cada recarga hace avanzar la
      // posición lo justo para que el próximo tick vea `!stalled` y reponga
      // `_retriedThisStall`, así que esa bandera sola nunca corta el giro.
      // Esta cota sí lo hace -- cuenta recargas, no estancamientos
      // consecutivos, y no se repone hasta el próximo [play] público.
      _watchdogScheduled = false;
      _notifyPlaybackFailed();
      return;
    }
    _retriedThisStall = true;
    _watchdogReloadsThisGeneration++;

    final bool recovered = await _loadAndPlay(
      baseUrl: _baseUrl!,
      assetId: _assetId!,
      generation: generation,
    );
    if (!recovered || generation != _generation) {
      // Si la generación cambió durante el `await` (una `play()` nueva
      // empezó mientras esto se recuperaba), esa `play()` ya dejó la
      // bandera en el estado que le corresponde a ella -- no se toca aquí.
      if (generation == _generation) {
        _watchdogScheduled = false;
      }
      return;
    }
    _scheduleWatchdog(generation);
  }
}
