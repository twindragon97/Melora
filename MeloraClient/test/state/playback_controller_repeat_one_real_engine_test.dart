/// Prueba de integración entre `PlaybackController` y `RealAudioPlayback`
/// (defecto confirmado, revisión de hoy, prioridad 2 del encargo): a
/// diferencia del resto de `playback_controller_test.dart`, que sustituye
/// `RealAudioPlayback` entero por `FakeRealAudioPlayback` (un doble que no
/// modela el guard de D-139 ni el vigía), esta prueba conecta el
/// `RealAudioPlayback` **real** a un `AudioEngine` falso -- porque el defecto
/// que corrige vive en la costura entre las dos clases: `resume()` no rearma
/// `_playbackStartedAt`, así que desde el segundo giro de repetir-una
/// cualquier final instantáneo del motor se colaba como legítimo, y nada
/// acotaba el bucle. Un doble de `RealAudioPlayback` no puede reproducir ese
/// defecto porque la pregunta "¿es legítimo este final?" nunca llega a
/// hacerse -- la decide el test directamente.
///
/// Condición de entrega del encargo: la mutación natural (volver a
/// `seek(Duration.zero)` + `resume()` en `PlaybackController._handleTrackEnded`)
/// debe hacer que esta prueba falle mostrando el bucle -- el estado se queda
/// en `playing` para siempre en vez de llegar a `error` -- sin colgar la
/// batería: la secuencia de abajo es una lista fija y acotada de señales del
/// motor, no un `while` sin tope.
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

/// Motor falso mínimo: registra `load`/`seek`/`play` en orden, y deja que el
/// test dispare un final de pista con [completeTrack] (D-126). Ni `pause` ni
/// `dispose` hacen falta aquí más allá de registrar la llamada -- esta
/// prueba nunca los ejercita a propósito.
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

  void Function()? _onTrackEnded;

  @override
  void setOnTrackEnded(void Function() onTrackEnded) {
    _onTrackEnded = onTrackEnded;
  }

  void completeTrack() {
    _onTrackEnded?.call();
  }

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

/// Reloj manual para el guard de D-139 ([minimumRealPlaybackDuration]).
class _ManualClock {
  DateTime _current = DateTime(2026);

  DateTime now() => _current;

  void advance(Duration duration) {
    _current = _current.add(duration);
  }
}

/// Planificador del vigía: guarda el callback y solo lo dispara cuando el
/// test llama a [elapse] -- una sola vez, para que la posición avanzada (por
/// encima del umbral) marque [RealAudioPlayback.hasProgressedSignificantly]
/// en verdadero (modela "la pista sonó lo bastante antes del primer giro").
/// El resto de la prueba no vuelve a llamarlo: cada `play()`/reinicio
/// reprograma su propio tick, que se queda sin disparar, sin que eso afecte
/// a nada que esta prueba mida.
class _ManualScheduler {
  void Function()? _pending;

  void schedule(Duration delay, void Function() onElapsed) {
    _pending = onElapsed;
  }

  void elapse() {
    final void Function()? callback = _pending;
    _pending = null;
    callback?.call();
  }
}

/// Mismo patrón que `_SessionWithServer` de `playback_controller_test.dart`:
/// una sesión con servidor conectado sin construir un `Dio` real.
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

const Track _realTrack = Track(
  id: 'track-repeat-one-real',
  title: 'Repeat One Real',
  artistId: 'artist-repeat-one',
  artistName: 'Artist Repeat One',
  albumId: 'album-repeat-one',
  albumName: 'Album Repeat One',
  duration: Duration(minutes: 3),
  artworkId: 'track-repeat-one-real',
  trackNumber: 1,
  isExplicit: false,
  variantKey: 'lossless',
  assetId: 'asset-repeat-one-real',
);

void main() {
  test('con RepeatMode.one, una pista que suena bien una vez y luego señala '
      'final instantáneo en cada giro se para en error en vez de girar '
      'indefinidamente (defecto confirmado: seek+resume no rearmaba el guard '
      'de D-139)', () async {
    final _FakeAudioEngine engine = _FakeAudioEngine();
    final _ManualClock clock = _ManualClock();
    final _ManualScheduler scheduler = _ManualScheduler();
    final RealAudioPlayback realPlayback = RealAudioPlayback(
      engine: engine,
      ticketsRepository: _FakeTicketsRepository(),
      onPlaybackFailed: () {},
      scheduler: scheduler.schedule,
      clock: clock.now,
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

    controller.playTrack(_realTrack.id, track: _realTrack);
    controller.startRealAudioIfAvailable(_realTrack);
    await pumpEventQueue();

    expect(engine.calls, <String>[
      'load:http://stream.test/asset-repeat-one-real',
      'seek:0',
      'play',
    ]);

    // La pista progresa de verdad, por encima del umbral de
    // `significantPlaybackProgress` (hallazgo medio de la auditoría de
    // seguridad: un avance por debajo del umbral ya no basta): marca
    // `hasProgressedSignificantly` en verdadero, la señal que "sonó lo
    // bastante una vez" deja tras de sí y que el reinicio de más abajo no
    // toca (solo la repone el próximo `play()` público).
    engine.position = significantPlaybackProgress;
    scheduler.elapse();

    // Y también sonó el mínimo de reloj exigido (D-139): el final que
    // viene a continuación es legítimo, no un fallo.
    clock.advance(minimumRealPlaybackDuration);
    engine.completeTrack();
    await pumpEventQueue();

    expect(state().playbackState, PlaybackState.playing);
    expect(state().currentTrackId, _realTrack.id);

    // Giro 1: el motor señala el final en el mismo instante del reinicio
    // (ticket caducado, fichero borrado...) -- sin avanzar el reloj. Con
    // el guard rearmado, esto es un fallo, pero `hasProgressedSignificantly`
    // sigue en verdadero (el reinicio no lo repone, ver el docstring de
    // `restartLoadedTrack`): sí sonó lo bastante antes, así que este primer fallo no
    // gasta el tope -- repone el contador y reintenta. El reintento pasa
    // por el `play()` **público**, que ahora sí repone la señal a falso.
    engine.completeTrack();
    await pumpEventQueue();

    expect(state().playbackState, PlaybackState.playing);
    expect(state().currentTrackId, _realTrack.id);

    // Giros 2, 3 y 4: ahora sí cuentan contra el tope
    // (`maxConsecutiveRealPlaybackFailures`, 3) -- la señal ya está en
    // falso desde el reintento del giro 1.
    engine.completeTrack(); // 1/3
    await pumpEventQueue();
    expect(state().playbackState, PlaybackState.playing);

    engine.completeTrack(); // 2/3
    await pumpEventQueue();
    expect(state().playbackState, PlaybackState.playing);

    engine.completeTrack(); // 3/3: tope alcanzado, para en error
    await pumpEventQueue();

    expect(state().playbackState, PlaybackState.error);
    expect(state().currentTrackId, _realTrack.id);

    // Cinco giros en total (uno legítimo + cuatro señales instantáneas)
    // para llegar a `error`: el número exacto es lo que distingue "acotado"
    // de "acotado por casualidad" -- sin el primer giro gratis, habrían
    // bastado tres; con él, hacen falta cuatro. Con la mutación a
    // `seek`+`resume`, ninguna de las cuatro señales instantáneas se
    // clasifica como fallo (el reloj nunca se rearma y ya superó el
    // mínimo desde el primer `play()`), así que el estado se queda en
    // `playing` para siempre y esta aserción final es la que falla, sin
    // que la prueba necesite un bucle sin tope para mostrarlo.
    expect(
      engine.calls.where((String call) => call == 'play').length,
      5, // inicial + reinicio (giro legítimo) + 3 reintentos (giro 1, 2 y 3)
    );
  });
}
