/// Reproducción real de una pista (ADR-0018, M17 P7): pide el ticket de
/// audio, carga la fuente en el [AudioEngine] y la reproduce.
///
/// **No** sustituye a `PlaybackController` (`state/playback_controller.dart`):
/// ese sigue siendo el dueño del estado simulado que pinta la barra de
/// reproducción (M18 conecta las dos cosas). Esto solo hace sonar los bytes
/// de verdad cuando la pista tiene un `assetId` -- quien llama decide
/// cuándo (`handleTrackAction`, caso `TrackAction.play`).
///
/// Alcance de P7, y lo que queda fuera a propósito: sin cola, sin seek de
/// usuario, sin pausa/reanudación cableada a los botones del mini-player
/// (M18). Si el usuario pulsa pausa en la barra de hoy, el audio real sigue
/// sonando -- es una limitación conocida, no un olvido, y queda dicha en el
/// informe de la tarea.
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

/// Límite de tiempo para un solo intento de la secuencia `load` + `seek` +
/// `play`.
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

class RealAudioPlayback {
  RealAudioPlayback({
    required AudioEngine engine,
    required MediaTicketsRepository ticketsRepository,
    required void Function() onPlaybackFailed,
    AudioWatchdogScheduler? scheduler,
  }) : _engine = engine,
       _ticketsRepository = ticketsRepository,
       _onPlaybackFailed = onPlaybackFailed,
       _scheduler = scheduler ?? realAudioWatchdogScheduler;

  final AudioEngine _engine;
  final MediaTicketsRepository _ticketsRepository;
  final void Function() _onPlaybackFailed;
  final AudioWatchdogScheduler _scheduler;

  /// Se incrementa en cada [play]: invalida el vigía de un tramo anterior,
  /// igual que `PlaybackController._generation`.
  int _generation = 0;

  String? _baseUrl;
  String? _assetId;
  Duration _lastKnownPosition = Duration.zero;

  /// Como máximo un reintento por estancamiento detectado: si el segundo
  /// ciclo también se estanca, es un fallo real y se avisa en vez de
  /// reintentar sin fin.
  bool _retriedThisStall = false;

  /// Guarda si ya se liberó, para que [dispose] sea idempotente.
  bool _disposed = false;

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

    final bool started = await _loadAndPlay(
      baseUrl: baseUrl,
      assetId: assetId,
      seekTo: Duration.zero,
    );
    if (!started || myGeneration != _generation) {
      return;
    }
    _scheduleWatchdog(myGeneration);
  }

  Future<bool> _loadAndPlay({
    required String baseUrl,
    required String assetId,
    required Duration seekTo,
  }) async {
    final String? url = await _requestTicketUrl(
      baseUrl: baseUrl,
      assetId: assetId,
    );
    if (url == null) {
      _onPlaybackFailed();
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
        _runLoadSequence(url, seekTo),
        timedOut.future.then<void>(
          (_) => throw TimeoutException(
            'load+seek+play no terminó en $audioLoadSequenceTimeout',
          ),
        ),
      ]);
      return true;
    } catch (_) {
      _onPlaybackFailed();
      return false;
    }
  }

  Future<void> _runLoadSequence(String url, Duration seekTo) async {
    await _engine.load(url);
    await _engine.seek(seekTo);
    await _engine.play();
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
    _scheduler(audioWatchdogInterval, () => _onWatchdogTick(generation));
  }

  Future<void> _onWatchdogTick(int generation) async {
    if (generation != _generation) {
      // Tramo obsoleto: se reprodujo otra pista, o se detuvo, mientras este
      // tick esperaba su turno.
      return;
    }
    if (!_engine.playing) {
      // En pausa o detenido: nada que vigilar. No se reprograma -- si vuelve
      // a reproducir, será a través de un `play()` nuevo con su propia
      // generación.
      return;
    }

    final Duration position = _engine.position;
    final bool stalled = position <= _lastKnownPosition;
    _lastKnownPosition = position;

    if (!stalled) {
      _retriedThisStall = false;
      _scheduleWatchdog(generation);
      return;
    }

    if (_retriedThisStall) {
      // Ya se reintentó una vez para este estancamiento y sigue igual: es
      // un fallo real, no un corte pasajero.
      _onPlaybackFailed();
      return;
    }
    _retriedThisStall = true;

    final bool recovered = await _loadAndPlay(
      baseUrl: _baseUrl!,
      assetId: _assetId!,
      seekTo: _lastKnownPosition,
    );
    if (!recovered || generation != _generation) {
      return;
    }
    _scheduleWatchdog(generation);
  }
}
