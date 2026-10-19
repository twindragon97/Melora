/// Pruebas de `RealAudioPlayback` (M17 P7, ADR-0018): el camino feliz, el
/// reintento por estancamiento, y que un segundo estancamiento seguido avisa
/// en vez de reintentar sin fin. Sin `just_audio` de por medio -- `AudioEngine`
/// existe justamente para poder sustituirlo por un doble en pruebas unitarias
/// (ver el docstring de `lib/playback/audio_engine.dart`).
library;

import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/media_tickets_repository.dart';
import 'package:melora_client/data/api/media_tickets_responses.dart';
import 'package:melora_client/playback/audio_engine.dart';
import 'package:melora_client/playback/real_audio_playback.dart';

/// Motor falso: registra cada llamada en orden (`load:<url>`, `seek:<ms>`,
/// `play`, `pause`) para poder comprobar no solo que se llamó, sino el orden
/// -- en particular que todo `load` va seguido de un `seek` (ADR-0018 §6).
class _FakeAudioEngine implements AudioEngine {
  final List<double> volumes = <double>[];

  @override
  Future<void> setVolume(double volume) async {
    volumes.add(volume);
  }

  final List<String> calls = <String>[];

  @override
  bool playing = true;

  @override
  Duration position = Duration.zero;

  bool throwOnLoad = false;

  /// Si se fija, `load()` espera a que el test complete esta puerta antes de
  /// seguir -- deja que el test interleave una llamada (p. ej. `stop()`)
  /// a mitad de la secuencia `load` + `seek` + `play`, después de que el
  /// ticket ya se resolvió pero antes de que la secuencia termine.
  Completer<void>? loadGate;

  /// Simula el `seek()` colgado que ADR-0018 §3 midió en Android/ExoPlayer
  /// cuando la fuente falla: ni lanza ni se resuelve nunca.
  bool hangOnSeek = false;

  /// Si se fija, el próximo `seek()` espera a que el test complete esta
  /// puerta antes de registrarse -- de un solo uso (se consume en ese mismo
  /// `seek()`), para que solo bloquee la llamada que el test quiere
  /// bloquear y no las que lleguen después de otra pista. Deja simular que
  /// un `seek()` de `restartLoadedTrack` sigue en vuelo cuando otra
  /// operación (`stop()` + `play()` nuevo) ya tomó el relevo.
  Completer<void>? seekGate;

  /// Simula lo que el contrato de `just_audio`'s `play()` **permite**, no lo
  /// medido en Android (ahí, en emulador con la build anterior, resuelve
  /// pronto): el futuro no completa al arrancar el sonido, completa al
  /// terminar la pista (o pausarse/detenerse) -- aquí, nunca, porque el test
  /// no modela ese final. Es una prueba de resiliencia al contrato, no de
  /// conducta observada: sirve para probar que `RealAudioPlayback` no
  /// espera este futuro dentro del límite de 15 s, pase lo que pase con la
  /// plataforma real.
  bool hangOnPlay = false;

  /// Callback que `RealAudioPlayback` registró con [setOnTrackEnded]. El
  /// test lo dispara llamando [completeTrack] para simular que el motor
  /// llegó a `ProcessingState.completed` (D-126).
  void Function()? _onTrackEnded;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {
    _onTrackEnded = onTrackEnded;
  }

  /// Simula que el motor terminó de reproducir la fuente cargada entera.
  void completeTrack() {
    _onTrackEnded?.call();
  }

  @override
  Future<void> load(String url) async {
    if (throwOnLoad) {
      throw Exception('fallo de carga simulado');
    }
    final Completer<void>? gate = loadGate;
    if (gate != null) {
      await gate.future;
    }
    calls.add('load:$url');
  }

  @override
  Future<void> play() async {
    calls.add('play');
    if (hangOnPlay) {
      return Completer<void>().future; // nunca se completa, a propósito
    }
  }

  @override
  Future<void> pause() async {
    calls.add('pause');
  }

  @override
  Future<void> seek(Duration position) async {
    if (hangOnSeek) {
      return Completer<void>().future; // nunca se completa, a propósito
    }
    final Completer<void>? gate = seekGate;
    if (gate != null) {
      seekGate = null; // un solo uso
      await gate.future;
    }
    calls.add('seek:${position.inMilliseconds}');
  }

  @override
  Future<void> dispose() async {
    calls.add('dispose');
  }
}

/// Repositorio de tickets falso: responde con lo que el test configure, y
/// registra qué `assetId` se pidió cada vez.
class _FakeTicketsRepository implements MediaTicketsRepository {
  final List<String> requestedAssetIds = <String>[];
  MediaTicketsResult Function(String assetId)? _responder;

  /// Si se fija, tiene prioridad sobre [_responder]: deja que el test
  /// decida *cuándo* responde el ticket, no solo con qué -- hace falta para
  /// simular un ticket que llega tarde, después de que otra pista ya
  /// invalidó la generación que lo pidió.
  Future<MediaTicketsResult>? _pendingResponse;

  void respondWithFuture(Future<MediaTicketsResult> response) {
    _pendingResponse = response;
  }

  void respondWith({required String url}) {
    _responder = (String assetId) => MediaTicketsSuccess(
      MediaTicketsResponse(
        tickets: <MediaTicketResponse>[
          MediaTicketResponse(
            assetId: assetId,
            profile: kDefaultAudioTicketProfile,
            ticket: 'ticket-$assetId',
            url: url,
            expiresAt: '2030-01-01T00:00:00Z',
          ),
        ],
        unavailableAssetIds: const <String>[],
      ),
    );
  }

  void respondUnavailable() {
    _responder = (String assetId) => const MediaTicketsSuccess(
      MediaTicketsResponse(
        tickets: <MediaTicketResponse>[],
        unavailableAssetIds: <String>[],
      ),
    );
  }

  @override
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  }) async {
    requestedAssetIds.add(assetId);
    final Future<MediaTicketsResult>? pending = _pendingResponse;
    if (pending != null) {
      // Un solo uso: la próxima petición (la de la pista que sí debe
      // resolverse) vuelve a mirar `_responder`.
      _pendingResponse = null;
      return pending;
    }
    return _responder!(assetId);
  }
}

/// Planificador manual: en vez de un `Timer` real, guarda el callback del
/// vigía y deja que el test decida cuándo "pasa" un intervalo.
///
/// Se declara con tipo `Function` (no `void Function()`) a propósito: el
/// callback real devuelve `Future<void>` aunque `AudioWatchdogScheduler` lo
/// declare como `void Function()` (el resultado se descarta en producción).
/// Guardarlo como `Function` y llamarlo de forma dinámica deja recuperar esa
/// `Future` real para poder esperarla en el test -- sin esto, `elapse()` no
/// podría garantizar que el tick terminó antes de comprobar el resultado.
class _ManualScheduler {
  Function? _pending;
  Duration? _lastScheduledDelay;

  /// Si hay algo programado esperando su turno -- lo usa el test del vigía
  /// armado tras un `play()` que nunca resuelve, para comprobar que
  /// `_scheduleWatchdog` sí llegó a ejecutarse.
  bool get hasPending => _pending != null;

  /// El `delay` con el que se programó la última llamada a [schedule].
  ///
  /// `hasPending` por sí solo no basta para saber **qué** quedó armado:
  /// `_pending` es una sola ranura, y tanto el límite de una carga
  /// ([audioLoadSequenceTimeout]) como el vigía ([audioWatchdogInterval])
  /// la ocupan con el mismo mecanismo -- tras cualquier carga con ticket
  /// resoluble, la ranura siempre está ocupada, se haya armado el vigía o
  /// no. Guardar el `delay` sí distingue: los dos valores son distintos
  /// (15 s contra 5 s), así que comprobar cuál quedó programado por última
  /// vez demuestra que fue [_scheduleWatchdog] quien sobrescribió la ranura,
  /// no solo que algo la ocupa.
  Duration? get lastScheduledDelay => _lastScheduledDelay;

  /// Registro de **todas** las llamadas a [schedule], por su `delay` --
  /// nunca se vacía (a diferencia de [_pending], que [elapse] sí consume).
  ///
  /// Hace falta porque la ranura única de [_pending] esconde una duplicación:
  /// dos llamadas a `_scheduleWatchdog` seguidas (regresión de `00d6ae2`,
  /// revisión de hoy -- `resume()` y el `play()` público programando cada
  /// uno su propio vigía para la misma generación) se ven, a través de
  /// `_pending`, igual que una sola -- la segunda simplemente sobrescribe la
  /// referencia de la primera, y `hasPending`/`lastScheduledDelay` no pueden
  /// distinguir "se programó una vez" de "se programó dos veces y la
  /// segunda pisó a la primera". Este registro sí lo distingue: cuenta
  /// cuántas veces se programó cada `delay`, sin que una llamada borre el
  /// rastro de la anterior.
  final List<Duration> scheduledDelays = <Duration>[];

  void schedule(Duration delay, Function onElapsed) {
    _pending = onElapsed;
    _lastScheduledDelay = delay;
    scheduledDelays.add(delay);
  }

  Future<void> elapse() async {
    final Function? callback = _pending;
    _pending = null;
    final dynamic result = callback?.call();
    if (result is Future) {
      await result;
    }
  }
}

/// Reloj manual para el guard de [minimumRealPlaybackDuration] (D-139): en
/// vez de `DateTime.now()`, el test decide cuánto tiempo real "pasó" entre
/// que se emite `play()` y que el motor señala el final, con [advance].
class _ManualClock {
  DateTime _current = DateTime(2026);

  DateTime now() => _current;

  void advance(Duration duration) {
    _current = _current.add(duration);
  }
}

void main() {
  late _FakeAudioEngine engine;
  late _FakeTicketsRepository tickets;
  late _ManualScheduler scheduler;
  late _ManualClock clock;
  late int failedCalls;
  late RealAudioPlayback playback;

  setUp(() {
    engine = _FakeAudioEngine();
    tickets = _FakeTicketsRepository();
    scheduler = _ManualScheduler();
    clock = _ManualClock();
    failedCalls = 0;
    playback = RealAudioPlayback(
      engine: engine,
      ticketsRepository: tickets,
      onPlaybackFailed: () => failedCalls++,
      scheduler: scheduler.schedule,
      clock: clock.now,
    );
  });

  test(
    'camino feliz: pide el ticket, carga, hace seek a cero y reproduce',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');

      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      expect(tickets.requestedAssetIds, <String>['asset-1']);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
      ]);
      expect(failedCalls, 0);
    },
  );

  test(
    'reintento por estancamiento: pide ticket de nuevo y hace seek a la posición guardada',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // Primer tick: la posición avanzó -> no hay estancamiento, se reprograma
      // sin tocar el motor.
      engine.position = const Duration(seconds: 5);
      await scheduler.elapse();

      // Segundo tick: la posición no avanzó desde el anterior -> estancado,
      // se reintenta desde la posición guardada (5s), no desde cero.
      await scheduler.elapse();

      expect(tickets.requestedAssetIds, <String>['asset-1', 'asset-1']);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        // El reintento: cada `load` va seguido de su propio `seek`, nunca el
        // de la carga anterior (ADR-0018 §6, consecuencia 1).
        'load:http://stream.test/asset-1',
        'seek:5000',
        'play',
      ]);
      expect(failedCalls, 0);
    },
  );

  test(
    'un segundo estancamiento seguido avisa en vez de reintentar sin fin',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // La posición nunca avanza de 0: estancado desde el primer tick.
      await scheduler.elapse(); // 1er estancamiento -> reintenta
      await scheduler.elapse(); // 2do estancamiento seguido -> avisa

      expect(failedCalls, 1);
      // Solo un reintento (dos peticiones de ticket en total): el segundo
      // estancamiento no dispara una tercera.
      expect(tickets.requestedAssetIds, <String>['asset-1', 'asset-1']);
    },
  );

  test(
    'recuperarse de un estancamiento permite reintentar otra vez más tarde',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await scheduler.elapse(); // estancado en 0 -> reintenta (ticket #2)

      // Tras el reintento, la posición por fin avanza: ya no está estancado,
      // así que el próximo estancamiento debe poder reintentar de nuevo.
      engine.position = const Duration(seconds: 1);
      await scheduler.elapse(); // se recupera, reprograma

      await scheduler
          .elapse(); // estancado otra vez -> 2do reintento (ticket #3)

      expect(tickets.requestedAssetIds, <String>[
        'asset-1',
        'asset-1',
        'asset-1',
      ]);
      expect(failedCalls, 0);
    },
  );

  test(
    'posición que repta (revisión de hoy, quinto hallazgo de la misma forma: '
    'cualquier avance repone `_retriedThisStall`, así que alternar '
    'estancado/avanzó-un-instante nunca llegaba a un segundo estancamiento '
    'seguido): tras `maxWatchdogReloadsPerGeneration` recargas, la cota '
    'nueva falla en vez de seguir recargando sin fin',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // Cada ciclo: un tick estancado (dispara una recarga) seguido de un
      // tick que avanza un solo milisegundo -- lo bastante para que
      // `stalled` sea falso y `_retriedThisStall` se reponga, pero muy por
      // debajo de `significantPlaybackProgress`. Sin la cota nueva, este
      // ciclo se repite para siempre; con ella, se agota a las
      // `maxWatchdogReloadsPerGeneration` recargas.
      for (int i = 0; i < maxWatchdogReloadsPerGeneration; i++) {
        await scheduler.elapse(); // estancado -> recarga
        engine.position = engine.position + const Duration(milliseconds: 1);
        await scheduler.elapse(); // avanzó un instante -> repone el permiso
      }

      // Cota ya agotada: el próximo estancamiento debe fallar, no recargar
      // una cuarta vez.
      await scheduler.elapse();

      expect(failedCalls, 1);
      // Una petición de ticket por `play()` inicial, más una por cada
      // recarga -- nunca una quinta.
      expect(
        tickets.requestedAssetIds,
        List<String>.filled(1 + maxWatchdogReloadsPerGeneration, 'asset-1'),
      );
      expect(scheduler.hasPending, isFalse);
    },
  );

  test('sin ticket disponible: avisa y no toca el motor', () async {
    tickets.respondUnavailable();

    await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

    expect(failedCalls, 1);
    expect(engine.calls, isEmpty);
  });

  test(
    'un `seek` que nunca se completa acaba avisando por el límite de tiempo, no colgado para siempre',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      engine.hangOnSeek = true;

      final Future<void> future = playback.play(
        baseUrl: 'http://melora.test',
        assetId: 'asset-1',
      );

      // Deja que se resuelva el ticket y se programe el límite de tiempo
      // antes de "pasarlo" -- si `elapse()` se llamara antes, el
      // planificador falso todavía no tendría nada pendiente.
      await Future<void>.delayed(Duration.zero);

      await scheduler.elapse(); // vence el límite: el `seek` nunca iba a volver

      await future;

      expect(failedCalls, 1);
      // `seek` se quedó colgado, así que nunca llegó a registrarse -- ni
      // `play`, que iba después en la secuencia.
      expect(engine.calls, <String>['load:http://stream.test/asset-1']);
    },
  );

  test(
    'el ticket trae una ruta relativa: el motor recibe la URL absoluta, anclada al baseUrl',
    () async {
      tickets.respondWith(
        url: '/api/v1/media/audio/asset-1?prf=original&ticket=abc',
      );

      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      expect(engine.calls, isNotEmpty);
      final String loadedUrl = engine.calls.first.substring('load:'.length);
      expect(loadedUrl, startsWith('http://'));
      expect(loadedUrl, contains('melora.test'));
      expect(
        loadedUrl,
        'http://melora.test/api/v1/media/audio/asset-1?prf=original&ticket=abc',
      );
    },
  );

  test(
    'baseUrl con barra final y sin ella anclan la misma URL absoluta',
    () async {
      tickets.respondWith(
        url: '/api/v1/media/audio/asset-1?prf=original&ticket=abc',
      );
      await playback.play(baseUrl: 'http://melora.test/', assetId: 'asset-1');
      final String withTrailingSlash = engine.calls.first;

      engine = _FakeAudioEngine();
      tickets = _FakeTicketsRepository();
      tickets.respondWith(
        url: '/api/v1/media/audio/asset-1?prf=original&ticket=abc',
      );
      playback = RealAudioPlayback(
        engine: engine,
        ticketsRepository: tickets,
        onPlaybackFailed: () => failedCalls++,
        scheduler: scheduler.schedule,
      );
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      final String withoutTrailingSlash = engine.calls.first;

      expect(withTrailingSlash, withoutTrailingSlash);
    },
  );

  test(
    'la query del ticket llega intacta: ni prf ni ticket se recodifican',
    () async {
      const String ticketValue = 'eyJhbGci.OiJIUzI1-NiJ9_abc-DEF_123';
      tickets.respondWith(
        url: '/api/v1/media/audio/asset-1?prf=original&ticket=$ticketValue',
      );

      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      final String loadedUrl = engine.calls.first.substring('load:'.length);
      final Uri parsed = Uri.parse(loadedUrl);
      expect(parsed.queryParameters['prf'], 'original');
      expect(parsed.queryParameters['ticket'], ticketValue);
    },
  );

  test('si el ticket ya trae una URL absoluta, se respeta tal cual', () async {
    tickets.respondWith(url: 'http://stream.test/asset-1');

    await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

    expect(engine.calls.first, 'load:http://stream.test/asset-1');
  });

  test(
    'una carga que termina dentro del límite no avisa, ni cuando el vigía corre después',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');

      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      expect(failedCalls, 0);

      // Lo único pendiente en el planificador a esta altura es el vigía: el
      // límite de la carga se programó y se sobrescribió sin disparar,
      // porque la secuencia terminó antes. "Pasar" el vigía no debe
      // confundirse con un vencimiento del límite.
      engine.position = const Duration(seconds: 5);
      await scheduler.elapse();

      expect(failedCalls, 0);
    },
  );

  test('un `play()` que nunca resuelve (lo que el contrato de just_audio '
      'permite, no lo medido en Android) no dispara el fallo de los 15 s, '
      'y el vigía queda armado', () async {
    tickets.respondWith(url: 'http://stream.test/asset-1');
    engine.hangOnPlay = true;

    await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

    expect(failedCalls, 0);
    expect(engine.calls, <String>[
      'load:http://stream.test/asset-1',
      'seek:0',
      'play',
    ]);
    // Si `play()` todavía se esperara dentro de la carrera, `play()`
    // público nunca habría llegado a esta línea (se habría quedado
    // colgado hasta que el test lo forzara con `scheduler.elapse()`, cosa
    // que aquí no se hace a propósito), y mucho menos a armar el vigía.
    //
    // `hasPending` no basta: la carga ya ocupó la ranura con el límite de
    // 15 s antes de que `_scheduleWatchdog` tuviera ocasión de
    // sobrescribirla, así que seguiría en `true` aunque
    // `_scheduleWatchdog(myGeneration)` no se llamara nunca. Comprobar el
    // `delay` programado por última vez sí distingue: solo vale
    // `audioWatchdogInterval` (5 s) si de verdad fue el vigía quien
    // sobrescribió la ranura, y no `audioLoadSequenceTimeout` (15 s), que
    // es lo que quedaría si `_scheduleWatchdog` no se ejecutara.
    expect(scheduler.hasPending, isTrue);
    expect(scheduler.lastScheduledDelay, audioWatchdogInterval);
  }, timeout: const Timeout(Duration(seconds: 5)));

  test(
    'relanzar el mismo asset ya cargado, sin `stop()` de por medio y con la '
    'cadena del vigía de la generación anterior todavía viva, arma el vigía '
    'para la generación nueva -- un estancamiento posterior sí se detecta '
    '(defecto confirmado de `52f93e2`: esa guarda nueva de `play()`, '
    '`if (!_watchdogScheduled) _scheduleWatchdog(...)`, no armaba nada '
    'porque `play()` no reponía `_watchdogScheduled` entre sus resets -- solo '
    '`dispose()`, `stop()`, el camino de `!started` y los retornos de '
    '`_onWatchdogTick` lo hacen -- y el tick de la generación vieja, al '
    'morir, no la limpia a propósito, ver su comentario. Camino real: '
    '`PlaybackController.setNowPlaying` solo llama a `stop()` cuando el '
    'asset cambia, así que volver a tocar en la cola la pista que ya suena '
    'llega aquí con la bandera en `true`)',
    () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');

      // Primera reproducción: dentro de la misma generación, la cadena del
      // vigía queda viva (`_watchdogScheduled == true`) sin que ningún tick
      // haya corrido todavía.
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      expect(scheduler.lastScheduledDelay, audioWatchdogInterval);

      // Relanzar el mismo asset sin `stop()` de por medio -- la generación
      // cambia, pero antes del arreglo `_watchdogScheduled` seguía en
      // `true`, heredado de la generación anterior.
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // Exactamente una cadena nueva armada aquí, no dos: el planificador
      // falso de una sola ranura no puede retener un `Timer` real de la
      // generación vieja a la vez que uno de la nueva, así que esto no
      // prueba la ausencia de un `Timer` huérfano por sí solo -- lo que sí
      // prueba, junto con la lectura de `_onWatchdogTick` (primera línea:
      // `if (generation != _generation) return;`, sin tocar
      // `_watchdogScheduled`), es que un `Timer` de la generación 1 que
      // llegara a disparar más tarde encontraría esa comprobación y no
      // haría nada -- el mismo camino, ya probado, que un tick obsoleto
      // sigue en cualquier otro cambio de pista.
      expect(
        scheduler.scheduledDelays
            .where((Duration delay) => delay == audioWatchdogInterval)
            .length,
        2,
      );

      // La pista "avanza" tras el segundo arranque: el primer tick de la
      // generación nueva no debe verla estancada, solo reprogramarse.
      engine.position = const Duration(seconds: 5);
      await scheduler.elapse();

      // Si el vigía de verdad vigila la generación nueva, sigue armado tras
      // ese primer tick. Con el defecto, la guarda nunca programó nada para
      // esta generación, así que no queda nada pendiente aquí.
      expect(scheduler.hasPending, isTrue);
      expect(scheduler.lastScheduledDelay, audioWatchdogInterval);

      // Ahora sí se estanca: dos ticks seguidos sin avanzar deben avisar,
      // igual que en la generación inicial.
      await scheduler.elapse(); // 1er estancamiento -> reintenta
      await scheduler.elapse(); // 2do estancamiento seguido -> avisa

      expect(failedCalls, 1);
    },
  );

  group('dispose (M18 bugfix: cerrar la ventana mientras suena)', () {
    test('libera el motor', () async {
      await playback.dispose();

      expect(engine.calls, <String>['dispose']);
    });

    test('liberar sin haber reproducido nada no lanza', () async {
      await expectLater(playback.dispose(), completes);
    });

    test(
      'liberar dos veces no lanza, y solo libera el motor una vez',
      () async {
        await playback.dispose();
        await playback.dispose();

        expect(engine.calls, <String>['dispose']);
      },
    );

    test('el vigía no vuelve a dispararse después de liberar', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.dispose();

      // Si quedó un tick del vigía pendiente en el planificador, "pasarlo"
      // tras liberar no debe pedir un ticket nuevo ni avisar de fallo: la
      // generación ya cambió, igual que al empezar una pista nueva con
      // `play()`.
      await scheduler.elapse();

      expect(tickets.requestedAssetIds, <String>['asset-1']);
      expect(failedCalls, 0);
    });
  });

  group('pause, resume y seek (M18 P1)', () {
    test(
      'pausar sin haber reproducido nada no lanza ni toca el motor',
      () async {
        await expectLater(playback.pause(), completes);
        expect(engine.calls, isEmpty);
      },
    );

    test('reanudar sin haber cargado no lanza ni toca el motor', () async {
      await expectLater(playback.resume(), completes);
      expect(engine.calls, isEmpty);
    });

    test('buscar sin pista no lanza ni toca el motor', () async {
      await expectLater(playback.seek(const Duration(seconds: 10)), completes);
      expect(engine.calls, isEmpty);
    });

    test('pausa: pide al motor que pause', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.pause();

      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'pause',
      ]);
    });

    test(
      'reanudar: pide al motor que reproduzca, sin recargar ni pedir ticket de nuevo',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
        await playback.pause();
        engine.playing = false;

        await playback.resume();

        expect(tickets.requestedAssetIds, <String>['asset-1']);
        expect(engine.calls, <String>[
          'load:http://stream.test/asset-1',
          'seek:0',
          'play',
          'pause',
          'play',
        ]);
      },
    );

    test(
      'seek: reposiciona el motor sin recargar ni pedir ticket de nuevo',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        await playback.seek(const Duration(seconds: 42));

        expect(tickets.requestedAssetIds, <String>['asset-1']);
        expect(engine.calls, <String>[
          'load:http://stream.test/asset-1',
          'seek:0',
          'play',
          'seek:42000',
        ]);
      },
    );

    test(
      'position: pasa la posición del motor mientras hay pista cargada',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        engine.position = const Duration(seconds: 7);

        expect(playback.position, const Duration(seconds: 7));
      },
    );

    test('position: cero si nunca se reprodujo nada', () {
      expect(playback.position, Duration.zero);
    });

    test('position: cero tras liberar', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      engine.position = const Duration(seconds: 7);

      await playback.dispose();

      expect(playback.position, Duration.zero);
    });

    test('riesgo 1 (m18-playback-controls.md §4): pausar y dejar pasar varios '
        'ticks del vigía no provoca ninguna recarga', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.pause();
      engine.playing = false;

      // Varios ticks: el primero ve la pausa y corta la cadena del vigía;
      // los siguientes no tienen nada pendiente que "pasar".
      await scheduler.elapse();
      await scheduler.elapse();
      await scheduler.elapse();

      expect(tickets.requestedAssetIds, <String>['asset-1']);
      expect(failedCalls, 0);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'pause',
      ]);
    });

    test('reanudar reprograma el vigía: un estancamiento tras reanudar sigue '
        'detectándose', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.pause();
      engine.playing = false;
      await scheduler.elapse(); // corta la cadena del vigía

      await playback.resume();
      engine.playing = true;

      // La posición no avanza tras reanudar (sigue en el valor con el que
      // arrancó la pista): estancado.
      await scheduler.elapse();

      expect(tickets.requestedAssetIds, <String>['asset-1', 'asset-1']);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'pause',
        'play',
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
      ]);
    });

    test('resume() rearma el reloj del guard de D-139 (defecto confirmado, '
        'revisión de hoy): un final instantáneo tras reanudar se trata como '
        'fallo, no como fin legítimo', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // La pista sonó bien el mínimo antes de pausar -- sin el arreglo,
      // `hasPlayedLongEnough` ya leería `true` para siempre a partir de
      // aquí, sin importar cuánto dure la pausa.
      clock.advance(minimumRealPlaybackDuration);
      await playback.pause();
      engine.playing = false;

      await playback.resume();
      engine.playing = true;

      int trackEndedCalls = 0;
      playback.setOnTrackEnded(() => trackEndedCalls++);

      // El motor señala el final en el mismo instante de reanudar -- el
      // caso del ticket caducado durante la pausa (ADR-0008 §5.2, hasta 6h).
      engine.completeTrack();

      expect(trackEndedCalls, 0);
      expect(failedCalls, 1);
    });

    test('resume() arma el vigía aunque el futuro de `play()` no resuelva '
        '(defecto confirmado, revisión de hoy; lo que el contrato de '
        '`just_audio` permite, no lo medido en Android)', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.pause();
      engine.playing = false;
      await scheduler.elapse(); // corta la cadena del vigía

      engine.hangOnPlay = true;
      await playback.resume();
      engine.playing = true;

      // Si `resume()` todavía esperara `_engine.play()` directamente, esta
      // línea nunca se alcanzaría -- se quedaría colgada hasta que el test
      // forzara el futuro, cosa que aquí no se hace a propósito (ver el
      // mismo razonamiento en el test del `play()` que nunca resuelve).
      expect(scheduler.hasPending, isTrue);
      expect(scheduler.lastScheduledDelay, audioWatchdogInterval);
    }, timeout: const Timeout(Duration(seconds: 5)));

    test('riesgo 2 (ADR-0008 §5.2): un seek que el motor no llega a aplicar no '
        'hace que el vigía reinicie la pista desde cero', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // La pista llevaba 10s cuando el usuario busca el minuto 2 (120s),
      // pero el ticket ya caducó (ADR-0008 §5.2): el `seek` del motor no
      // lanza (ADR-0018 §6), simplemente no llega a mover la posición real
      // -- se queda en los 10s de antes del seek.
      engine.position = const Duration(seconds: 10);
      await playback.seek(const Duration(seconds: 120));

      await scheduler.elapse(); // el vigía ve 10s <= 120s: estancado

      expect(tickets.requestedAssetIds, <String>['asset-1', 'asset-1']);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'seek:120000',
        // El vigía repara desde la última posición que de verdad midió en
        // el motor (10s): nunca desde cero. No reproduce exactamente el
        // `Range` que ADR-0008 §5.2 pide reintentar -- `seek()` no puede
        // distinguir "el 401 me impidió llegar a 120s" de "sí llegué y es
        // de ahí de donde me he cortado" sin que el motor exponga el error
        // (riesgo 4), así que usa el dato que sí tiene: la posición medida.
        // Lo que sí garantiza, y es lo que pide el riesgo 2, es que un
        // seek fallido nunca hace saltar la pista al principio.
        'load:http://stream.test/asset-1',
        'seek:10000',
        'play',
      ]);
    });

    test(
      'regresión de `00d6ae2`: pausar y volver a pulsar play mientras el '
      'ticket inicial sigue en vuelo no duplica la emisión de `play()` ni '
      'la cadena del vigía',
      () async {
        final Completer<MediaTicketsResult> pendingTicket =
            Completer<MediaTicketsResult>();
        tickets.respondWithFuture(pendingTicket.future);

        final Future<void> firstPlay = playback.play(
          baseUrl: 'http://melora.test',
          assetId: 'asset-1',
        );

        // `play()` ya fijó `_assetId` síncronamente (ver su docstring) antes
        // de este punto, así que pausar y reanudar aquí es el mismo camino
        // que un usuario real pulsando pausa y volviendo a pulsar play antes
        // de que el servidor conteste el ticket -- no una rareza del test.
        await playback.pause();
        await playback.resume();

        pendingTicket.complete(
          const MediaTicketsSuccess(
            MediaTicketsResponse(
              tickets: <MediaTicketResponse>[
                MediaTicketResponse(
                  assetId: 'asset-1',
                  profile: kDefaultAudioTicketProfile,
                  ticket: 'ticket-asset-1',
                  url: 'http://stream.test/asset-1',
                  expiresAt: '2030-01-01T00:00:00Z',
                ),
              ],
              unavailableAssetIds: <String>[],
            ),
          ),
        );
        await firstPlay;

        // Sin el arreglo, `resume()` reemitía `play()` de inmediato sobre
        // un motor todavía sin fuente cargada, y la carga en vuelo volvía a
        // emitirlo al terminar -- dos `play()` para un solo `play()` del
        // usuario.
        expect(engine.calls.where((String call) => call == 'play').length, 1);
        // Y programaba su propio vigía además del que arma `play()` público
        // al terminar la carga -- dos cadenas para la misma generación,
        // compartiendo un solo `_lastKnownPosition`.
        expect(
          scheduler.scheduledDelays
              .where((Duration delay) => delay == audioWatchdogInterval)
              .length,
          1,
        );
      },
    );

    test(
      'cambio de pista con el ticket de la vieja aún en vuelo: pausar y '
      'reanudar B no se queda bloqueado por la carga obsoleta de A '
      '(`_hasLoadInFlight` debe mirar la generación vigente, no cualquiera)',
      () async {
        final Completer<MediaTicketsResult> pendingTicketA =
            Completer<MediaTicketsResult>();
        tickets.respondWithFuture(pendingTicketA.future);

        final Future<void> playA = playback.play(
          baseUrl: 'http://melora.test',
          assetId: 'asset-A',
        );

        // B toma el relevo antes de que el ticket de A responda -- A sigue
        // con su `_loadAndPlay` en vuelo, esperando ese ticket.
        tickets.respondWith(url: 'http://stream.test/asset-B');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-B');

        expect(engine.calls, <String>[
          'load:http://stream.test/asset-B',
          'seek:0',
          'play',
        ]);

        await playback.pause();
        engine.playing = false;
        await playback.resume();

        // Con el ticket de A todavía sin resolver, `resume()` debe emitir
        // `play()` sobre B: la carga en vuelo es de A, una generación ya
        // obsoleta, no de la vigente.
        expect(
          engine.calls.where((String call) => call == 'play').length,
          2,
          reason: 'resume() no debería quedarse en no-op por una carga '
              'obsoleta de otra generación',
        );

        pendingTicketA.complete(
          const MediaTicketsSuccess(
            MediaTicketsResponse(
              tickets: <MediaTicketResponse>[],
              unavailableAssetIds: <String>[],
            ),
          ),
        );
        await playA;
      },
    );
  });

  group('restartLoadedTrack (defecto confirmado, revisión de hoy: repetir-una '
      'con seek+resume no rearmaba el guard de D-139)', () {
    test('sin pista cargada no lanza ni toca el motor', () async {
      await expectLater(playback.restartLoadedTrack(), completes);
      expect(engine.calls, isEmpty);
    });

    test('pide al motor que busque el principio y reproduzca, sin recargar ni '
        'pedir ticket de nuevo', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.restartLoadedTrack();

      expect(tickets.requestedAssetIds, <String>['asset-1']);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'seek:0',
        'play',
      ]);
    });

    test('rearma el reloj del guard de D-139: un final instantáneo tras el '
        'reinicio no se cuela como legítimo', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // La pista sonó bien el tiempo mínimo antes de este giro -- sin el
      // arreglo, `hasPlayedLongEnough` ya leería `true` para siempre a
      // partir de aquí.
      clock.advance(minimumRealPlaybackDuration);
      await playback.restartLoadedTrack();

      int trackEndedCalls = 0;
      playback.setOnTrackEnded(() => trackEndedCalls++);

      // El motor señala el final en el mismo instante del reinicio -- el
      // caso del ticket caducado o el fichero borrado. Con el reloj
      // rearmado, esto no toca el mínimo y se trata como fallo.
      engine.completeTrack();

      expect(trackEndedCalls, 0);
      expect(failedCalls, 1);
    });

    test('un final que sí tarda el mínimo tras el reinicio sigue tratándose '
        'como legítimo', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      clock.advance(minimumRealPlaybackDuration);
      await playback.restartLoadedTrack();

      int trackEndedCalls = 0;
      playback.setOnTrackEnded(() => trackEndedCalls++);

      clock.advance(minimumRealPlaybackDuration);
      engine.completeTrack();

      expect(trackEndedCalls, 1);
      expect(failedCalls, 0);
    });

    test('reprograma el vigía: un estancamiento tras el reinicio sigue '
        'detectándose', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // Camino real de producción: el motor señala un final legítimo
      // (D-126), que deja `_watchdogScheduled` en falso antes de llamar a
      // `restartLoadedTrack` (vía el callback que registraría
      // `PlaybackController`).
      clock.advance(minimumRealPlaybackDuration);
      engine.completeTrack();

      await playback.restartLoadedTrack();

      // La posición no avanza tras el reinicio: estancado.
      await scheduler.elapse();

      expect(tickets.requestedAssetIds, <String>['asset-1', 'asset-1']);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'seek:0',
        'play',
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
      ]);
    });

    test('carrera (defecto confirmado, revisión de hoy): `stop()` + `play()` '
        'de otra pista durante el `seek` del reinicio no reemite `play` '
        'sobre la pista nueva ni la saca de su propio reinicio', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      final Completer<void> seekGateA = Completer<void>();
      engine.seekGate = seekGateA;

      // El reinicio arranca y se queda bloqueado a mitad de su propio
      // `seek(0)` -- la ventana en la que, en producción, "siguiente" puede
      // colarse mientras repetir-una sigue en vuelo.
      final Future<void> restartFuture = playback.restartLoadedTrack();
      await Future<void>.delayed(Duration.zero);
      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
      ]);

      // "Siguiente": calla el motor y arranca B (asset-2) mientras el
      // reinicio de A sigue bloqueado en su `seek`.
      await playback.stop();
      tickets.respondWith(url: 'http://stream.test/asset-2');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-2');

      // El `seek` bloqueado del reinicio de A por fin se resuelve, ya con B
      // sonando.
      seekGateA.complete();
      await restartFuture;

      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'pause',
        'load:http://stream.test/asset-2',
        'seek:0',
        'play',
        // El `seek` obsoleto de A sí llega a registrarse (ya estaba en
        // vuelo cuando se calló el motor), pero la comprobación de
        // generación corta el reinicio justo después: sin el arreglo, aquí
        // habría un `play` extra sobre B.
        'seek:0',
      ]);
      expect(playback.hasLoadedTrack, isTrue);
      expect(playback.loadedAssetId, 'asset-2');
    });
  });

  group('stop (M18 bugfix: callar el motor al avanzar/retroceder la cola)', () {
    test(
      'parar sin haber reproducido nada no lanza ni toca el motor',
      () async {
        await expectLater(playback.stop(), completes);
        expect(engine.calls, isEmpty);
      },
    );

    test('para: pausa el motor y olvida la pista cargada', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.stop();

      expect(engine.calls, <String>[
        'load:http://stream.test/asset-1',
        'seek:0',
        'play',
        'pause',
      ]);
      expect(playback.hasLoadedTrack, isFalse);
      expect(playback.loadedAssetId, isNull);
    });

    test('tras parar, pausar/reanudar/buscar vuelven a ser no-op', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      await playback.stop();
      engine.calls.clear();

      await playback.pause();
      await playback.resume();
      await playback.seek(const Duration(seconds: 5));

      expect(engine.calls, isEmpty);
    });

    test('tras parar, el vigía ya programado no reintenta', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      await playback.stop();
      // Si quedó un tick del vigía pendiente, "pasarlo" tras parar no debe
      // pedir un ticket nuevo ni avisar de fallo -- misma mecánica que
      // `dispose`: incrementar la generación invalida el tramo anterior.
      await scheduler.elapse();

      expect(tickets.requestedAssetIds, <String>['asset-1']);
      expect(failedCalls, 0);
    });

    test('hasLoadedTrack/loadedAssetId reflejan la pista cargada', () async {
      expect(playback.hasLoadedTrack, isFalse);
      expect(playback.loadedAssetId, isNull);

      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      expect(playback.hasLoadedTrack, isTrue);
      expect(playback.loadedAssetId, 'asset-1');
    });
  });

  group('setOnPlaybackFailed (revisión de M18, hallazgo medio: el '
      'controlador debe enterarse del fallo, no solo el toast)', () {
    test('sin ticket disponible: avisa al callback del constructor y al '
        'registrado con setOnPlaybackFailed', () async {
      int listenerCalls = 0;
      playback.setOnPlaybackFailed(() => listenerCalls++);
      tickets.respondUnavailable();

      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      expect(failedCalls, 1);
      expect(listenerCalls, 1);
    });

    test(
      'la secuencia load+seek+play vencida también avisa al listener',
      () async {
        int listenerCalls = 0;
        playback.setOnPlaybackFailed(() => listenerCalls++);
        tickets.respondWith(url: 'http://stream.test/asset-1');
        engine.hangOnSeek = true;

        final Future<void> future = playback.play(
          baseUrl: 'http://melora.test',
          assetId: 'asset-1',
        );
        await Future<void>.delayed(Duration.zero);
        await scheduler.elapse();
        await future;

        expect(listenerCalls, 1);
      },
    );

    test(
      'el segundo estancamiento seguido también avisa al listener',
      () async {
        int listenerCalls = 0;
        playback.setOnPlaybackFailed(() => listenerCalls++);
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        await scheduler.elapse(); // 1er estancamiento -> reintenta
        await scheduler.elapse(); // 2do estancamiento seguido -> avisa

        expect(listenerCalls, 1);
      },
    );

    test('un ticket que llega tarde, después de que otra pista ya empezó, '
        'no avisa de fallo sobre un tramo que ya no es el vigente', () async {
      int listenerCalls = 0;
      playback.setOnPlaybackFailed(() => listenerCalls++);
      // El ticket de la primera pista nunca responde por sí solo: se
      // resuelve a mano, después de que la segunda `play()` ya invalidó
      // esta generación (ver más abajo).
      final Completer<MediaTicketsResult> staleTicket =
          Completer<MediaTicketsResult>();
      tickets.respondWithFuture(staleTicket.future);

      final Future<void> firstPlay = playback.play(
        baseUrl: 'http://melora.test',
        assetId: 'asset-1',
      );

      // Antes de que el primer ticket responda, otra pista real empieza a
      // sonar -- misma situación que `PlaybackController.playTrack` crea al
      // cambiar de pista mientras un ticket sigue en vuelo.
      tickets.respondWith(url: 'http://stream.test/asset-2');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-2');

      // Ahora el ticket de la primera pista "llega" y resulta denegado --
      // pero ya no describe lo que suena.
      staleTicket.complete(
        const MediaTicketsSuccess(
          MediaTicketsResponse(
            tickets: <MediaTicketResponse>[],
            unavailableAssetIds: <String>[],
          ),
        ),
      );
      await firstPlay;

      expect(listenerCalls, 0);
      expect(failedCalls, 0);
      expect(playback.loadedAssetId, 'asset-2');
    });
  });

  group('fin de pista real (D-126: el motor lo señala, no la posición)', () {
    test(
      'propaga el final al callback registrado con setOnTrackEnded',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        int trackEndedCalls = 0;
        playback.setOnTrackEnded(() => trackEndedCalls++);

        // Sonó al menos el mínimo exigido (D-139): es un final legítimo.
        clock.advance(minimumRealPlaybackDuration);
        engine.completeTrack();

        expect(trackEndedCalls, 1);
      },
    );

    test(
      'el vigía no confunde el final con un estancamiento: no reintenta ni avisa',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
        playback.setOnTrackEnded(() {});

        // El motor señala el final antes de que corra ningún tick del
        // vigía -- la posición se queda congelada en 0, como documenta
        // `just_audio` (`playing` se queda en `true` tras el final). Sonó lo
        // suficiente según el reloj (D-139), así que es un final legítimo,
        // no el guard de reproducción nula.
        clock.advance(minimumRealPlaybackDuration);
        engine.completeTrack();

        // Si el vigía programado para este tramo todavía corriera, vería
        // la posición congelada y la trataría como un estancamiento.
        await scheduler.elapse();

        expect(failedCalls, 0);
        expect(tickets.requestedAssetIds, <String>['asset-1']);
      },
    );

    test('una señal de final sin ninguna pista cargada no lanza', () {
      expect(() => engine.completeTrack(), returnsNormally);
    });

    test(
      'una señal de final después de liberar no reactiva el callback',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
        int trackEndedCalls = 0;
        playback.setOnTrackEnded(() => trackEndedCalls++);

        await playback.dispose();
        engine.completeTrack();

        expect(trackEndedCalls, 0);
      },
    );
  });

  group('guard de reproducción nula (D-139: un fichero corrupto que "termina" '
      'sin sonar no debe encadenar)', () {
    test('un final que llega antes del mínimo de reproducción se trata como '
        'fallo, no como fin legítimo', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      int trackEndedCalls = 0;
      playback.setOnTrackEnded(() => trackEndedCalls++);

      // El reloj no avanza nada: el motor señala `completed` en el mismo
      // instante en que se emitió `play()` -- el fichero corrupto que
      // carga sin protestar y no suena de verdad.
      engine.completeTrack();

      expect(trackEndedCalls, 0);
      expect(failedCalls, 1);
    });

    test('un final que llega justo por debajo del mínimo también se trata como '
        'fallo', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      clock.advance(
        minimumRealPlaybackDuration - const Duration(milliseconds: 1),
      );
      engine.completeTrack();

      expect(failedCalls, 1);
    });

    test('un final que llega justo al mínimo (o por encima) se trata como '
        'legítimo y sigue encadenando', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      int trackEndedCalls = 0;
      playback.setOnTrackEnded(() => trackEndedCalls++);

      clock.advance(minimumRealPlaybackDuration);
      engine.completeTrack();

      expect(trackEndedCalls, 1);
      expect(failedCalls, 0);
    });

    test('avisa también al listener registrado con setOnPlaybackFailed, igual '
        'que el resto de fallos del motor', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      int listenerCalls = 0;
      playback.setOnPlaybackFailed(() => listenerCalls++);

      engine.completeTrack();

      expect(listenerCalls, 1);
    });

    test('cada reintento del vigía arma su propio margen: un final legítimo '
        'tras un reintento no muere por el tiempo ya transcurrido en el '
        'intento anterior', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // Deja pasar mucho tiempo de reloj (ya sonando el primer intento)
      // y provoca un estancamiento, que dispara un reintento -- el
      // reintento vuelve a emitir `play()` y debe rearmar su propio
      // margen desde ahí, no heredar el tiempo ya acumulado.
      clock.advance(const Duration(minutes: 1));
      await scheduler.elapse(); // estancado en 0 -> reintenta

      int trackEndedCalls = 0;
      playback.setOnTrackEnded(() => trackEndedCalls++);

      clock.advance(minimumRealPlaybackDuration);
      engine.completeTrack();

      expect(trackEndedCalls, 1);
      expect(failedCalls, 0);
    });
  });

  group('carrera entre stop() y una carga en vuelo (M18 bugfix 3: el audio '
      'resucita sin que nadie pueda callarlo)', () {
    test('stop() a mitad de load+seek+play deja el motor en pausa, no '
        'sonando, aunque la secuencia termine después', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      engine.loadGate = Completer<void>();

      final Future<void> playFuture = playback.play(
        baseUrl: 'http://melora.test',
        assetId: 'asset-1',
      );

      // Deja que el ticket se resuelva y `_loadAndPlay` entre en
      // `load+seek+play` -- se queda esperando en la puerta de `load()`,
      // dentro de la secuencia, igual que "siguiente" puede llegar
      // mientras la carga de la pista anterior sigue en vuelo.
      await Future<void>.delayed(Duration.zero);
      expect(engine.calls, isEmpty);

      // "Siguiente": calla el motor mientras la carga de A sigue en
      // vuelo. En producción esto lo dispara `playTrack` llamando a
      // `RealAudioPlayback.stop()`.
      await playback.stop();
      expect(engine.calls, <String>['pause']);
      expect(playback.hasLoadedTrack, isFalse);

      // La cadena de A, ya en vuelo, sigue y termina la secuencia.
      engine.loadGate!.complete();
      await playFuture;

      // Con la comprobación de generación entre pasos (M18 revisión 2), la
      // secuencia de A ni siquiera llega a `seek`/`play`: se corta justo
      // después de `load`, al ver que la generación ya no coincide. La
      // guardia posterior al `Future.any` vuelve a pausar porque nadie tomó
      // el relevo (`stop()` sin un `play()` detrás, `hasLoadedTrack` en
      // falso) -- mismo resultado final que antes (motor en pausa, no
      // sonando A), pero sin el golpe corto de `play` que el arreglo
      // anterior sí dejaba pasar.
      expect(engine.calls, <String>[
        'pause',
        'load:http://stream.test/asset-1',
        'pause',
      ]);
      expect(playback.hasLoadedTrack, isFalse);
    });

    test('dos secuencias load+seek+play solapadas: la obsoleta de A no calla '
        'a la de B que tomó el relevo, aunque A termine después', () async {
      // Reproduce el caso del encargo: el ticket de A ya resolvió y su
      // secuencia está en vuelo (bloqueada en `load()`) cuando llega
      // "siguiente" -- `stop()` seguido de `play(B)` -- y la cadena
      // obsoleta de A no termina hasta después de que B ya arrancó.
      final Completer<void> gateA = Completer<void>();
      engine.loadGate = gateA;
      tickets.respondWith(url: 'http://stream.test/asset-1');

      final Future<void> playA = playback.play(
        baseUrl: 'http://melora.test',
        assetId: 'asset-1',
      );

      // Deja que el ticket de A se resuelva y la secuencia entre en
      // `load()`, donde se queda esperando en su propia puerta.
      await Future<void>.delayed(Duration.zero);
      expect(engine.calls, isEmpty);

      // "Siguiente": calla el motor y arranca B mientras A sigue en vuelo.
      await playback.stop();
      expect(engine.calls, <String>['pause']);

      final Completer<void> gateB = Completer<void>();
      engine.loadGate = gateB;
      tickets.respondWith(url: 'http://stream.test/asset-2');

      final Future<void> playB = playback.play(
        baseUrl: 'http://melora.test',
        assetId: 'asset-2',
      );
      await Future<void>.delayed(Duration.zero);

      // B termina su secuencia completa primero.
      gateB.complete();
      await playB;
      expect(engine.calls, <String>[
        'pause',
        'load:http://stream.test/asset-2',
        'seek:0',
        'play',
      ]);

      // Solo después termina la de A, ya obsoleta.
      gateA.complete();
      await playA;

      // La comprobación entre pasos corta a A justo después de `load`:
      // nunca llega a `seek` ni a `play`. Y la guardia posterior al
      // `Future.any` no pausa, porque alguien (B) ya tomó el relevo
      // (`hasLoadedTrack` cierto) -- sin el arreglo, ese `pause()`
      // incondicional habría dejado a B sonando en silencio.
      expect(engine.calls, <String>[
        'pause',
        'load:http://stream.test/asset-2',
        'seek:0',
        'play',
        'load:http://stream.test/asset-1',
      ]);
      expect(playback.hasLoadedTrack, isTrue);
      expect(playback.loadedAssetId, 'asset-2');
    });
  });

  group('hasProgressedSignificantly (hallazgo alto de la revisión de M18: '
      'progreso de posición, no reloj de pared; umbral endurecido por el '
      'hallazgo medio de la auditoría de seguridad: tiene que alcanzar '
      '`significantPlaybackProgress`, no cualquier avance de un tick a '
      'otro)', () {
    test(
      'falso recién arrancado, antes de que corra ningún tick del vigía',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        expect(playback.hasProgressedSignificantly, isFalse);
      },
    );

    test('sigue en falso en el instante del segundo estancamiento seguido '
        '(cuando el vigía por fin avisa de fallo), aunque el reloj de pared '
        'ya marque `hasPlayedLongEnough` en verdadero', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      // 1er estancamiento: reintenta, y el reintento re-emite `play()`,
      // rearmando `_playbackStartedAt` (cada intento merece su propio
      // margen, ver [_emitPlay]).
      await scheduler.elapse();

      // El vigía tarda al menos `audioWatchdogInterval` en volver a
      // tictear -- de sobra para rebasar `minimumRealPlaybackDuration`
      // (1s contra 5s): es justo la ventana que el hallazgo alto describe,
      // en la que el reloj de pared ya diría que "sonó lo suficiente"
      // aunque la posición del motor nunca avanzó de cero.
      clock.advance(audioWatchdogInterval);
      await scheduler.elapse(); // 2do estancamiento seguido -> avisa

      expect(playback.hasPlayedLongEnough, isTrue);
      expect(playback.hasProgressedSignificantly, isFalse);
    });

    test(
      'sigue en falso cuando el avance no alcanza el umbral, aunque el '
      'vigía vea que la posición sí se movió (hallazgo medio de la '
      'auditoría de seguridad: un avance de un tick a otro ya no basta)',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        engine.position = const Duration(seconds: 5);
        await scheduler.elapse(); // avanzó, pero muy por debajo del umbral

        expect(playback.hasProgressedSignificantly, isFalse);
      },
    );

    test('pasa a verdadero en el primer tick del vigía en el que la posición '
        'alcanza el umbral de `significantPlaybackProgress`', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

      engine.position = significantPlaybackProgress;
      await scheduler.elapse(); // avanzó -> no está estancado

      expect(playback.hasProgressedSignificantly, isTrue);
    });

    test('vuelve a falso en el siguiente play(), aunque el intento anterior '
        'sí hubiera progresado lo bastante', () async {
      tickets.respondWith(url: 'http://stream.test/asset-1');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');
      engine.position = significantPlaybackProgress;
      await scheduler.elapse();
      expect(playback.hasProgressedSignificantly, isTrue);

      engine.position = Duration.zero;
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-2');

      expect(playback.hasProgressedSignificantly, isFalse);
    });

    test(
      'sigue en verdadero en el instante de un fallo que llega después de '
      'haber progresado lo bastante: progresó por encima del umbral, se '
      'estancó, el vigía reintentó por su cuenta, y volvió a estancarse',
      () async {
        tickets.respondWith(url: 'http://stream.test/asset-1');
        await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-1');

        // La posición avanzó por encima del umbral: deja huella en
        // `hasProgressedSignificantly` aunque todo lo que pase después sea
        // un estancamiento.
        engine.position = significantPlaybackProgress;
        await scheduler.elapse();
        expect(playback.hasProgressedSignificantly, isTrue);

        // Primer estancamiento (la posición no avanzó desde el tick
        // anterior): el vigía reintenta por su cuenta (recarga + seek a la
        // posición guardada), sin que esta clase lo cuente como un fallo
        // todavía -- es el propio mecanismo de recuperación, no el tope de
        // `PlaybackController`.
        await scheduler.elapse();
        expect(failedCalls, 0);

        // Segundo estancamiento seguido, tras el reintento: ahora sí es un
        // fallo real. Lo que prueba esta pieza es que `hasProgressedSignificantly`
        // sigue en verdadero en ese instante -- sonó antes, aunque el
        // intento final no sonara nada -- porque solo se repone en el
        // `play()` público (ver su docstring), nunca dentro de un reintento
        // interno de la misma generación.
        await scheduler.elapse();
        expect(failedCalls, 1);
        expect(playback.hasProgressedSignificantly, isTrue);
      },
    );
  });

  group('position durante la carga (defecto del emulador: la posición de la '
      'pista anterior se colaba en la nueva)', () {
    test('con la carga en vuelo devuelve la posición propia, no la del motor, '
        'y al terminar devuelve la del motor', () async {
      tickets.respondWith(url: 'http://stream.test/a');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-a');
      engine.position = const Duration(seconds: 72);
      expect(playback.position, const Duration(seconds: 72));

      final Completer<MediaTicketsResult> pendingTicket =
          Completer<MediaTicketsResult>();
      tickets.respondWithFuture(pendingTicket.future);
      final Future<void> secondPlay = playback.play(
        baseUrl: 'http://melora.test',
        assetId: 'asset-b',
      );
      await pumpEventQueue();

      // El motor sigue con la fuente de A; B aún no ha cargado nada.
      expect(playback.position, Duration.zero);

      pendingTicket.complete(
        const MediaTicketsSuccess(
          MediaTicketsResponse(
            tickets: <MediaTicketResponse>[
              MediaTicketResponse(
                assetId: 'asset-b',
                profile: kDefaultAudioTicketProfile,
                ticket: 'ticket-asset-b',
                url: 'http://stream.test/b',
                expiresAt: '2030-01-01T00:00:00Z',
              ),
            ],
            unavailableAssetIds: <String>[],
          ),
        ),
      );
      await secondPlay;

      engine.position = const Duration(seconds: 5);
      expect(playback.position, const Duration(seconds: 5));
    });

    test('en la recarga del vigía con el ticket retenido devuelve el punto de '
        'estancamiento, no cero ni lo que responda el motor', () async {
      tickets.respondWith(url: 'http://stream.test/a');
      await playback.play(baseUrl: 'http://melora.test', assetId: 'asset-a');
      engine.position = const Duration(seconds: 72);
      await scheduler.elapse(); // avanzó: el vigía guarda 72 s

      // El motor se queda en 72 s: el siguiente tick detecta el
      // estancamiento y lanza la recarga, cuyo ticket queda retenido.
      final Completer<MediaTicketsResult> pendingTicket =
          Completer<MediaTicketsResult>();
      tickets.respondWithFuture(pendingTicket.future);
      final Future<void> stalledTick = scheduler.elapse();
      await pumpEventQueue();
      expect(tickets.requestedAssetIds, <String>['asset-a', 'asset-a']);

      // Con la recarga en vuelo el motor responde otro valor (el de la
      // fuente que se está descartando): no debe colarse.
      engine.position = const Duration(seconds: 90);
      expect(playback.position, const Duration(seconds: 72));

      pendingTicket.complete(
        const MediaTicketsSuccess(
          MediaTicketsResponse(
            tickets: <MediaTicketResponse>[
              MediaTicketResponse(
                assetId: 'asset-a',
                profile: kDefaultAudioTicketProfile,
                ticket: 'ticket-asset-a',
                url: 'http://stream.test/a',
                expiresAt: '2030-01-01T00:00:00Z',
              ),
            ],
            unavailableAssetIds: <String>[],
          ),
        ),
      );
      await stalledTick;

      // Terminada la recarga vuelve a mandar el motor.
      expect(playback.position, const Duration(seconds: 90));
    });
  });
}
