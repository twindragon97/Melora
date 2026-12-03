// Pruebas de `PlaybackController` (bloque B3b): `requestPlay` (D-09),
// avance de posición con planificador manual, `RepeatMode`, shuffle,
// volumen/mute y que cambiar de pista no reinicia la cola.

import 'dart:async';

import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:melora_client/domain/session.dart';
import 'package:melora_client/domain/track.dart';
import 'package:melora_client/state/playback_controller.dart';
import 'package:melora_client/state/queue_controller.dart';
import 'package:melora_client/state/real_audio_playback_provider.dart';
import 'package:melora_client/state/session_controller.dart';

import '../support/fake_real_audio_playback.dart';

/// Planificador manual: en vez de un `Timer` real, guarda el callback y
/// deja que el test decida cuándo "pasa" cada segundo simulado.
class _ManualScheduler {
  void Function()? _pending;

  void schedule(Duration delay, void Function() onElapsed) {
    _pending = onElapsed;
  }

  /// Dispara el callback pendiente, si lo hay (simula que pasó un tick).
  void elapse() {
    final void Function()? callback = _pending;
    _pending = null;
    callback?.call();
  }
}

/// Una sesión con servidor conectado, mismo patrón que
/// `needs_pick_controller_test.dart` -- el reintento tras un fallo
/// (`togglePlayPause` en `PlaybackState.error`) necesita `baseUrl`, y
/// sustituir `SessionController` entero evita construir el de verdad (que
/// monta un `Dio` y un interceptor reales, innecesario aquí).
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

void main() {
  late ProviderContainer container;
  late _ManualScheduler scheduler;
  late FakeRealAudioPlayback fakeRealAudio;

  setUp(() {
    scheduler = _ManualScheduler();
    fakeRealAudio = FakeRealAudioPlayback();
    container = ProviderContainer(
      overrides: [
        playbackSchedulerProvider.overrideWithValue(scheduler.schedule),
        realAudioPlaybackProvider.overrideWithValue(fakeRealAudio),
        sessionControllerProvider.overrideWith(_SessionWithServer.new),
      ],
    );
    addTearDown(container.dispose);
  });

  PlaybackController controller() =>
      container.read(playbackControllerProvider.notifier);

  PlaybackSessionState state() => container.read(playbackControllerProvider);

  QueueController queue() => container.read(queueControllerProvider.notifier);

  /// Dispara exactamente [seconds] ticks del planificador manual.
  void elapseSeconds(int seconds) {
    for (int i = 0; i < seconds; i++) {
      scheduler.elapse();
    }
  }

  group('requestPlay (D-09)', () {
    test('available reproduce directamente', () {
      final PlayRequestOutcome outcome = controller().requestPlay(
        'track-back-in-black',
        Availability.available,
      );

      expect(outcome, PlayRequestOutcome.playing);
      expect(state().currentTrackId, 'track-back-in-black');
      expect(state().playbackState, PlaybackState.playing);
    });

    test('available con una Track explícita la guarda en el estado, sin '
        'buscarla en el catálogo simulado', () {
      const Track serverTrack = Track(
        id: 'server-track-not-in-mock-catalog',
        title: 'Server Only Song',
        artistId: 'artist-x',
        artistName: 'Artist X',
        albumId: 'album-x',
        albumName: 'Album X',
        duration: Duration(minutes: 3),
        artworkId: 'server-track-not-in-mock-catalog',
        trackNumber: 1,
        isExplicit: false,
        variantKey: 'lossless',
      );

      final PlayRequestOutcome outcome = controller().requestPlay(
        serverTrack.id,
        Availability.available,
        track: serverTrack,
      );

      expect(outcome, PlayRequestOutcome.playing);
      expect(state().track, serverTrack);
      expect(state().duration, const Duration(minutes: 3));
    });

    test('notAvailable no reproduce y pide confirmar descarga', () {
      final PlayRequestOutcome outcome = controller().requestPlay(
        'track-thunder',
        Availability.notAvailable,
      );

      expect(outcome, PlayRequestOutcome.confirmDownload);
      expect(state().currentTrackId, isNull);
      expect(state().playbackState, PlaybackState.idle);
    });

    test('ya descargándose para este usuario: no crea nada nuevo', () {
      final PlayRequestOutcome outcome = controller().requestPlay(
        'track-welcome',
        Availability.downloading,
      );

      expect(outcome, PlayRequestOutcome.showDownloadProgress);
      expect(state().currentTrackId, isNull);
      expect(state().playbackState, PlaybackState.idle);
    });
  });

  group('avance de posición', () {
    test('avanza 1 segundo por cada tick del planificador manual', () {
      controller().playTrack('track-back-in-black');
      expect(state().position, Duration.zero);

      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));

      scheduler.elapse();
      expect(state().position, const Duration(seconds: 2));
    });

    test('en pausa no avanza aunque se dispare el planificador', () {
      controller().playTrack('track-back-in-black');
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));

      controller().togglePlayPause();
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));
    });
  });

  group('RepeatMode', () {
    test('RepeatMode.one repite la misma pista al llegar al final', () {
      controller().cycleRepeat(); // off -> all
      controller().cycleRepeat(); // all -> one
      expect(state().repeat, RepeatMode.one);

      controller().playTrack('track-all-dead-all-dead');
      final Duration duration = state().duration;
      expect(duration, greaterThan(Duration.zero));

      elapseSeconds(duration.inSeconds);

      expect(state().currentTrackId, 'track-all-dead-all-dead');
      expect(state().playbackState, PlaybackState.playing);
      expect(state().position, Duration.zero);
      // Pista mock de M0: no hay motor al que pedirle nada.
      expect(
        fakeRealAudio.calls.where(
          (call) => call.startsWith('seek') || call == 'resume',
        ),
        isEmpty,
      );
    });

    test('RepeatMode.off para al llegar al final de la cola', () {
      queue().setQueue(<String>['track-all-dead-all-dead']);
      controller().playTrack('track-all-dead-all-dead');
      expect(state().repeat, RepeatMode.off);
      final Duration duration = state().duration;

      elapseSeconds(duration.inSeconds);

      expect(state().playbackState, PlaybackState.idle);
      expect(state().currentTrackId, isNull);
    });
  });

  group('shuffle, volumen y mute', () {
    test('toggleShuffle alterna el interruptor', () {
      expect(state().shuffle, isFalse);
      controller().toggleShuffle();
      expect(state().shuffle, isTrue);
      controller().toggleShuffle();
      expect(state().shuffle, isFalse);
    });

    test('setVolume se acota entre 0.0 y 1.0', () {
      controller().setVolume(0.4);
      expect(state().volume, 0.4);

      controller().setVolume(5.0);
      expect(state().volume, 1.0);

      controller().setVolume(-2.0);
      expect(state().volume, 0.0);
    });

    test('toggleMute alterna el interruptor', () {
      expect(state().muted, isFalse);
      controller().toggleMute();
      expect(state().muted, isTrue);
      controller().toggleMute();
      expect(state().muted, isFalse);
    });
  });

  test('cambiar de pista con playTrack no reinicia la cola', () {
    queue().setQueue(
      <String>['track-back-in-black', 'track-thunder', 'track-welcome'],
      startIndex: 1,
      fromLabel: 'Album · Back in Black',
    );
    final QueueState before = container.read(queueControllerProvider);

    controller().playTrack('track-all-dead-all-dead');

    final QueueState after = container.read(queueControllerProvider);
    expect(after.trackIds, before.trackIds);
    expect(after.currentIndex, before.currentIndex);
    expect(after.playingFromLabel, before.playingFromLabel);
    expect(state().currentTrackId, 'track-all-dead-all-dead');
  });

  group('Track en PlaybackSessionState', () {
    const Track serverTrack = Track(
      id: 'server-track-not-in-mock-catalog',
      title: 'Server Only Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-not-in-mock-catalog',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
    );

    test('playTrack con una Track que no está en el catálogo simulado la '
        'guarda igual, y la duración sale de ella, no de cero', () {
      controller().playTrack(serverTrack.id, track: serverTrack);

      expect(state().track, serverTrack);
      expect(state().duration, const Duration(minutes: 3));
    });

    test(
      'playTrack sin Track deja el estado sin ella, pero la duración se '
      'sigue resolviendo del catálogo simulado (compatibilidad hacia atrás)',
      () {
        controller().playTrack('track-back-in-black');

        expect(state().track, isNull);
        expect(state().currentTrackId, 'track-back-in-black');
        expect(state().duration, greaterThan(Duration.zero));
      },
    );

    test('stop() limpia la Track guardada', () {
      controller().playTrack(serverTrack.id, track: serverTrack);
      expect(state().track, serverTrack);

      controller().stop();

      expect(state().track, isNull);
    });
  });

  test('una pista fuera del catálogo no programa ticks', () {
    // Duración cero: el primer tick ya cumpliría `position >= duration`, y
    // con `RepeatMode.one` eso era un bucle infinito a 1 Hz.
    controller()
      ..cycleRepeat()
      ..cycleRepeat();
    expect(state().repeat, RepeatMode.one);
    controller().playTrack('track-que-no-existe');

    expect(state().duration, Duration.zero);

    scheduler.elapse();
    scheduler.elapse();

    expect(state().position, Duration.zero);
    expect(state().currentTrackId, 'track-que-no-existe');
  });

  // D-122: `isPlayingTrackId` es la fuente local de la mitad del indicador
  // "esto está sonando" que antes salía de `TrackListItem.playbackState`
  // (la foto que manda el servidor, y que en v1 nunca refleja Play en este
  // cliente).
  group('isPlayingTrackId (D-122)', () {
    test('true solo con la pista actual y el reproductor en marcha', () {
      controller().playTrack(
        'track-back-in-black',
      ); // playTrack ya deja playing

      expect(state().isPlayingTrackId('track-back-in-black'), isTrue);
    });

    test('false si es otra pista, aunque el reproductor esté en marcha', () {
      controller().playTrack('track-back-in-black');

      expect(state().isPlayingTrackId('otra-pista'), isFalse);
    });

    test('false en pausa, aunque sea la pista actual', () {
      controller().playTrack('track-back-in-black'); // playing
      controller().togglePlayPause(); // paused

      expect(state().isPlayingTrackId('track-back-in-black'), isFalse);
    });

    test('false sin ninguna pista cargada', () {
      expect(state().isPlayingTrackId('track-back-in-black'), isFalse);
    });

    test('false con un trackId nulo', () {
      controller().playTrack('track-back-in-black');

      expect(state().isPlayingTrackId(null), isFalse);
    });
  });

  // M18 P2 (D-124): el controlador sigue siendo la única fuente que lee la
  // interfaz, pero el número sale del motor para una pista real y del reloj
  // simulado para un mock de M0 -- nunca de las dos fuentes a la vez.
  group('motor real vs. reloj simulado (M18 P2, D-124)', () {
    const Track realTrack = Track(
      id: 'server-track-real-asset',
      title: 'Real Asset Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-1',
    );

    test('pista real: la posición que publica el tick es la del motor, no la '
        'del reloj simulado, incluso si el motor nunca llegó a cargarla '
        '(botón grande de Play, que no pasa por el motor)', () {
      controller().playTrack(realTrack.id, track: realTrack);
      // A propósito: nunca se llama a `fakeRealAudio.loadTrack(...)`. Es el
      // camino real del botón grande de Play de un álbum/playlist
      // (`detail_scaffold.dart`), que nunca pasa por
      // `_playRealAudioIfAvailable`. `_isRealTrack` debe decidirse por
      // `state.track`, no por si el motor tiene algo cargado.
      expect(fakeRealAudio.hasLoadedTrack, isFalse);

      // Si el tick sumara el intervalo como el reloj simulado, la
      // posición pasaría a 1s. El motor dice otra cosa (42s): solo se
      // puede llegar a ese valor leyéndolo de él.
      fakeRealAudio.enginePosition = const Duration(seconds: 42);
      scheduler.elapse();

      expect(state().position, const Duration(seconds: 42));
    });

    test('pista mock: el reloj simulado sigue gobernando aunque el motor '
        'falso tenga otra posición', () {
      controller().playTrack('track-back-in-black');

      fakeRealAudio.enginePosition = const Duration(seconds: 99);
      scheduler.elapse();

      expect(state().position, const Duration(seconds: 1));
    });

    test('togglePlayPause con pista real pausa y reanuda el motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().togglePlayPause(); // playing -> paused
      expect(fakeRealAudio.calls, <String>['pause']);

      controller().togglePlayPause(); // paused -> playing
      expect(fakeRealAudio.calls, <String>['pause', 'resume']);
    });

    test('togglePlayPause con pista mock no toca el motor', () {
      controller().playTrack('track-back-in-black');

      controller().togglePlayPause();
      controller().togglePlayPause();

      expect(fakeRealAudio.calls, isEmpty);
    });

    test('pause() sobre pausado no cambia nada ni toca el motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      controller().pause();
      expect(state().playbackState, PlaybackState.paused);
      expect(fakeRealAudio.calls, <String>['pause']);

      controller().pause();

      expect(state().playbackState, PlaybackState.paused);
      expect(fakeRealAudio.calls, <String>['pause']);
    });

    test('play() sobre sonando no cambia nada ni toca el motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      final PlaybackSessionState before = state();

      controller().play();

      expect(state(), before);
      expect(state().playbackState, PlaybackState.playing);
      expect(fakeRealAudio.calls, isEmpty);
    });

    test('sin pista, play() y pause() no hacen nada', () {
      final PlaybackSessionState before = state();

      controller().play();
      controller().pause();

      expect(state(), before);
      expect(state().currentTrackId, isNull);
      expect(fakeRealAudio.calls, isEmpty);
    });

    test('play() desde pausado reanuda el motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      controller().pause();

      controller().play();

      expect(state().playbackState, PlaybackState.playing);
      expect(fakeRealAudio.calls, <String>['pause', 'resume']);
    });

    test('pause() desde sonando pausa el motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().pause();

      expect(state().playbackState, PlaybackState.paused);
      expect(fakeRealAudio.calls, <String>['pause']);
    });

    test('seek con pista real pide el salto al motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().seek(const Duration(seconds: 30));

      expect(fakeRealAudio.calls, <String>['seek:30000']);
      expect(state().position, const Duration(seconds: 30));
    });

    test('seek con pista real sigue recortando a la duración antes de pedirlo '
        'al motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().seek(const Duration(minutes: 10));

      expect(state().position, const Duration(minutes: 3));
      expect(fakeRealAudio.calls, <String>[
        'seek:${const Duration(minutes: 3).inMilliseconds}',
      ]);
    });

    test('seek con pista mock no toca el motor', () {
      controller().playTrack('track-back-in-black');

      controller().seek(const Duration(seconds: 10));

      expect(fakeRealAudio.calls, isEmpty);
      expect(state().position, const Duration(seconds: 10));
    });

    test('pista real: aunque la posición del motor alcance o supere la '
        'duración del catálogo, el tick no la da por terminada (D-126), '
        'incluso sin que el motor haya cargado nada', () {
      controller().playTrack(realTrack.id, track: realTrack);
      // A propósito: sin `loadTrack()`, igual que arriba.

      fakeRealAudio.enginePosition =
          realTrack.duration + const Duration(seconds: 5);
      scheduler.elapse();

      expect(state().playbackState, PlaybackState.playing);
      expect(state().position, realTrack.duration + const Duration(seconds: 5));
    });

    // Regresión M18 bugfix 2: el arreglo anterior cambió `_isRealTrack` de
    // "la pista es real" (`assetId != null`) a "el motor tiene algo
    // cargado" (`hasLoadedTrack`). Para una pista real cuyo motor nunca se
    // cargó -- el camino principal, el botón grande de Play de un álbum o
    // playlist en `detail_scaffold.dart`, que nunca llama a
    // `_playRealAudioIfAvailable` -- el tick caía en la rama del reloj
    // simulado de M0: sumaba el intervalo y, al llegar a `state.duration`,
    // terminaba la pista sola.
    test('pista real nunca cargada en el motor: el tick no inventa un reloj '
        'simulado (no suma el intervalo) ni termina la pista sola al llegar '
        'a la duración del catálogo', () {
      controller().playTrack(realTrack.id, track: realTrack);
      expect(fakeRealAudio.hasLoadedTrack, isFalse);

      elapseSeconds(realTrack.duration.inSeconds + 5);

      // El motor falso nunca movió `enginePosition` de `Duration.zero`: si
      // el controlador hubiera caído en el reloj simulado, la posición
      // habría avanzado segundo a segundo y, al pasar de la duración,
      // habría llamado a `_handleTrackEnded` y avanzado la cola.
      expect(state().position, Duration.zero);
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, realTrack.id);
    });
  });

  group('fin de pista real (D-126: lo señala el motor, no la posición)', () {
    const Track realTrack = Track(
      id: 'server-track-real-asset',
      title: 'Real Asset Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-1',
    );

    test('repeat off, sin siguiente en la cola: el final real deja la '
        'pista en pantalla, pausada, en vez de "Nothing is playing right '
        'now" (owner, medido en Android)', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      fakeRealAudio.completeTrack();

      expect(state().currentTrackId, realTrack.id);
      expect(state().track, realTrack);
      expect(state().playbackState, PlaybackState.paused);
      expect(state().position, Duration.zero);
      // El motor se calla con `pause`, no con `stop`: `stop` le haría
      // olvidar la pista (`loadedAssetId` a null), y entonces pulsar play
      // después no tendría a quién darle la orden.
      expect(fakeRealAudio.calls, contains('pause'));
      expect(fakeRealAudio.calls, isNot(contains('stop')));
      expect(fakeRealAudio.hasLoadedTrack, isTrue);
    });

    test('el final real calla el motor antes de rebobinar, no al revés: '
        '`seek` no puede bajar "playing" (solo lo reactiva), así que '
        'mandarlo antes del pause reengancharía el motor al principio '
        'de la pista justo antes de que el pause llegue a silenciarlo', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      fakeRealAudio.completeTrack();

      final int pauseIndex = fakeRealAudio.calls.indexOf('pause');
      final int seekIndex = fakeRealAudio.calls.indexOf('seek:0');
      expect(pauseIndex, isNonNegative);
      expect(seekIndex, isNonNegative);
      expect(pauseIndex, lessThan(seekIndex));
    });

    test('pulsar play sobre la pista terminada la reanuda desde el '
        'principio, no desde donde se quedó marcado el final', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.completeTrack();

      controller().togglePlayPause();

      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, realTrack.id);
      expect(fakeRealAudio.calls, contains('resume'));
    });

    test('next() explícito con la cola agotada no hace nada (owner, '
        '2026-10-13): sigue sonando la misma pista, nada se manda al motor '
        '-- antes esto paraba del todo y vaciaba el reproductor', () {
      queue().setQueue(<String>[realTrack.id]);
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();
      final PlaybackSessionState before = state();

      controller().next();

      expect(state(), before);
      expect(fakeRealAudio.calls, isEmpty);
    });

    test('RepeatMode.one: el final real repite la misma pista', () {
      controller().cycleRepeat(); // off -> all
      controller().cycleRepeat(); // all -> one
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      fakeRealAudio.completeTrack();

      expect(state().currentTrackId, realTrack.id);
      expect(state().playbackState, PlaybackState.playing);
      expect(state().position, Duration.zero);
      // Pista real: poner la posición a cero no basta, hay que pedirle al
      // motor que vuelva al principio y siga sonando, o si no la app dice
      // que suena y queda en silencio. `restartLoadedTrack`, no `seek` +
      // `resume` (defecto confirmado, revisión de hoy): la pareja no rearma
      // el reloj del guard de D-139 en el motor real, así que desde el
      // segundo giro cualquier final instantáneo se colaría como legítimo.
      expect(fakeRealAudio.calls, contains('restart'));
    });

    test(
      'un final real llegado tras pausar se ignora: no para ni avanza la cola',
      () {
        controller().playTrack(realTrack.id, track: realTrack);
        controller().togglePlayPause(); // playing -> paused

        fakeRealAudio.completeTrack();

        expect(state().currentTrackId, realTrack.id);
        expect(state().playbackState, PlaybackState.paused);
      },
    );

    test('un final real llegado tras cambiar de pista se ignora: no toca la '
        'pista nueva', () {
      controller().playTrack(realTrack.id, track: realTrack);
      controller().playTrack('track-back-in-black');

      fakeRealAudio.completeTrack();

      expect(state().currentTrackId, 'track-back-in-black');
      expect(state().playbackState, PlaybackState.playing);
    });

    test('una pista mock no reacciona a un final señalado por el motor', () {
      controller().playTrack('track-back-in-black');
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 1));

      fakeRealAudio.completeTrack();

      expect(state().currentTrackId, 'track-back-in-black');
      expect(state().playbackState, PlaybackState.playing);
      expect(state().position, const Duration(seconds: 1));
    });
  });

  // Defecto confirmado (M18 bugfix): pulsar "siguiente"/"anterior" con una
  // pista real sonando dejaba el audio viejo sonando para siempre -- ni
  // `stop()` ni `playTrack` llamaban nunca al motor, y `_isRealTrack`
  // preguntaba a `state.track` (que ya apuntaba a la pista nueva) en vez de
  // al motor, así que `togglePlayPause` tampoco podía ya callarlo.
  group('callar el motor al avanzar/retroceder la cola', () {
    const Track realTrack = Track(
      id: 'server-track-real-asset',
      title: 'Real Asset Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-1',
    );
    const Track realTrack2 = Track(
      id: 'server-track-real-asset-2',
      title: 'Real Asset Song 2',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset-2',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-2',
    );

    test('next() con pista real sonando calla el motor', () {
      queue().setQueue(<String>[realTrack.id, 'track-thunder'], startIndex: 0);
      controller().playTrack(realTrack.id, track: realTrack);
      // Simula que `detail_scaffold` ya pidió al motor que la cargara.
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().next();

      expect(fakeRealAudio.calls, contains('stop'));
      expect(fakeRealAudio.hasLoadedTrack, isFalse);
      expect(state().currentTrackId, 'track-thunder');
    });

    test('previous() con pista real sonando también calla el motor', () {
      queue().setQueue(<String>['track-thunder', realTrack.id], startIndex: 1);
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().previous();

      expect(fakeRealAudio.calls, contains('stop'));
      expect(fakeRealAudio.hasLoadedTrack, isFalse);
      expect(state().currentTrackId, 'track-thunder');
    });

    test('tras next(), togglePlayPause sigue llegando al motor si vuelve a '
        'sonar una pista real (el motor no se queda sordo para siempre)', () {
      queue().setQueue(<String>[realTrack.id, 'track-thunder'], startIndex: 0);
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().next(); // calla el motor (defecto confirmado)

      // El usuario vuelve a pulsar play sobre otra pista real:
      // `detail_scaffold` llamaría aquí a `realAudioPlaybackProvider.play`.
      controller().playTrack(realTrack2.id, track: realTrack2);
      fakeRealAudio.loadTrack(realTrack2.assetId!);

      controller().togglePlayPause(); // playing -> paused

      expect(fakeRealAudio.calls, contains('pause'));
    });

    test('las órdenes al motor preguntan a `hasLoadedTrack`, no a '
        '`state.track`: togglePlayPause alcanza al motor aunque el campo de '
        'conveniencia ya esté a null', () {
      // `_everTouchedRealAudio` queda en `true` desde esta llamada.
      controller().playTrack(realTrack.id, track: realTrack);
      // Pasa a una pista mock: `state.track` queda a null (el campo de
      // conveniencia), igual que tras `next()`/`previous()`.
      controller().playTrack('track-back-in-black');
      // El motor, por la razón que sea, sigue teniendo algo cargado --
      // exactamente la divergencia que antes dejaba a `togglePlayPause`
      // sordo porque preguntaba a `state.track` en vez de al motor.
      fakeRealAudio.loadTrack(realTrack.assetId!);

      controller().togglePlayPause();

      expect(fakeRealAudio.calls, contains('pause'));
    });

    test('next()/togglePlayPause/seek con solo pistas mock nunca piden nada al '
        'motor (nunca se tocó audio real en la sesión)', () {
      queue().setQueue(<String>[
        'track-back-in-black',
        'track-thunder',
      ], startIndex: 0);
      controller().playTrack('track-back-in-black');

      controller().next();
      controller().togglePlayPause();
      controller().togglePlayPause();
      controller().seek(const Duration(seconds: 5));
      controller().previous();

      expect(fakeRealAudio.calls, isEmpty);
    });
  });

  // Defecto medido por el owner (captura en Windows, 2026-10-13): pulsar el
  // Play grande, tocar siguiente/anterior, tocar en la cola o el historial
  // de escritorio cambiaban de pista sin pedir nunca audio real -- el panel
  // se actualizaba, el botón pasaba a pausa, pero el reloj se quedaba en
  // 0:00. Este bloque cubre el mecanismo y `next()`/`previous()`: la cola
  // ahora puede guardar la `Track` de cada id (`setQueue`/`playNext`/
  // `addToQueue`, parámetro opcional) para que `_advanceQueue`/
  // `_retreatQueue` sepan qué `assetId` pedir sin preguntarle a ningún
  // catálogo (que hoy no sabe resolver una pista del servidor por id).
  group('next()/previous() arrancan audio real si la cola conoce el '
      'assetId (D-125 ampliada, 2026-10-13)', () {
    const Track realTrack = Track(
      id: 'server-track-real-asset',
      title: 'Real Asset Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-1',
    );
    const Track realTrack2 = Track(
      id: 'server-track-real-asset-2',
      title: 'Real Asset Song 2',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset-2',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-2',
    );

    test('next() hacia una pista real cuyo assetId dio setQueue pide la '
        'carga al motor de ese asset', () {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 0,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      controller().next();

      expect(fakeRealAudio.calls, contains('play:${realTrack2.assetId}'));
      expect(state().currentTrackId, realTrack2.id);
    });

    test('previous() hacia una pista real cuyo assetId dio setQueue pide la '
        'carga al motor de ese asset', () {
      queue().setQueue(
        <String>[realTrack2.id, realTrack.id],
        startIndex: 1,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      controller().previous();

      expect(fakeRealAudio.calls, contains('play:${realTrack2.assetId}'));
      expect(state().currentTrackId, realTrack2.id);
    });

    test('next() hacia una pista mock, sin assetId conocido por la cola, no '
        'pide nada al motor', () {
      queue().setQueue(
        <String>[realTrack.id, 'track-thunder'],
        startIndex: 0,
        tracksByTrackId: <String, Track>{realTrack.id: realTrack},
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      controller().next();

      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        isEmpty,
      );
      expect(state().currentTrackId, 'track-thunder');
    });

    test('el final natural de una pista con otra real detrás SÍ pide la '
        'carga al motor (D-125 revertida, owner 2026-10-13: que siga '
        'sonando la siguiente)', () {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 0,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      fakeRealAudio.completeTrack(); // el motor avisa del final natural

      expect(fakeRealAudio.calls, contains('play:${realTrack2.assetId}'));
      expect(state().currentTrackId, realTrack2.id);
      expect(state().playbackState, PlaybackState.playing);
    });

    test('next() sin pista siguiente no pide nada al motor aunque la cola '
        'conozca assetIds', () {
      queue().setQueue(
        <String>[realTrack.id],
        startIndex: 0,
        tracksByTrackId: <String, Track>{realTrack.id: realTrack},
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      controller().next();

      expect(fakeRealAudio.calls, isEmpty);
    });
  });

  // Owner, 2026-10-13: "siguiente"/"anterior" se siguen mostrando pero no
  // hacen nada si no hay pista en esa dirección -- cola vacía, última pista
  // (siguiente) o primera pista (anterior), salvo con `RepeatMode.all`, que
  // sigue dando la vuelta.
  group('siguiente/anterior sin pista en esa dirección no hacen nada', () {
    test('next() con la cola vacía no cambia el estado ni toca el motor', () {
      controller().playTrack('track-back-in-black');
      final PlaybackSessionState before = state();

      controller().next();

      expect(state(), before);
      expect(fakeRealAudio.calls, isEmpty);
    });

    test('previous() con la cola vacía no cambia el estado ni toca el '
        'motor', () {
      controller().playTrack('track-back-in-black');
      final PlaybackSessionState before = state();

      controller().previous();

      expect(state(), before);
      expect(fakeRealAudio.calls, isEmpty);
    });

    test('previous() en la primera pista de una cola, sin repetir-todo, no '
        'hace nada', () {
      queue().setQueue(<String>[
        'track-back-in-black',
        'track-thunder',
      ], startIndex: 0);
      controller().playTrack('track-back-in-black');
      final PlaybackSessionState before = state();

      controller().previous();

      expect(state(), before);
      expect(container.read(queueControllerProvider).currentIndex, 0);
    });

    test('next() en la última pista de una cola, sin repetir-todo, no hace '
        'nada', () {
      queue().setQueue(<String>[
        'track-back-in-black',
        'track-thunder',
      ], startIndex: 1);
      controller().playTrack('track-thunder');
      final PlaybackSessionState before = state();

      controller().next();

      expect(state(), before);
      expect(container.read(queueControllerProvider).currentIndex, 1);
    });

    test('next() en la última pista, con RepeatMode.all, da la vuelta a la '
        'primera', () {
      controller().cycleRepeat(); // off -> all
      queue().setQueue(<String>[
        'track-back-in-black',
        'track-thunder',
      ], startIndex: 1);
      controller().playTrack('track-thunder');

      controller().next();

      expect(state().currentTrackId, 'track-back-in-black');
      expect(container.read(queueControllerProvider).currentIndex, 0);
    });

    test('previous() en la primera pista, con RepeatMode.all, da la vuelta '
        'a la última', () {
      controller().cycleRepeat(); // off -> all
      queue().setQueue(<String>[
        'track-back-in-black',
        'track-thunder',
      ], startIndex: 0);
      controller().playTrack('track-back-in-black');

      controller().previous();

      expect(state().currentTrackId, 'track-thunder');
      expect(container.read(queueControllerProvider).currentIndex, 1);
    });
  });

  // Hallazgo medio confirmado (revisión de M18): un fallo del motor solo
  // mostraba un aviso -- `PlaybackController` nunca se enteraba, así que el
  // estado se quedaba en `playing` con el reloj clavado, y pulsar pausa o
  // play mandaba órdenes a un motor que ya no tenía nada que reanudar.
  group('fallo del motor: el estado deja de mentir', () {
    const Track realTrack = Track(
      id: 'server-track-real-asset',
      title: 'Real Asset Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-1',
    );

    // D-140: un fallo suelto se reintenta sobre la misma pista; `error` solo
    // se alcanza al agotar el tope (`maxConsecutiveRealPlaybackFailures`).
    // Estas pruebas hablan de las propiedades del estado `error`, así que
    // llegan a él por el camino real: los fallos que faltan hasta el tope.
    // Cada reintento rearma el motor (`play` en el doble), por eso el
    // siguiente `failPlayback` vuelve a tener a quién avisar.
    void failUntilCap() {
      for (int i = 0; i < maxConsecutiveRealPlaybackFailures; i++) {
        fakeRealAudio.failPlayback();
      }
    }

    test('un fallo con pista real sonando saca el estado de "playing" y '
        'calla el motor', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);

      failUntilCap();

      expect(state().playbackState, PlaybackState.error);
      expect(fakeRealAudio.calls, contains('stop'));
      expect(fakeRealAudio.hasLoadedTrack, isFalse);
    });

    test('tras el fallo, el reloj no sigue avanzando aunque el '
        'planificador dispare más ticks', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.enginePosition = const Duration(seconds: 10);
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 10));

      // Los dos primeros fallos se reintentan (y la posición vuelve a cero);
      // el reloj avanza otra vez sobre el último intento y solo entonces
      // llega el fallo que agota el tope.
      for (int i = 0; i < maxConsecutiveRealPlaybackFailures - 1; i++) {
        fakeRealAudio.failPlayback();
      }
      fakeRealAudio.enginePosition = const Duration(seconds: 10);
      scheduler.elapse();
      expect(state().position, const Duration(seconds: 10));
      fakeRealAudio.failPlayback();
      // Si quedara un tick vivo leyendo el motor, este cambio se notaría.
      fakeRealAudio.enginePosition = const Duration(seconds: 42);
      scheduler.elapse();

      expect(state().position, const Duration(seconds: 10));
      expect(state().playbackState, PlaybackState.error);
    });

    test('seek en error no mueve la barra ni manda nada al motor (mismo '
        'criterio que togglePlayPause)', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.enginePosition = const Duration(seconds: 10);
      scheduler.elapse();
      for (int i = 0; i < maxConsecutiveRealPlaybackFailures - 1; i++) {
        fakeRealAudio.failPlayback();
      }
      fakeRealAudio.enginePosition = const Duration(seconds: 10);
      scheduler.elapse();
      fakeRealAudio.failPlayback();
      expect(state().playbackState, PlaybackState.error);
      fakeRealAudio.calls.clear();

      controller().seek(const Duration(seconds: 30));

      expect(state().position, const Duration(seconds: 10));
      expect(fakeRealAudio.calls, isEmpty);
    });

    // Owner, M19: un botón sin respuesta en `error` no tiene más salida que
    // elegir otra pista en una lista -- en el mini-player móvil, cuyo único
    // control de transporte es este botón, y en el "Resume" de la home de
    // escritorio, eso deja un botón muerto sin explicación. Pulsar play en
    // `error` ahora pide una carga nueva (mismo camino que la primera vez,
    // `playRealAudioForAsset`), en vez de no hacer nada.
    test('togglePlayPause en error pide una carga nueva al motor para la '
        'misma pista y vuelve a "playing" en lo que la carga resuelve', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      failUntilCap();
      expect(state().playbackState, PlaybackState.error);
      fakeRealAudio.calls.clear();

      controller().togglePlayPause();

      expect(fakeRealAudio.calls, <String>['play:${realTrack.assetId}']);
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, realTrack.id);
      expect(state().position, Duration.zero);
    });

    test('si el reintento también falla, el estado vuelve a "error" sin '
        'mentir', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      failUntilCap();
      expect(state().playbackState, PlaybackState.error);

      controller().togglePlayPause();
      expect(state().playbackState, PlaybackState.playing);

      // Al llegar al tope el contador se repuso a propósito: el reintento
      // manual tiene presupuesto completo, así que los fallos intermedios se
      // reintentan (siguen en "playing", con el motor cargado) y solo el
      // último vuelve a "error".
      for (int i = 0; i < maxConsecutiveRealPlaybackFailures - 1; i++) {
        fakeRealAudio.failPlayback();
        expect(state().playbackState, PlaybackState.playing);
      }
      fakeRealAudio.failPlayback();

      expect(state().playbackState, PlaybackState.error);
      expect(fakeRealAudio.hasLoadedTrack, isFalse);
    });

    test('cinco reintentos seguidos, los cinco fallando, dejan el estado en '
        '"error" sin acumular reintentos ni dejar el reloj simulado '
        'avanzando', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.failPlayback();

      for (int i = 0; i < 5; i++) {
        controller().togglePlayPause();
        fakeRealAudio.failPlayback();
      }

      expect(state().playbackState, PlaybackState.error);
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        hasLength(5),
      );
      // No comprueba que no quede ningún tick vivo (el arnés solo guarda un
      // callback pendiente a la vez, así que tras cinco reintentos como
      // mucho hay uno): comprueba que, si queda uno, no hace avanzar
      // `position`, porque `_onTick` corta por la guarda de estado al no
      // estar en `playing`.
      scheduler.elapse();
      expect(state().position, Duration.zero);
    });

    test('un fallo que llega tarde, después de cambiar a una pista mock, '
        'no toca el estado de la pista que suena ahora', () {
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      // Cambia a una pista mock: `playTrack` ya calla el motor anterior
      // (M18 bugfix previo), así que `hasLoadedTrack` vuelve a `false`.
      controller().playTrack('track-back-in-black');

      // El aviso de la pista real, en camino desde antes, llega tarde.
      fakeRealAudio.failPlayback();

      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'track-back-in-black');
    });

    test('camino mock: un fallo nunca llega, y si llegara no pediría nada '
        'al motor ni tocaría un estado que nunca fue real', () {
      controller().playTrack('track-back-in-black');

      expect(fakeRealAudio.calls, isEmpty);

      // Nunca se registró `setOnPlaybackFailed` para esta sesión (ningún
      // `assetId` real de por medio): la llamada no hace nada.
      fakeRealAudio.failPlayback();

      expect(state().playbackState, PlaybackState.playing);
      expect(fakeRealAudio.calls, isEmpty);
    });
  });

  // Owner, 2026-10-13: "que siga sonando la siguiente" revierte D-125. Este
  // bloque cubre lo que el final natural de una pista real hace ahora que
  // encadena de verdad, más allá del caso ya cubierto en el grupo de
  // `next()`/`previous()` de arriba (ese solo comprobaba la carga pedida al
  // motor; aquí se cubren `RepeatMode.all`, el caso sin repetir con una cola
  // de más de una pista, y que un fallo del motor al cargar la siguiente
  // encadenada se comporte igual que un fallo tras una pulsación explícita).
  group('encadenado real (D-125 revertida): la siguiente suena de verdad', () {
    const Track realTrack = Track(
      id: 'server-track-real-asset',
      title: 'Real Asset Song',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-1',
    );
    const Track realTrack2 = Track(
      id: 'server-track-real-asset-2',
      title: 'Real Asset Song 2',
      artistId: 'artist-x',
      artistName: 'Artist X',
      albumId: 'album-x',
      albumName: 'Album X',
      duration: Duration(minutes: 3),
      artworkId: 'server-track-real-asset-2',
      trackNumber: 1,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-real-2',
    );

    test('RepeatMode.all: el final natural de la última pista real da la '
        'vuelta a la cola y SÍ pide la carga de la primera', () {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 1,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().cycleRepeat(); // off -> all
      controller().playTrack(realTrack2.id, track: realTrack2);
      fakeRealAudio.loadTrack(realTrack2.assetId!);
      fakeRealAudio.calls.clear();

      fakeRealAudio.completeTrack();

      expect(fakeRealAudio.calls, contains('play:${realTrack.assetId}'));
      expect(state().currentTrackId, realTrack.id);
      expect(state().playbackState, PlaybackState.playing);
      expect(container.read(queueControllerProvider).currentIndex, 0);
    });

    test('sin repetir, el final natural de la última pista real de una '
        'cola de más de una pista se queda en pantalla pausada y no pide '
        'nada al motor (mismo comportamiento que antes de encadenar)', () {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 1,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack2.id, track: realTrack2);
      fakeRealAudio.loadTrack(realTrack2.assetId!);
      fakeRealAudio.calls.clear();

      fakeRealAudio.completeTrack();

      expect(state().currentTrackId, realTrack2.id);
      expect(state().playbackState, PlaybackState.paused);
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        isEmpty,
      );
    });

    test('pausar durante la ventana de carga del encadenado no deja sonando '
        'la pista nueva (prioridad 1, revisión M18)', () async {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 0,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      // El doble fija `_loadedAssetId` síncronamente (igual que el motor de
      // verdad fija `_assetId`) y se queda a medias en esta puerta -- modela
      // la ventana entre "ya se sabe qué pista suena" y "el motor ya cargó
      // de verdad" que esta prueba ejercita.
      fakeRealAudio.playGate = Completer<void>();
      fakeRealAudio.completeTrack(); // el motor avisa del final natural

      // `playTrack` manda `stop()` primero porque el motor seguía teniendo
      // cargado `asset-real-1` (ver el docstring de `playTrack`): el `stop`
      // es ruido esperado de este camino, no lo que prueba este caso.
      expect(fakeRealAudio.calls, contains('play:${realTrack2.assetId}'));
      expect(state().currentTrackId, realTrack2.id);
      expect(state().playbackState, PlaybackState.playing);

      fakeRealAudio.calls.clear();

      // El usuario pulsa pausa dentro de la ventana: `togglePlayPause` ya ve
      // la pista nueva como "cargada" (la marca síncrona), así que manda
      // `pause()` a un motor que todavía no tiene nada que callar -- esto
      // reproduce el defecto confirmado, no lo arregla por sí solo.
      controller().togglePlayPause();

      expect(state().playbackState, PlaybackState.paused);
      expect(fakeRealAudio.calls, <String>['pause']);

      // Se abre la puerta: la carga sigue, el motor real "emite" su propio
      // `play()` -- sin el arreglo, nadie vuelve a callarlo y se queda
      // sonando pese a que el usuario pidió pausa.
      fakeRealAudio.playGate!.complete();
      await Future<void>.delayed(Duration.zero);

      expect(
        fakeRealAudio.isAudiblyPlaying,
        isFalse,
        reason:
            'la reconciliación debe volver a pausar el motor cuando la '
            'carga termina después de que el usuario ya hubiera pedido '
            'pausa',
      );
      expect(state().playbackState, PlaybackState.paused);
    });

    test('pausar y volver a pulsar play dentro de la misma ventana deja la '
        'pista nueva sonando (no la pausa la reconciliación tardía)', () async {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 0,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      fakeRealAudio.playGate = Completer<void>();
      fakeRealAudio.completeTrack();

      controller().togglePlayPause(); // pausa...
      controller().togglePlayPause(); // ...y play, todo dentro de la ventana

      expect(state().playbackState, PlaybackState.playing);

      fakeRealAudio.playGate!.complete();
      await Future<void>.delayed(Duration.zero);

      // El estado que el usuario pidió por última vez ya es `playing` antes
      // de que la reconciliación se resuelva: su condición ya es falsa, así
      // que no manda un `pause()` de más y el motor se queda sonando, que es
      // lo correcto.
      expect(fakeRealAudio.isAudiblyPlaying, isTrue);
      expect(state().playbackState, PlaybackState.playing);
    });

    test('si la carga de la pista encadenada falla, se reintenta esa misma '
        'pista (D-140); al agotar el tope queda en "error" sobre ella y '
        'pulsar play reintenta la carga', () {
      queue().setQueue(
        <String>[realTrack.id, realTrack2.id],
        startIndex: 0,
        tracksByTrackId: <String, Track>{
          realTrack.id: realTrack,
          realTrack2.id: realTrack2,
        },
      );
      controller().playTrack(realTrack.id, track: realTrack);
      fakeRealAudio.loadTrack(realTrack.assetId!);
      fakeRealAudio.calls.clear();

      fakeRealAudio.completeTrack(); // encadena a realTrack2 y pide su carga
      expect(fakeRealAudio.calls, contains('play:${realTrack2.assetId}'));

      fakeRealAudio.failPlayback(); // el ticket de realTrack2 se deniega

      // D-140: no salta a otra pista, reintenta la misma.
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, realTrack2.id);
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:${realTrack2.assetId}', 'play:${realTrack2.assetId}'],
      );

      fakeRealAudio.failPlayback();
      fakeRealAudio.failPlayback(); // tope (3 fallos): se para

      expect(state().playbackState, PlaybackState.error);
      expect(state().currentTrackId, realTrack2.id);
      expect(fakeRealAudio.hasLoadedTrack, isFalse);

      fakeRealAudio.calls.clear();
      controller().togglePlayPause();

      expect(fakeRealAudio.calls, <String>['play:${realTrack2.assetId}']);
      expect(state().playbackState, PlaybackState.playing);
    });
  });

  // Investigación del owner, 2026-10-13 (`look-at-spotify-first.md`): el
  // umbral de 1 segundo rechazado atacaba el síntoma equivocado; el patrón
  // del sector es un contador de fallos consecutivos con tope
  // (`maxConsecutiveRealPlaybackFailures`, hoy 3). Estas pruebas cubren las
  // tres condiciones de entrega del encargo: el bucle se acota, el caso
  // bueno sigue encadenando sin límite, y el contador se repone al sonar
  // algo bien.
  group('contador de fallos consecutivos (patrón del sector, tope)', () {
    Track chainTrack(int index) => Track(
      id: 'chain-track-$index',
      title: 'Chain Track $index',
      artistId: 'artist-chain',
      artistName: 'Artist Chain',
      albumId: 'album-chain',
      albumName: 'Album Chain',
      duration: const Duration(minutes: 3),
      artworkId: 'chain-track-$index',
      trackNumber: index,
      isExplicit: false,
      variantKey: 'lossless',
      assetId: 'asset-chain-$index',
    );

    void setUpChainQueue(int trackCount, {RepeatMode repeat = RepeatMode.off}) {
      final List<Track> tracks = List<Track>.generate(trackCount, chainTrack);
      queue().setQueue(
        tracks.map((Track track) => track.id).toList(),
        startIndex: 0,
        tracksByTrackId: <String, Track>{
          for (final Track track in tracks) track.id: track,
        },
      );
      while (state().repeat != repeat) {
        controller().cycleRepeat();
      }
      controller().playTrack(tracks.first.id, track: tracks.first);
      fakeRealAudio.loadTrack(tracks.first.assetId!);
    }

    test('una cadena de fallos consecutivos se detiene al llegar al tope, '
        'sobre la misma pista (D-140), sin tocar el resto de la cola', () {
      setUpChainQueue(5);

      fakeRealAudio.failPlayback(); // 1er fallo: reintenta chain-track-0
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');

      fakeRealAudio.failPlayback(); // 2º fallo: reintenta chain-track-0
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');

      fakeRealAudio.failPlayback(); // 3er fallo: tope alcanzado, se para

      expect(state().playbackState, PlaybackState.error);
      expect(state().currentTrackId, 'chain-track-0');
      expect(container.read(queueControllerProvider).currentIndex, 0);
      expect(fakeRealAudio.hasLoadedTrack, isFalse);
      // Solo los dos reintentos pidieron carga al motor; el resto de la cola
      // nunca se tocó.
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:asset-chain-0', 'play:asset-chain-0'],
      );
    });

    test('pistas que suenan y terminan de verdad encadenan sin límite, muy '
        'por encima del tope de fallos', () {
      setUpChainQueue(2, repeat: RepeatMode.all);

      // Seis finales legítimos seguidos, el doble del tope: si el contador
      // de fallos se acoplara por error al final normal de una pista, esto
      // pararía mucho antes de llegar aquí.
      for (int i = 0; i < 6; i++) {
        fakeRealAudio.completeTrack();
        expect(state().playbackState, PlaybackState.playing);
      }
    });

    test('fallo, fallo, una que suena bien: el contador empieza de nuevo, '
        'y vuelve a aguantar el tope completo antes de pararse', () {
      setUpChainQueue(7);

      fakeRealAudio.failPlayback(); // fallo 1/3: reintenta chain-track-0
      fakeRealAudio.failPlayback(); // fallo 2/3: reintenta chain-track-0
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');

      fakeRealAudio.completeTrack(); // suena bien: repone y encadena

      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-1');

      // Si el contador no se hubiera repuesto, este sería el fallo 3/3
      // acumulado y pararía aquí -- en vez de eso, es el 1/3 de un tope
      // fresco.
      fakeRealAudio.failPlayback();
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-1');

      fakeRealAudio.failPlayback(); // 2/3 del tope fresco
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-1');

      fakeRealAudio.failPlayback(); // 3/3 del tope fresco: ahora sí se para
      expect(state().playbackState, PlaybackState.error);
      expect(state().currentTrackId, 'chain-track-1');
    });

    // Hallazgo medio de la revisión de M18 ("parada falsa"), redefinida tras
    // el hallazgo medio de la auditoría de seguridad (umbral de
    // `significantPlaybackProgress`, no cualquier tick con avance): el vigía
    // de `RealAudioPlayback` puede avisar de un fallo a mitad de una pista
    // que llevaba minutos sonando real (dos ticks de `audioWatchdogInterval`
    // estancados, muy por encima del umbral), y eso no debe gastar el mismo
    // presupuesto que un fichero corrupto que nunca llega a sonar lo
    // bastante.
    test('un fallo que llega después de sonar lo bastante no cuenta para el '
        'tope: tres estancamientos repartidos entre reproducción real no '
        'paran la cadena', () {
      setUpChainQueue(4);

      // D-140: el fallo reintenta la misma pista (ya no avanza). Cada fallo
      // simula el vigía avisando tras un estancamiento a mitad de pista --
      // la pista en curso sí llegó a progresar lo bastante (posición por
      // encima de `significantPlaybackProgress`) antes de estancarse. El
      // doble rearma `hasProgressedSignificantly` a `false` en cada `play`,
      // así que hay que volver a fijarlo antes de cada fallo.
      for (int i = 0; i < maxConsecutiveRealPlaybackFailures; i++) {
        fakeRealAudio.hasProgressedSignificantly = true;
        fakeRealAudio.failPlayback();
        expect(state().playbackState, PlaybackState.playing);
        expect(state().currentTrackId, 'chain-track-0');
      }

      // Si estos tres hubieran contado como "consecutivos sin sonar", el
      // tercero habría agotado el tope y parado en error. Un cuarto
      // estancamiento tras sonar tampoco para: cada uno repone el contador.
      fakeRealAudio.hasProgressedSignificantly = true;
      fakeRealAudio.failPlayback();
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');
      expect(fakeRealAudio.hasLoadedTrack, isTrue);
    });

    // Segunda cara del mismo hallazgo: `playTrack` es la entrada de todo
    // play explícito del usuario (tocar una fila, los botones de
    // siguiente/anterior), y antes no tocaba el contador. Si el usuario
    // abandona a mano una pista que sí sonó de verdad (sin esperar a que
    // termine ni a que falle), el contador debe reponerse igual que si
    // hubiera terminado -- si no, un fallo posterior hereda un presupuesto
    // que no le corresponde.
    test('abandonar a mano una pista real que ya sonó de verdad repone el '
        'contador: un fallo posterior no hereda un presupuesto ya gastado', () {
      // Dos fallos sin sonar gastan 2/3 del presupuesto; con D-140 se
      // reintenta la misma pista.
      setUpChainQueue(5);

      fakeRealAudio.failPlayback(); // 1/3 sin sonar: reintenta chain-track-0
      fakeRealAudio.failPlayback(); // 2/3 sin sonar: reintenta chain-track-0
      expect(state().currentTrackId, 'chain-track-0');

      // El usuario escucha esa pista casi entera (sí sonó de verdad) y
      // elige otra a mano, sin esperar a que termine ni a que falle.
      const Track manualPick = Track(
        id: 'manual-pick',
        title: 'Manual Pick',
        artistId: 'artist-manual',
        artistName: 'Artist Manual',
        albumId: 'album-manual',
        albumName: 'Album Manual',
        duration: Duration(minutes: 3),
        artworkId: 'manual-pick',
        trackNumber: 1,
        isExplicit: false,
        variantKey: 'lossless',
        assetId: 'asset-manual-pick',
      );
      fakeRealAudio.hasProgressedSignificantly = true;
      controller().playTrack(manualPick.id, track: manualPick);
      // El nuevo intento todavía no ha progresado nada -- lo fija la prueba
      // directamente, igual que [setUpChainQueue] hace con la primera
      // pista, sin pasar por el `play()` real.
      fakeRealAudio.loadTrack(manualPick.assetId!);
      fakeRealAudio.hasProgressedSignificantly = false;

      // Con el contador repuesto, el presupuesto es completo: hacen falta
      // tres fallos para llegar a error. Heredando el 2/3 gastado, el
      // primero ya llevaría el contador a 3/3 y pararía.
      fakeRealAudio.failPlayback(); // 1/3 fresco
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'manual-pick');
      fakeRealAudio.failPlayback(); // 2/3 fresco
      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'manual-pick');
      fakeRealAudio.failPlayback(); // 3/3 fresco: ahora sí se para
      expect(state().playbackState, PlaybackState.error);
      expect(state().currentTrackId, 'manual-pick');
    });

    // Defecto corregido (owner, 2026-10-14, `look-at-spotify-first.md`): un
    // fallo con `RepeatMode.one` ignoraba el modo a propósito y avanzaba a
    // la siguiente pista, que se quedaba repitiéndose sola para siempre
    // porque `playTrack` conserva `state.repeat`. La decisión es reintentar
    // la misma pista, acotada por el mismo tope de siempre.
    test('con RepeatMode.one, un fallo reintenta la misma pista en vez de '
        'avanzar a la siguiente', () {
      setUpChainQueue(5, repeat: RepeatMode.one);

      fakeRealAudio.failPlayback(); // 1/3: reintenta chain-track-0

      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:asset-chain-0'],
      );

      fakeRealAudio.failPlayback(); // 2/3: sigue reintentando chain-track-0

      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:asset-chain-0', 'play:asset-chain-0'],
      );
    });

    // Hueco de cobertura de la revisión de D-140: ningún test ejercitaba un
    // fallo con repetir-todo, así que reintroducir un avance con vuelta a la
    // cola solo para `all` habría pasado en verde.
    test('con RepeatMode.all, un fallo reintenta la misma pista en vez de '
        'avanzar a la siguiente', () {
      setUpChainQueue(5, repeat: RepeatMode.all);

      fakeRealAudio.failPlayback(); // 1/3: reintenta chain-track-0

      expect(state().playbackState, PlaybackState.playing);
      expect(state().currentTrackId, 'chain-track-0');
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:asset-chain-0'],
      );
    });

    // Prueba del tope (condición de entrega del encargo): con repetir-una,
    // reintentar la misma pista no puede ser un bucle sin fondo. Tres fallos
    // consecutivos sin sonar agotan el mismo presupuesto que cualquier otro
    // camino y paran en `error`, sin girar una cuarta vez.
    test('con RepeatMode.one, tres fallos sin sonar agotan el tope y paran '
        'en error sin seguir girando', () {
      setUpChainQueue(5, repeat: RepeatMode.one);

      fakeRealAudio.failPlayback(); // 1/3
      fakeRealAudio.failPlayback(); // 2/3
      fakeRealAudio.failPlayback(); // 3/3: tope alcanzado, para en error

      expect(state().playbackState, PlaybackState.error);
      expect(state().currentTrackId, 'chain-track-0');
      expect(fakeRealAudio.hasLoadedTrack, isFalse);
      // Solo dos reintentos llegaron a pedir carga al motor: el tercer fallo
      // ya no reintenta, para en `error` directamente.
      expect(
        fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
        <String>['play:asset-chain-0', 'play:asset-chain-0'],
      );
    });

    // Hallazgo alto de la revisión de M18 (`real_audio_playback.dart`): un
    // reloj de pared no puede distinguir "sonó minutos y se estancó" de "se
    // emitió `play()` hace segundos y nunca sonó" -- el vigía siempre tarda
    // más que `minimumRealPlaybackDuration` en poder fallar, así que
    // `hasPlayedLongEnough` vale `true` en ese instante pase lo que pase.
    // `hasPlayedLongEnough = true` aquí modela justo esa lectura engañosa
    // del motor real; `hasProgressedSignificantly = false` modela el hecho real:
    // la posición nunca avanzó. El controlador debe fiarse de la segunda,
    // no de la primera -- si leyera `hasPlayedLongEnough`, repondría el
    // contador en cada fallo y nunca llegaría a `error`, reintentando sin
    // fin a ritmo de red sobre una pista que nunca suena.
    test(
      'con RepeatMode.one, un vigía que falla sin que la posición haya '
      'avanzado nunca cuenta contra el tope aunque el reloj de pared diga '
      'que ya sonó lo suficiente: tres giros paran en error, no un cuarto',
      () {
        setUpChainQueue(5, repeat: RepeatMode.one);

        fakeRealAudio.hasPlayedLongEnough = true;
        fakeRealAudio.hasProgressedSignificantly = false;
        fakeRealAudio.failPlayback(); // 1/3: reintenta, no repone el contador

        expect(state().playbackState, PlaybackState.playing);
        expect(state().currentTrackId, 'chain-track-0');

        fakeRealAudio.hasPlayedLongEnough = true;
        fakeRealAudio.hasProgressedSignificantly = false;
        fakeRealAudio.failPlayback(); // 2/3: sigue sin reponerse

        expect(state().playbackState, PlaybackState.playing);
        expect(state().currentTrackId, 'chain-track-0');

        fakeRealAudio.hasPlayedLongEnough = true;
        fakeRealAudio.hasProgressedSignificantly = false;
        fakeRealAudio.failPlayback(); // 3/3: tope alcanzado, para en error

        expect(state().playbackState, PlaybackState.error);
        expect(state().currentTrackId, 'chain-track-0');
        expect(fakeRealAudio.hasLoadedTrack, isFalse);
        // Exactamente dos reintentos pidieron carga al motor -- no un tercero,
        // ni un cuarto: el bucle está acotado pese a que el reloj de pared
        // diga, en los tres fallos, que "ya sonó lo suficiente".
        expect(
          fakeRealAudio.calls.where((String call) => call.startsWith('play:')),
          <String>['play:asset-chain-0', 'play:asset-chain-0'],
        );
      },
    );
  });
}
