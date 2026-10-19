/// Prueba de integración entre `PlaybackController` y `RealAudioPlayback`
/// (hallazgo medio de la auditoría de seguridad, prioridad 2 del encargo):
/// el caso realista que `hasAudiblyProgressed` (ahora
/// `RealAudioPlayback.hasProgressedSignificantly`) dejaba sin acotar -- una
/// pista que decodifica unos segundos y se congela **permanentemente**
/// (el fichero corrupto para el que existe D-139, no el raro).
///
/// Como en `playback_controller_repeat_one_real_engine_test.dart`, esta
/// prueba conecta el `RealAudioPlayback` **real** a un `AudioEngine` falso,
/// no el doble simplificado de `playback_controller_test.dart`: el defecto
/// vive en la costura entre el vigía de estancamiento (que lee la posición
/// del motor) y el contador de fallos consecutivos del controlador, y un
/// doble que solo deja fijar `hasProgressedSignificantly` a mano no puede
/// reproducir "avanzó unos segundos y luego se congeló" como una secuencia
/// de ticks reales.
///
/// Condición de entrega del encargo: la mutación natural (volver a fijar la
/// señal con cualquier avance, no solo al alcanzar `significantPlaybackProgress`)
/// debe mostrar el bucle -- la cadena de fallos nunca llega a `error` dentro
/// del número de ciclos que esta prueba ejecuta, porque cada fallo se lee
/// como "sonó lo bastante" y repone el contador indefinidamente.
///
/// Acotada a 3 ciclos fijos (el tope, `maxConsecutiveRealPlaybackFailures`),
/// cada uno con una lista fija de llamadas al `scheduler` -- no hay ningún
/// `while` sin tope, así que un fallo de esta prueba no puede colgar la
/// batería.
library;

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/data/api/media_tickets_repository.dart';
import 'package:melora_client/data/api/media_tickets_responses.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/playback/audio_engine.dart';
import 'package:melora_client/playback/real_audio_playback.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

/// Motor falso: registra `load`/`seek`/`play` en orden y deja que el test
/// fije [position] directamente, como lo haría un motor real cuya pista se
/// congeló en ese punto exacto -- sin disparar nunca `setOnTrackEnded` (esta
/// prueba es sobre el vigía de estancamiento, no sobre el final de pista).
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

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {}

  @override
  Future<void> load(String url) async {
    calls.add('load:$url');
  }

  @override
  Future<void> play() async {
    calls.add('play');
  }

  @override
  Future<void> pause() async {
    calls.add('pause');
  }

  @override
  Future<void> seek(Duration position) async {
    calls.add('seek:${position.inMilliseconds}');
  }

  @override
  Future<void> dispose() async {
    calls.add('dispose');
  }
}

/// Repositorio de tickets falso: siempre resuelve con la misma URL, sin
/// modelar red de verdad -- esta prueba no es sobre tickets.
class _FakeTicketsRepository implements MediaTicketsRepository {
  @override
  Future<MediaTicketsResult> requestAudioTicket({
    required String baseUrl,
    required String assetId,
    String profile = kDefaultAudioTicketProfile,
  }) async {
    return MediaTicketsSuccess(
      MediaTicketsResponse(
        tickets: <MediaTicketResponse>[
          MediaTicketResponse(
            assetId: assetId,
            profile: profile,
            ticket: 'ticket-$assetId',
            url: 'http://stream.test/$assetId',
            expiresAt: '2030-01-01T00:00:00Z',
          ),
        ],
        unavailableAssetIds: const <String>[],
      ),
    );
  }
}

/// Planificador manual: una sola ranura, que es lo único que hace falta
/// porque el test nunca dispara dos ticks a la vez -- mismo patrón que
/// `_ManualScheduler` de `playback_controller_repeat_one_real_engine_test.dart`,
/// pero `elapse()` devuelve el `Future` del callback para poder esperarlo
/// (los ticks de esta prueba sí hacen `await` dentro, al reintentar con
/// `_loadAndPlay`).
class _ManualScheduler {
  void Function()? _pending;

  void schedule(Duration delay, void Function() onElapsed) {
    _pending = onElapsed;
  }

  Future<void> elapse() async {
    final void Function()? callback = _pending;
    _pending = null;
    callback?.call();
    await pumpEventQueue();
  }
}

/// Mismo patrón que `_SessionWithServer` de `playback_controller_test.dart`.
class _SessionWithServer extends SessionController {
  @override
  SessionState build() {
    return const SessionState.initial().copyWith(
      server: const ServerInfo(
        serverName: 'Melora',
        url: 'http://melora.test',
        productId: 'melora',
        apiVersion: 'v1',
        minimumClientVersion: '1.0.0',
        authenticationRequired: true,
        serverVersion: '1.4.0',
        serverFeatures: <String>[],
      ),
    );
  }
}

const Track _corruptTrack = Track(
  id: 'track-corrupt-freeze',
  title: 'Corrupt Freeze',
  artistId: 'artist-corrupt',
  artistName: 'Artist Corrupt',
  albumId: 'album-corrupt',
  albumName: 'Album Corrupt',
  duration: Duration(minutes: 3),
  artworkId: 'track-corrupt-freeze',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-corrupt-freeze',
);

void main() {
  test('una pista que avanza unos segundos y luego se congela permanentemente '
      'cuenta contra el tope en cada ciclo del vigía y se para en error, en '
      'vez de sostener el giro indefinidamente (hallazgo medio de la '
      'auditoría de seguridad: un avance por debajo de `significantPlaybackProgress` '
      'no basta para contar como "sonó lo bastante")', () async {
    final _FakeAudioEngine engine = _FakeAudioEngine();
    final _ManualScheduler scheduler = _ManualScheduler();
    final RealAudioPlayback realPlayback = RealAudioPlayback(
      engine: engine,
      ticketsRepository: _FakeTicketsRepository(),
      onPlaybackFailed: () {},
      scheduler: scheduler.schedule,
      clock: DateTime.now,
    );
    final ProviderContainer container = ProviderContainer(
      overrides: [
        realAudioPlaybackProvider.overrideWithValue(realPlayback),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
      ],
    );
    addTearDown(container.dispose);
    addTearDown(realPlayback.dispose);

    final PlaybackController controller = container.read(
      playbackControllerProvider.notifier,
    );
    PlaybackSessionState state() => container.read(playbackControllerProvider);

    controller.cycleRepeat(); // off -> all
    controller.cycleRepeat(); // all -> one
    expect(state().repeat, RepeatMode.one);

    controller.playTrack(_corruptTrack.id, track: _corruptTrack);
    controller.startRealAudioIfAvailable(_corruptTrack);
    await pumpEventQueue();

    expect(engine.calls, <String>[
      'load:http://stream.test/asset-corrupt-freeze',
      'seek:0',
      'play',
    ]);

    // Tres ciclos completos: el tope (`maxConsecutiveRealPlaybackFailures`,
    // 3) exige exactamente tres fallos consecutivos del motor para pasar
    // a `error`. Cada ciclo repite el mismo patrón que mide esta prueba:
    // la posición avanza unos segundos (lejos de los 30 s de
    // `significantPlaybackProgress`) y después se congela para siempre,
    // así que el vigía reintenta una vez y, al ver que sigue igual,
    // avisa de un fallo real -- que esta vez (a diferencia del hallazgo
    // "parada falsa" que `hasProgressedSignificantly` sí sigue cubriendo)
    // cuenta contra el tope, porque nunca llegó a sonar lo bastante.
    for (int cycle = 0; cycle < 3; cycle++) {
      // Cada ciclo arranca con un giro fresco (el primero es el `play()`
      // inicial; a partir del segundo, el reintento de
      // `_retryCurrentTrack`), que ya deja `_lastKnownPosition` interno en
      // cero. Tick 1: avanza unos segundos -- muy lejos del umbral de
      // 30 s -- no está estancado todavía.
      engine.position = const Duration(seconds: 3);
      await scheduler.elapse();

      // Congelado: el siguiente tick ve la misma posición -> primer
      // estancamiento, el vigía reintenta por su cuenta (recarga + seek),
      // sin avisar de fallo todavía.
      await scheduler.elapse();

      // Sigue congelado tras el reintento -> segundo estancamiento
      // seguido: fallo real. Como nunca alcanzó `significantPlaybackProgress`
      // (3 s < 30 s), `hasProgressedSignificantly` está en falso en este
      // instante, así que el controlador SÍ gasta presupuesto del tope.
      await scheduler.elapse();

      final bool isLastCycle = cycle == 2;
      expect(
        state().playbackState,
        isLastCycle ? PlaybackState.error : PlaybackState.playing,
        reason: 'ciclo ${cycle + 1} de 3',
      );
      if (!isLastCycle) {
        expect(state().currentTrackId, _corruptTrack.id);
      }
    }

    // El número exacto de giros es lo que distingue "acotado" de "acotado
    // por casualidad": un `play()` inicial más un reintento por ciclo (el
    // reintento interno del vigía) más un `play()` fresco de
    // `_retryCurrentTrack` tras cada uno de los dos primeros fallos. Con
    // la mutación a "cualquier avance cuenta", cada fallo repondría el
    // contador a cero (la posición sí avanzó de 0 a 3 s en el primer tick
    // de cada ciclo) y el estado nunca llegaría a `error` dentro de estos
    // tres ciclos -- la aserción de más arriba, en el último ciclo, es la
    // que lo muestra.
    expect(
      engine.calls.where((String call) => call == 'play').length,
      6, // 2 "play" por ciclo (el fresco + el reintento del vigía) × 3
    );
  });
}
